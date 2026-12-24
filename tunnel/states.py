# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the tray, KRunner and apvc call the state of the VPN. The window goes by the same values."""
from .i18n import N_, tr

STATE_TEXT = {
    "connected": N_("Geschützt"), "connecting": N_("Verbinde …"), "disconnecting": N_("Trenne …"),
    "disconnected": N_("Nicht geschützt"), "error": N_("Fehler"), "paused": N_("Pausiert"),
    "reconnecting": N_("Unterbrochen, verbinde neu …"),
}
# "connected", but not for everything: values of Backend.coverage
COVERAGE_TEXT = {"diverted": N_("Nicht vollständig geschützt"), "chosen": N_("Nur ausgewählte Apps geschützt")}


def shown_state(status: dict) -> str:
    """The state of Backend.status, with the two that the app only derives."""
    if status.get("pausedUntil"):
        return "paused"
    if status["state"] == "error" and status.get("reconnectAt"):
        return "reconnecting"
    return status["state"]


def state_label(state: str, coverage: str) -> str:
    """state: from shown_state(); coverage: from Backend.coverage."""
    return tr(COVERAGE_TEXT.get(coverage) or STATE_TEXT.get(state, state))
