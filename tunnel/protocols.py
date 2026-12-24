# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Names and short explanations of the VPN protocols.

Proton's library labels its own protocols inconsistently ("Wireguard UDP" next
to "WireGuard", "Auto"). The app shows these names instead. Proton's own
protocols ("protun", among them Stealth) only exist when the beta package
proton-vpn-linux is installed (newer versions of the library bring it along);
without it the library does not offer them, so they never reach the lists.
"""
from .i18n import N_, tr

# Package that brings Proton's own protocols (NetworkManager plugin "protun").
PROTUN_PACKAGE = "proton-vpn-linux"

_SMART = (N_("Smart (automatisch)"), N_("Wählt selbst das Proton-Protokoll, das im aktuellen Netz durchkommt."))

# id: (name, explanation); the order is the order of the list
_PROTOCOLS = {
    "wireguard": (N_("WireGuard (UDP)"),
                  N_("Schnell und sparsam. Die beste Wahl für die meisten Netze.")),
    "openvpn-udp": (N_("OpenVPN (UDP)"),
                    N_("Bewährt und überall unterstützt, aber langsamer als WireGuard.")),
    "openvpn-tcp": (N_("OpenVPN (TCP)"),
                    N_("Kommt auch durch Netze, die UDP stören, ist aber am langsamsten.")),
    "protun-auto": _SMART,
    "protun-smart": _SMART,      # its name in newer versions of the library
    "protun-udp": (N_("Proton WireGuard (UDP)"),
                   N_("WireGuard in Protons eigener Umsetzung.")),
    "protun-tcp": (N_("Proton WireGuard (TCP)"),
                   N_("WireGuard über TCP, für Netze, die UDP blockieren.")),
    "protun-tls": (N_("Stealth"),
                   N_("Tarnt die Verbindung als gewöhnlichen HTTPS-Verkehr. Hilft in Netzen, die VPNs blockieren.")),
}


def is_protun(protocol_id: str) -> bool:
    """True for Proton's own protocols (they need the beta package)."""
    return str(protocol_id or "").startswith("protun")


def supports_split_tunneling(protocol_id: str) -> bool:
    """True if Proton's split tunneling has an effect with this protocol."""
    if is_protun(protocol_id):
        try:       # libraries that support it for these protocols have this constant
            from proton.vpn.connection import FWMARK_VALUE  # noqa: F401  pylint: disable=unused-import
        except ImportError:
            return False
        return True
    return protocol_id == "wireguard"


def label(protocol_id: str, fallback: str = "") -> str:
    entry = _PROTOCOLS.get(protocol_id)
    return tr(entry[0]) if entry else (fallback or protocol_id or "")


def entry(protocol_id: str, fallback: str = "") -> dict:
    """One list entry for the UI: value, label, hint, beta, splits (split tunneling works with it)."""
    hint = _PROTOCOLS.get(protocol_id, ("", ""))[1]
    return {"value": protocol_id, "label": label(protocol_id, fallback),
            "hint": tr(hint) if hint else "", "beta": is_protun(protocol_id),
            "splits": supports_split_tunneling(protocol_id)}


def entries(available) -> list:
    """available: (id, Proton's label) pairs; returns them in a fixed order."""
    order = list(_PROTOCOLS)
    pairs = sorted(available, key=lambda p: order.index(p[0]) if p[0] in order else len(order))
    return [entry(pid, name) for pid, name in pairs]


def relabel(items) -> list:
    """The same list in the current language (after a language switch)."""
    return [{**entry(p.get("value", ""), p.get("label", "")),
             **({"label": p["label"]} if p.get("value") not in _PROTOCOLS else {})}
            for p in items or []]
