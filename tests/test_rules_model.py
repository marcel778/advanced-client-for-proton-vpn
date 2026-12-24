# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Network rules, pause and Wi-Fi protection in many random orders of events, compared with a model of
what has to happen.

A stay is the time in one network. In every stay the rule for the network acts once, and where there is
none the Wi-Fi protection. What the user does counts from then on, for the whole stay. While the VPN is on
its way down, both wait; a rule that only wants a VPN, the protection and the end of a pause also wait for
what comes of an order to connect. A pause goes on until its time is over, the user or a disconnecting
rule ends it, or Proton ends the sign-in; also through a restart of the app. If a rule with a target of
its own was met during the pause, the VPN comes back there. A disconnect by the user is not final where
the app wants the VPN and has not got through yet."""
import random
import unittest

from tests.helpers import qt_app
from PySide6.QtCore import QCoreApplication, QEvent
from tunnel.backend import DEFAULT_STATUS, Backend
from tunnel.config import AppConfig
from tunnel.history import History
from tunnel.latency import LatencyStore

RUNS, STEPS = 150, 50
CONNECTING = ("connect", "profile", "list")
WIFI, OPEN, CABLE = ("wifi", "WPA2"), ("wifi", ""), ("ethernet", "")
# name: (kind of network, action of its rule, target)
NETWORKS = {"Home": (WIFI, "", ""), "Cafe": (OPEN, "", ""), "Hotel": (OPEN, "", ""), "Off": (WIFI, "disconnect", ""),
            "Fake": (OPEN, "", ""),                  # has a disconnect rule made in a protected network of this name
            "Quiet": (WIFI, "none", ""), "On": (OPEN, "connect", ""), "Swiss": (OPEN, "profile", "CH#1"),
            "List": (WIFI, "list", "NL#1"), "Empty": (WIFI, "list", ""), "Desk": (CABLE, "disconnect", ""),
            None: (("", ""), "", "")}
IDS = {"CH#1": "swiss", "NL#1": "dutch", "": "empty"}
RULES = [{"id": name, "kind": kind[0], "name": name, "action": action,
          "target": IDS[target] if action in ("profile", "list") else ""}
         for name, (kind, action, target) in {**NETWORKS, "Fake": (WIFI, "disconnect", "")}.items() if action]
CHANGES = [("", ""), ("disconnect", ""), ("connect", ""), ("none", ""), ("profile", "CH#1"), ("list", "NL#1")]
SETTINGS = {"networkRules": RULES, "wifiMode": "connect",
            "profiles": [{"id": "swiss", "name": "Swiss", "country": "CH"}],
            "serverLists": [{"id": "dutch", "name": "Dutch", "entries": ["NL"]},
                            {"id": "empty", "name": "Empty", "entries": ["XX"]}]}
SERVERS = [{"name": f"{c}#1", "country": c, "load": 1, "score": i} for i, c in enumerate(("DE", "CH", "NL", "SE"))]


class Service:
    """The VPN. An order shows its next effect with every step()."""

    def __init__(self):
        self.orders, self.queue, self.blocked, self.session = [], [], False, True

    def attach(self, backend):
        self.backend = backend

    def signed_in(self):
        return self.session

    def candidates(self, entries, *_):
        return [s for s in SERVERS if not entries or s["country"] in entries]

    def server_usable(self, name):
        return any(s["name"] == name for s in SERVERS)

    def tunnel_exists(self):
        return False

    def connect_server(self, name):
        self.orders.append(name)
        ending = [(state, "") for state, _ in self.queue if state in ("disconnecting", "disconnected")]
        ahead = [("ahead", name)] * bool(ending)            # the window shows it at once, the VPN is still going off
        self.queue = [*ahead, *ending, ("connecting", name), ("answer", name)]

    def connect_fastest(self):
        self.connect_server("DE#1")

    def connect_country(self, code):
        self.connect_server(code + "#1")

    def connect_profile(self, profile):
        self.connect_country(profile["country"])

    def disconnect(self):
        self.orders.append("off")
        # a connection that waits for its next attempt just ends
        self.queue = [("disconnecting", "")] * (self.backend.status["state"] != "error") + [("disconnected", "")]

    def keep_trying(self):
        """Every attempt is repeated here."""

    def read_traffic(self):
        return None, None

    def shutdown(self):
        """Nothing to end."""

    def show(self, state, name):
        waiting = state == "error"
        if waiting:
            self.queue = [("connecting", name), ("answer", name)]
        self.backend.update_status(state="connecting" if state == "ahead" else state, ahead=state == "ahead",
                                   server=name, countryCode=name[:2], reconnectAt=int(waiting))

    def refuse(self):
        """Nothing comes of an order to connect that shows nothing yet."""
        self.queue = []
        self.backend.update_status(state=self.backend.status["state"])
        self.backend.connect_refused()

    def step(self):
        state, name = self.queue.pop(0)
        self.show({"answer": "error" if self.blocked else "connected"}.get(state, state), name)


class Model:
    def __init__(self, network=None, last="DE#1", rules=None):
        self.orders, self.last = [], last                                # last: the protection goes back there
        self.rules = rules if rules is not None else {name: rule for name, (_, *rule) in NETWORKS.items()}
        self.vpn, self.server, self.coming = "disconnected", "", ""      # what it shows, what is ordered
        self.unseen = False                                              # to connect, and nothing shows of it yet
        self.session, self.paused, self.time_over = True, False, False
        self.paused_in = self.back_to = None
        self.restored = False                    # the pause is from before a restart, and there was no network since
        self.reason, self.rule_target, self.failed = "", None, False      # of the latest connection
        self.before = "", None, False                                    # ... and of the one it is to replace
        self.enter(network)
        self.found = True                                                # the app was started here

    def enter(self, network):
        """A stay begins."""
        self.network, self.found = network, False
        self.kind, (self.action, self.target) = NETWORKS[network][0], self.rules[network]
        self.rule_done = self.protected = self.user = self.user_off = self.up_here = self.second_look = False
        if network and self.restored:
            self.user, self.restored = self.paused and network == self.paused_in, False

    def order(self, what, reason="", rule_target=None):
        self.orders.append(what)
        self.coming, self.unseen = what, what != "off"
        if self.unseen:
            self.before = self.reason, self.rule_target, self.failed
        self.reason, self.rule_target, self.failed = reason, rule_target, False
        if what != "off":
            self.second_look = False

    @property
    def going_down(self):
        return self.vpn == "disconnecting" or self.coming == "off" and self.vpn != "disconnected"

    @property
    def coming_up(self):
        """Ordered or being tried, but there is no answer yet."""
        return self.vpn in ("connecting", "error") or self.coming not in ("", "off")

    @property
    def on(self):
        return self.vpn in ("connecting", "connected", "error") or self.coming not in ("", "off")

    @property
    def wanted(self):
        return self.action in CONNECTING or self.kind == OPEN and not self.action

    def look(self):
        """After every event: the rule or the protection acts if it is its turn."""
        if self.action and (self.session or self.action not in CONNECTING):
            if self.rule_done or self.user or self.going_down or self.paused and self.action in CONNECTING:
                return
            self.rule_done = True
            if self.action == "none":
                if self.reason == "network" and self.coming_up:
                    self.order("off")
            elif self.action == "disconnect":
                self.paused = False
                if self.on:
                    self.order("off")
            elif self.action == "connect":
                if self.unseen:                                          # it may come to nothing
                    self.rule_done = False
                elif not self.on:
                    self.order("DE#1", "network")
            elif self.target and not ((self.vpn in ("connected", "connecting") or self.unseen)
                                      and (self.found or self.rule_target == self.target)):
                self.order(self.target, "network", self.target)
        elif self.kind == OPEN and self.session and not (
                self.paused or self.user_off or self.protected or self.on or self.going_down):
            self.protected = True
            self.order(self.last, "network")

    def vpn_shows(self, state, server, ahead=False):
        self.vpn, self.server = state, server
        self.unseen &= state != "connecting" or ahead      # the others are about the time before the order
        if state in ("connected", "disconnected") and not self.unseen:
            self.coming = ""
        if state == "connected":
            self.up_here, self.reason, self.failed, self.last = True, "", False, server
        if state == "connecting" and self.paused:                        # out of the pause: the user's choice
            self.paused, self.user = False, True
        self.failed |= state == "error" and bool(self.reason)

    def user_connects(self):
        self.user = True
        self.order("SE#1")

    def user_disconnects(self):
        if self.paused:
            self.paused, self.user, self.user_off = False, True, True
            if self.vpn == "disconnected" and not self.unseen:
                return
        self.second_look |= self.wanted and self.coming_up and (
            self.failed or not self.user and not self.up_here)
        self.user = self.user_off = True
        self.order("off")

    def user_pauses(self):
        self.time_over = False
        if self.session and (self.vpn in ("connecting", "connected", "error") if not self.paused
                             else self.coming not in ("", "off")):
            if not self.paused:
                self.paused, self.paused_in, self.back_to = True, self.network, self.server
            self.user = self.user_off = True
            self.order("off")

    def pause_ends(self):
        if self.paused:
            held = "" if self.user or self.rule_done else self.target
            self.paused, self.rule_done = False, True
            self.order(held or self.back_to, "network" if held else "pause", held or None)

    def restart(self, network):
        again = Model(None, self.last, self.rules)
        again.paused, again.paused_in, again.back_to = self.paused, self.paused_in, self.back_to
        again.restored = True
        again.enter(network)
        again.found = True
        if self.vpn == "connected":
            again.vpn_shows("connected", self.server)
        return again


class RulesModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()

    def begin(self, network):
        """The app starts, in this network."""
        self.b = b = Backend(self.service, config=self.config, history=History(path=None), latency=LatencyStore(path=None))
        self.join(network)
        if self.model.vpn == "connected":
            self.service.show("connected", self.model.server)
        b.update_account(phase="ready")

    def end(self):
        self.b.shutdown()
        self.b.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def join(self, network):
        kind, security = NETWORKS[network][0]
        self.b._wifi._apply(network if kind == "wifi" else "", security,
                            {"name": network, "kind": kind, "device": "x"} if network else None)

    def happen(self, event, network, rule):
        b, m, service = self.b, self.model, self.service
        if event == "join" and network != m.network:
            m.enter(network)
            m.look()
            if m.time_over and network and not m.unseen:
                m.pause_ends()
            self.join(network)
        elif event == "step" and service.queue:
            ahead = service.queue[0][0] == "ahead"
            service.step()
            m.vpn_shows(b.status["state"], b.status["server"], ahead)
        elif event == "refused" and m.unseen and service.queue[0][0] == "connecting":
            m.coming, m.unseen = "", False
            m.reason, m.rule_target, m.failed = m.before
            m.up_here |= m.vpn == "connected"      # the service shows once more what goes on
            service.refuse()
        elif event == "login page":
            service.blocked = not service.blocked
        elif event == "recovers" and m.vpn == "error" and not m.unseen:
            if m.going_down:                       # reported before the VPN knew of the order to end
                m.vpn, m.up_here, m.last = "connected", True, m.server
            else:
                service.queue = []
                m.vpn_shows("connected", m.server)
            service.show("connected", m.server)
        elif event == "drop" and m.vpn == "connected" and not service.queue:
            service.show("error", m.server)
            m.vpn_shows("error", m.server)
        elif (event == "connected elsewhere" and m.session and m.vpn == "disconnected" and not service.queue
              and not m.reason):             # else the app takes it for the one it has ordered last
            m.orders.append("SE#1")
            m.rule_target = None
            service.connect_server("SE#1")
            service.step()
            m.vpn_shows("connecting", "SE#1")
        elif event == "connect" and m.session:
            m.user_connects()
            b.connectServer("SE#1")
        elif event == "disconnect":
            m.user_disconnects()
            b.disconnect()
        elif event == "pause":
            m.user_pauses()
            b.pause(5)
        elif event == "resume":
            m.pause_ends()
            b.resume()
        elif event == "time over" and m.paused:
            b._automation._paused_until, m.time_over = 1.0, True
            if m.network and not m.unseen:
                m.pause_ends()
            b._automation.check_pause()
        elif event == "second look" and m.second_look:
            m.second_look = False
            if m.vpn == "disconnected" and not m.paused:
                m.user = m.user_off = m.rule_done = m.protected = m.found = False
            b._second_look.stop()
            b._look_again()
        elif event == "rule changed" and m.network and (rule[0] or m.action):
            m.action, m.target = m.rules[m.network] = rule
            m.rule_done = m.user = m.found = False
            if rule[0]:
                b.addNetworkRule(m.kind[0], m.network, rule[0], IDS[rule[1]] if rule[0] in ("profile", "list") else "")
            else:
                for old in [r for r in self.config.get("networkRules") if r["name"] == m.network]:
                    b.deleteNetworkRule(old["id"])
        elif event == "restart" and m.session and m.vpn in ("connected", "disconnected") and not service.queue:
            self.end()
            self.model = m.restart(network)
            m.orders, self.model.orders = self.model.orders, m.orders
            self.begin(network)
        elif event == "session ends" and m.session:
            service.session = m.session = False
            m.paused = False
            b.session_ended()
        elif event == "sign in again":
            service.session, service.queue = True, []
            b.update_account(phase="leaving")
            service.show("disconnected", "")
            b.update_account(phase="login")
            b.update_account(phase="ready")
            old, self.model = m, Model(m.network, m.last, m.rules)
            m = self.model
            m.found = False
            for kept in ("orders", "up_here", "second_look", "reason", "rule_target", "failed"):
                setattr(m, kept, getattr(old, kept))

    def test_random_orders_of_events(self):
        events = {"join": 8, "step": 16, "login page": 2, "drop": 2, "recovers": 1, "connect": 2, "refused": 1,
                  "connected elsewhere": 1, "disconnect": 4, "pause": 4, "resume": 1, "time over": 2, "second look": 2, "restart": 1,
                  "rule changed": .5, "session ends": .2, "sign in again": .3}
        for seed in range(RUNS):
            rnd = random.Random(seed)
            self.service, self.config, self.model = Service(), AppConfig(path=None), Model()
            for key, value in SETTINGS.items():
                self.config.set(key, value)
            self.begin(None)
            story = []
            for _ in range(STEPS):
                event, = rnd.choices(list(events), events.values())
                network = rnd.choice(list(NETWORKS))
                rule = rnd.choice(CHANGES)
                story.append(f"{event} {network}" if event in ("join", "restart") else
                             f"{event} {rule}" if event == "rule changed" else event)
                self.happen(event, network, rule)
                for _ in range(3):
                    QCoreApplication.processEvents()
                self.model.look()
                m, b = self.model, self.b
                if ((m.orders, m.paused, m.second_look)
                        != (self.service.orders, b._automation.paused, b._second_look.isActive())):
                    self.fail(f"seed {seed}: {', '.join(story)}\nmodel: {m.orders[-4:]} {m.paused} {m.second_look}\n"
                              f"app:   {self.service.orders[-4:]} {b._automation.paused} {b._second_look.isActive()}\n"
                              f"{m.network} {m.vpn} {m.coming}")
            self.end()


if __name__ == "__main__":
    unittest.main()
