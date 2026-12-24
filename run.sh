#!/bin/sh
# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Advanced Client for Proton VPN. Use --demo to try the interface with test data.
cd -- "$(dirname -- "$(readlink -f -- "$0")")" || exit 1
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
# Python ignores the unknown option. Proton's split tunneling service keeps a program with this name in its
# command inside the VPN also when only chosen apps use it: outside, the app could not reach the VPN server.
exec "$PY" -X protonvpn-app -m tunnel "$@"
