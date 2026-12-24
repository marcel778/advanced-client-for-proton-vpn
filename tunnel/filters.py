# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
What the filters of the window (P2P, Streaming, Tor, Secure Core) mean. A server is
described by the names of its features: "p2p", "streaming", "tor", "secureCore".
"""
FEATURES = ("p2p", "streaming", "tor")


def fits(features, feature="", secure_core=False) -> bool:
    """Whether a server is what was asked for. One for Tor counts only when Tor is asked for."""
    return (("secureCore" in features) == bool(secure_core)
            and (feature in features if feature else "tor" not in features))


def matches(servers) -> dict:
    """Which filters one of the servers fits: {"p2p": True, "secureCore": True, "secureCore_p2p": False, ...}"""
    kinds = set(map(tuple, servers))
    found = {name: any(fits(kind, name) for kind in kinds) for name in FEATURES}
    found["secureCore"] = any(fits(kind, "", True) for kind in kinds)
    found.update({f"secureCore_{name}": any(fits(kind, name, True) for kind in kinds) for name in FEATURES})
    return found
