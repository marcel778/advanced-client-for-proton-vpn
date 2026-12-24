# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
NetShield counter: asks the "local agent" on the connected VPN server how many
requests NetShield has blocked in this session.

Protocol (Proton's open-source go-vpn-lib, localAgent/socket.go): TLS to
10.2.0.1:65432, authenticated with the same certificate and Ed25519 key the
VPN connection uses. Every message is a 4-byte big-endian length followed by
JSON. Request:  {"status-get": {"features-statistics": true}}
Answer:         {"status": {..., "features-statistics": {"netshield-level":
                 {"DNSBL/1b": malware, "DNSBL/2a": ads, "DNSBL/2b": trackers}}}}

Proton's official Linux app does not show these numbers, so this is opened as
a second, short-lived connection next to the one Proton's library keeps.
"""
import asyncio
import importlib.util
import json
import os
import re
import ssl
import struct
import tempfile
from pathlib import Path

from .single import private_dir

AGENT_HOST = "10.2.0.1"
AGENT_PORT = 65432

# Proton's estimate of what one blocked item would have cost (go-vpn-lib)
AVG_BYTES = {"ads": 200 * 1024, "trackers": 50 * 1024, "malware": 750 * 1024}

_ca_cache = None


class Unsupported(Exception):
    """The installed version of Proton's library lacks what the counter needs."""


def _local_agent_lib() -> Path:
    """Each distribution has its own folder for it, so Python has to say where it is."""
    try:
        spec = importlib.util.find_spec("proton.vpn.local_agent")
    except ImportError:
        spec = None
    if spec is None or not spec.has_location:
        raise Unsupported("proton.vpn.local_agent is not installed")
    return Path(spec.origin)


def proton_ca_pem() -> str:
    """The Proton VPN root and intermediate CA that ship inside Proton's local agent library."""
    global _ca_cache
    if _ca_cache is None:
        lib = _local_agent_lib()
        data = lib.read_bytes()
        pems = re.findall(rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s\\n]+?-----END CERTIFICATE-----", data)
        if not pems:
            # not cached, and never an empty string: with no CA data Python
            # would silently trust every public CA instead of Proton's own
            raise Unsupported(f"no Proton CA in {lib}")
        _ca_cache = "\n".join(p.replace(b"\\n", b"\n").decode() for p in pems)
    return _ca_cache


def parse_stats(message: dict):
    stats = (message.get("status") or {}).get("features-statistics")
    if not isinstance(stats, dict):
        return None
    level = stats.get("netshield-level") or {}
    result = {
        "malware": int(level.get("DNSBL/1b", 0) or 0),
        "ads": int(level.get("DNSBL/2a", 0) or 0),
        "trackers": int(level.get("DNSBL/2b", 0) or 0),
    }
    result["savedBytes"] = sum(result[k] * AVG_BYTES[k] for k in AVG_BYTES)
    return result


def encode(message: dict) -> bytes:
    body = json.dumps(message, separators=(",", ":")).encode()
    return struct.pack(">I", len(body)) + body


async def fetch_stats(domain: str, certificate_pem: str, key_pem: str, timeout: float = 8.0):
    """Returns {"malware", "ads", "trackers", "savedBytes"}; raises on failure."""
    # Trusts Proton's CA only; no fallback to the system's certificate store.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=proton_ca_pem())
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # ssl wants files; they live in a private temp dir only for the handshake
    with tempfile.TemporaryDirectory(dir=private_dir()) as tmp:
        cert_file, key_file = Path(tmp) / "c.pem", Path(tmp) / "k.pem"
        for path, text in ((cert_file, certificate_pem), (key_file, key_pem)):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(text)
        ctx.load_cert_chain(cert_file, key_file)

    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(AGENT_HOST, AGENT_PORT, ssl=ctx, server_hostname=domain), timeout)
    try:
        writer.write(encode({"status-get": {"features-statistics": True}}))
        await writer.drain()

        async def read_until_stats():
            while True:
                size = struct.unpack(">I", await reader.readexactly(4))[0]
                if size > 1 << 20:
                    raise ValueError("message too large")
                message = json.loads(await reader.readexactly(size))
                if "error" in message:
                    raise RuntimeError(str(message["error"]))
                stats = parse_stats(message)
                if stats is not None:
                    return stats
        return await asyncio.wait_for(read_until_stats(), timeout)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # pylint: disable=broad-except
            pass
