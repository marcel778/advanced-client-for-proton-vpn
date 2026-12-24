# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Keeps a foreign network from leading traffic past the tunnel and past Proton's kill switch.

The network a computer is in can hand out routes (DHCP option 121, a huge netmask,
IPv6 router advertisements). They land in the main routing table, where a route for
a range beats every default route, also those of the tunnel and of the kill switch.
So both get routing tables of their own here, and rules that ask the main table only
for private addresses. The user's network connection stays as it is, and the rules
come and go with Proton's connections. (NetworkManager's own rules for WireGuard
have priorities between 30766 and 31765.)

This changes a few private methods of Proton's library. If they are not as expected,
all of them stay untouched: the app then still notices traffic that goes past the
tunnel (routes.py) and says so.
"""
import asyncio
import functools
import inspect
import logging

from .nm import is_block, is_tunnel, on_own_thread

log = logging.getLogger(__name__)

# WireGuard's own table has the number of its mark, a random one from 51821 on
TUNNEL_TABLE, BLOCK_TABLE, MAIN_TABLE = 51811, 51812, 254
AGENT = "10.2.0.1"       # Proton's DNS server and agent, inside every tunnel
PRIVATE = {4: ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10"),
           6: ("fe80::/10", "fc00::/7")}

_originals = []          # (class, name, Proton's method), while the methods are changed


def _ask_main_for_private(family, priority) -> list:
    """The home network stays reachable. Without the default route, which leads everywhere."""
    return [f"priority {priority + number} to {network} table {MAIN_TABLE} suppress_prefixlength 0"
            for number, network in enumerate(PRIVATE[family])]


def tunnel_rules(family: int, server_ip: str, mark=None) -> list:
    """mark: the one on WireGuard's own packets. NetworkManager itself adds the rules that lead all
    others into its tunnel; for the protocols that run in a program (None) they are made here."""
    rules = _ask_main_for_private(family, 29000)
    if family == 4:
        rules += [f"priority 28980 to {server_ip} table {MAIN_TABLE}" + (f" fwmark {mark}" if mark else ""),
                  f"priority 28990 to {AGENT} table {mark or TUNNEL_TABLE}"]
    if not mark:
        rules += [f"priority 28991 table {TUNNEL_TABLE} suppress_prefixlength 0",      # OpenVPN's DNS server
                  f"priority 30000 table {TUNNEL_TABLE}"]
    return rules


def block_rules(family: int, wireguard: bool) -> list:
    rules = _ask_main_for_private(family, 32000) + [f"priority 32020 table {BLOCK_TABLE}"]
    if family == 4 and wireguard:
        # A permanent block stays when this app is gone. For Proton's own app, which has the way to its server
        # in the main table: only programs with special rights can mark packets, and it looks for this port first.
        rules += [f"priority 32010 not from all fwmark 0 table {MAIN_TABLE} suppress_prefixlength 31",
                  f"priority 32011 ipproto 6 dport 7770 table {MAIN_TABLE} suppress_prefixlength 31"]
    return rules


def _separate(ip, table: int, rules: list):
    """Gives the IP settings of a NetworkManager profile a routing table of their own."""
    from gi.repository import NM
    flags = NM.IPRoutingRuleAsStringFlags
    family = flags.AF_INET if isinstance(ip, NM.SettingIP4Config) else flags.AF_INET6
    rules = [NM.IPRoutingRule.from_string(rule, family, None) for rule in rules]
    ip.props.route_table = table
    for rule in rules:
        ip.add_routing_rule(rule)
    if not ip.get_num_dns_searches():
        # All names belong to this card. NetworkManager sees that by a default route in the main table only,
        # and would let the home network's name server answer as soon as nothing but the block is up.
        ip.add_dns_search("~")


def _separate_tunnel(connection, server_ip, mark):
    from gi.repository import NM
    for family, ip in ((4, connection.get_setting_ip4_config()), (6, connection.get_setting_ip6_config())):
        if ip is not None and ip.props.method != NM.SETTING_IP6_CONFIG_METHOD_DISABLED:
            _separate(ip, TUNNEL_TABLE, tunnel_rules(family, server_ip, mark))


def foreign_tunnel() -> bool:
    """A tunnel of Proton's own app, or of this one before an update, is up. Its default
    route is in the main table: a block that comes before that table would cut it off."""
    from proton.vpn.backend.networkmanager.core.nmclient import NMClient
    proton = NMClient()

    def look():
        active = proton._nm_client.get_active_connections()  # pylint: disable=protected-access
        profiles = [connection.get_connection() for connection in active if is_tunnel(connection)]
        return any(profile.get_setting_ip4_config().props.route_table != TUNNEL_TABLE
                   for profile in profiles if profile is not None)
    return on_own_thread(proton, look).result()


async def remove_old_ways():
    """When WireGuard disconnects, Proton takes the way to its server out of the networks that are up. In one that
    was down it stays, and in the next place with the same profile, but another router, it leads nowhere."""
    from proton.vpn.backend.networkmanager.killswitch.wireguard.nmclient import NMClient
    proton = await asyncio.get_running_loop().run_in_executor(None, NMClient)

    def look():
        found = []
        for device in proton.get_physical_devices():
            active = device.get_active_connection()
            profile, now = active.get_connection(), active.get_ip4_config()
            if profile is None or now is None:       # the network is just coming or going
                continue
            ip = profile.get_setting_ip4_config()
            found += [(device, route.get_dest()) for route in map(ip.get_route, range(ip.get_num_routes()))
                      if _table(route) == BLOCK_TABLE and route.get_next_hop() != now.get_gateway()]
        return found
    for device, server in await asyncio.wait_for(asyncio.wrap_future(on_own_thread(proton, look)), 5):
        log.warning("Removing the way to an earlier server, which leads to the router of another network")
        # this also takes away the one in the main table, where the other protocols look for it
        await asyncio.wait_for(asyncio.wrap_future(proton.remove_route_from_device(device, server)), 5)


# ---------- what takes the place of Proton's methods ----------
def _tunnel_settings(original):
    """For _set_dns(), the last step that changes the IP settings of a tunnel."""
    @functools.wraps(original)
    def changed(self):
        original(self)
        try:
            _separate_tunnel(self.connection, self._vpnserver.server_ip,  # pylint: disable=protected-access
                             self.FWMARK if self.protocol == "wireguard" else None)
        except Exception as exc:  # pylint: disable=broad-except
            _take_back(exc)
    return changed


def _block_settings(original, family, wireguard):
    @functools.wraps(original)
    def changed(self):
        ip = original(self)
        try:
            if ip.props.method != "disabled" and not foreign_tunnel():
                _separate(ip, BLOCK_TABLE, block_rules(family, wireguard))
        except Exception as exc:  # pylint: disable=broad-except
            _take_back(exc)
        return ip
    return changed


def _way_to_server(original):
    """WireGuard's block has no gap for the server: the way there goes into its table, too. Those to earlier
    servers go: Proton forgets them when it disconnects with the permanent kill switch."""
    @functools.wraps(original)
    def changed(cls, active_connection, server_ip, gateway):
        from gi.repository import GLib, NM
        ip = active_connection.get_connection().get_setting_ip4_config()
        routes = [ip.get_route(number) for number in range(ip.get_num_routes())]
        for earlier in {route.get_dest() for route in routes if _table(route) == BLOCK_TABLE}:
            cls._remove_ipv4_routes(active_connection, earlier)  # pylint: disable=protected-access
        original(cls, active_connection, server_ip, gateway)
        route = NM.IPRoute.new(GLib.SYSDEF_AF_INET, server_ip, 32, gateway, -1)
        route.set_attribute(NM.IP_ROUTE_ATTRIBUTE_TABLE, GLib.Variant("u", BLOCK_TABLE))
        ip.add_route(route)
    return changed


def _only_blocks(original, connections):
    """Proton looks for its blocks by name only. A Wi-Fi with that name would pass for a block that is
    already up, and be deleted in its place."""
    @functools.wraps(original)
    def changed(self, conn_id):
        def find():
            found = getattr(self._nm_client, connections)()  # pylint: disable=protected-access
            return next((c for c in found if c.get_id() == conn_id and is_block(c)), None)
        return self._run_on_glib_loop_thread(find).result()  # pylint: disable=protected-access
    return changed


def _table(route) -> int:
    from gi.repository import NM
    table = route.get_attribute(NM.IP_ROUTE_ATTRIBUTE_TABLE)
    return table.unpack() if table is not None else 0


def _take_back(exc=None):
    if exc is not None:
        log.warning("Proton's library is not as expected, its routes stay as they are: %r", exc)
    while _originals:
        cls, name, method = _originals.pop()
        setattr(cls, name, method)


def _change(cls, name, parameters, make, *args):
    method = cls.__dict__[name]
    function = getattr(method, "__func__", method)
    if list(inspect.signature(function).parameters) != parameters:
        raise TypeError(f"{cls.__name__}.{name}{inspect.signature(function)}")
    new = make(function, *args)
    _originals.append((cls, name, method))
    setattr(cls, name, classmethod(new) if isinstance(method, classmethod) else new)


def block_table() -> int:
    """The routing table that new blocks get; 0 is Proton's own choice, the main one."""
    return BLOCK_TABLE if _originals else 0


def install(api) -> bool:
    """Call this before Proton's library (api: its entry point) makes a connection or a block."""
    if _originals:
        return True
    try:
        from proton.vpn.backend.networkmanager.killswitch.default import killswitch_connection as other_block
        from proton.vpn.backend.networkmanager.killswitch.default.nmclient import NMClient as OtherNMClient
        from proton.vpn.backend.networkmanager.killswitch.wireguard import killswitch_connection as wireguard_block
        from proton.vpn.backend.networkmanager.killswitch.wireguard.nmclient import NMClient
        from proton.vpn.backend.networkmanager.protocol.openvpn.openvpn import OpenVPN
        from proton.vpn.backend.networkmanager.protocol.protun.protun import Protun
        from proton.vpn.backend.networkmanager.protocol.wireguard.wireguard import Wireguard
        from proton.vpn.connection import VPNConnection
        known = (OpenVPN, Protun, Wireguard)
        methods = [cls._set_dns for cls in known]  # pylint: disable=protected-access
        for cls in api._registry.iter(VPNConnection):  # pylint: disable=protected-access
            if getattr(cls, "_set_dns", None) not in methods:
                raise TypeError(cls.__name__)      # behind this block it would not reach the internet
        for cls in known:
            _change(cls, "_set_dns", ["self"], _tunnel_settings)
        for module in (other_block, wireguard_block):
            for family in (4, 6):
                _change(module.KillSwitchConnection, f"_generate_ipv{family}_settings", ["self"],
                        _block_settings, family, module is wireguard_block)
        for client in (OtherNMClient, NMClient):
            if not callable(getattr(client, "_run_on_glib_loop_thread", None)):
                raise TypeError(client.__name__)
            _change(client, "get_active_connection", ["self", "conn_id"], _only_blocks, "get_active_connections")
            _change(client, "get_connection", ["self", "conn_id"], _only_blocks, "get_connections")
        if not callable(getattr(NMClient, "_remove_ipv4_routes", None)):
            raise TypeError(NMClient.__name__)
        _change(NMClient, "_add_ipv4_route", ["cls", "active_connection", "server_ip", "gateway"], _way_to_server)
        _try_out(int(Wireguard.FWMARK))
    except Exception as exc:  # pylint: disable=broad-except
        _take_back(exc)
        return False
    return True


def _try_out(mark):
    """Raises if this version of NetworkManager's library does not take the settings."""
    from gi.repository import NM
    for ip, family in ((NM.SettingIP4Config.new(), 4), (NM.SettingIP6Config.new(), 6)):
        _separate(ip, TUNNEL_TABLE, tunnel_rules(family, "192.0.2.1", mark) + tunnel_rules(family, "192.0.2.1")
                  + block_rules(family, wireguard=True))
        for number in range(ip.get_num_routing_rules()):
            ip.get_routing_rule(number).validate()
