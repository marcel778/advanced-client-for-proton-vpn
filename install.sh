#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Sets up Advanced Client for Proton VPN in this folder:
#   1. checks that the official Proton VPN app (its libraries) is installed,
#   2. installs the few missing system packages (asks for your password once),
#   3. creates .venv with Qt for Python (PySide6) from PyPI,
#   4. adds an application menu entry.
# Works on Debian, Ubuntu, Linux Mint and their relatives, Fedora and Arch Linux.
#
# Usage: ./install.sh [--dry-run] [--no-menu]
#   --dry-run   only show what would be done
#   --no-menu   no application menu entry (add it later in Settings → App)

set -euo pipefail
SELF="$(readlink -f -- "$0")"
cd -- "$(dirname -- "$SELF")"
PATH="$PATH:/usr/sbin:/sbin"            # ldconfig is there; Debian leaves them out for normal users
# The system's Python: one from conda, pyenv or Homebrew may come first in PATH, but does
# not see Proton's libraries.
SYSPY="${SYSPY:-/usr/bin/python3}"      # SYSPY: for testing
[ -x "$SYSPY" ] || SYSPY=python3

DRY_RUN=0
MENU=1
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --no-menu) MENU=0 ;;
        -h|--help) sed -n '5,15p' "$SELF" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    esac
done

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }
run()  {
    if [ "$DRY_RUN" = 1 ]; then printf '   would run: %s\n' "$*"; else "$@"; fi
}

[ "$(id -u)" -ne 0 ] || die "Run this as your normal user, not as root. It asks for sudo when it needs it."
command -v "$SYSPY" >/dev/null || die "python3 is missing. Install Python 3 with your package manager first."

# ---- which family of distributions ----
. "${OS_RELEASE:-/etc/os-release}" 2>/dev/null || true   # OS_RELEASE: for testing
FAMILY=""
for id in ${ID:-} ${ID_LIKE:-}; do
    case "$id" in
        debian|ubuntu) FAMILY=debian; break ;;
        fedora|rhel)   FAMILY=fedora; break ;;
        arch)          FAMILY=arch;   break ;;
    esac
done
say "System: ${PRETTY_NAME:-unknown} (${FAMILY:-not recognised})"

case "$FAMILY" in
    debian) GUIDE="https://protonvpn.com/support/linux-vpn-debian-ubuntu"
            case "${ID:-}" in linuxmint) GUIDE="https://protonvpn.com/support/linux-vpn-mint" ;; esac
            INSTALL=(apt-get install -y); BREEZE=breeze-icon-theme ;;
    fedora) GUIDE="https://protonvpn.com/support/official-linux-vpn-fedora"
            INSTALL=(dnf install -y); BREEZE=breeze-icon-theme ;;
    arch)   GUIDE="https://protonvpn.com/support/linux-vpn-arch"
            INSTALL=(pacman -S --needed --noconfirm); BREEZE=breeze-icons ;;
    *)      GUIDE="https://protonvpn.com/support/linux-vpn-setup" ;;
esac

# ---- 1. the official Proton VPN app ----
if ! "$SYSPY" -c "import proton.vpn.core.api" 2>/dev/null; then
    die "The official Proton VPN app is not installed (its Python libraries are missing).
  Install it as described here, sign in once, then run this script again:
  $GUIDE"
fi
say "Proton VPN libraries: found"
CORE="$("$SYSPY" -c "from importlib.metadata import version; print(version('proton-vpn-api-core'))" 2>/dev/null || true)"
if [[ "${CORE%%.*}" =~ ^[0-9]+$ ]] && [ "${CORE%%.*}" -gt 5 ]; then
    warn "Proton's library has version $CORE, the app was tested with 5.1.2. If something does not work, please report it."
fi
command -v nmcli >/dev/null || warn "nmcli (NetworkManager) not found. Proton's app needs NetworkManager to connect."

# ---- 2. system packages: what is missing, and its package name here ----
MISSING=()
UNKNOWN=()   # missing pieces on a distribution this script does not know
need() {   # need <check command> <debian> <fedora> <arch> <description>
    if ! eval "$1" >/dev/null 2>&1; then
        case "$FAMILY" in
            debian) MISSING+=("$2") ;;
            fedora) MISSING+=("$3") ;;
            arch)   MISSING+=("$4") ;;
            *)      UNKNOWN+=("$5") ;;
        esac
    fi
}
VENV_OK=0
# After a system upgrade with a new Python, .venv still has the packages of the old one. One
# made by hand may belong to another Python (conda, say), which cannot load Proton's libraries.
if [ -x .venv/bin/python ] && grep -q "include-system-site-packages = true" .venv/pyvenv.cfg 2>/dev/null \
   && .venv/bin/python -c 'import os, sys, sysconfig; sys.exit(not os.path.isdir(sysconfig.get_path("purelib")))' \
   && .venv/bin/python -c "import proton.vpn.core.api" 2>/dev/null; then
    VENV_OK=1
fi
if [ "$VENV_OK" = 0 ] || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    need "'$SYSPY' -c 'import venv, ensurepip'" python3-venv python3 python "Python's venv module with ensurepip"
fi
need "'$SYSPY' -c 'import gi'" python3-gi python3-gobject python-gobject "PyGObject (python3-gi)"
need "ldconfig -p | grep 'libxcb-cursor\\.so\\.0'" libxcb-cursor0 xcb-util-cursor xcb-util-cursor "libxcb-cursor (Qt on X11)"

if [ "${#UNKNOWN[@]}" -gt 0 ]; then
    die "Missing: $(IFS=,; echo "${UNKNOWN[*]}" | sed 's/,/, /g').
  This script knows Debian, Ubuntu, Mint, Fedora and Arch. Install these with your
  package manager, then run it again."
elif [ "${#MISSING[@]}" -gt 0 ]; then
    say "Installing system packages: ${MISSING[*]}"
    run sudo "${INSTALL[@]}" "${MISSING[@]}" || die "Could not install: ${MISSING[*]}
  If you may not install packages, ask an administrator to install them, then run this
  script again."
else
    say "System packages: complete"
fi

# Other icon themes, such as GNOME's Adwaita, have hardly any of the icons in the window. The
# app runs without them, so nothing here ends the installation.
if [ ! -f "${ICONS:-/usr/share/icons}/breeze/index.theme" ]; then      # ICONS: for testing
    { [ -n "$FAMILY" ] && say "Installing the Breeze icon theme" && run sudo "${INSTALL[@]}" "$BREEZE"; } ||
        warn "The Breeze icon theme is missing: without it, buttons may be invisible. Please install it with
  your package manager; the package is usually called breeze-icon-theme or breeze-icons."
fi

# ---- 3. the virtual environment with PySide6 ----
if [ "$VENV_OK" = 0 ] && [ -e .venv ]; then
    warn ".venv does not fit this system's Python or cannot see Proton's libraries; it is created again."
    run rm -rf .venv
fi
if [ "$VENV_OK" = 0 ]; then
    say "Creating .venv"
    run "$SYSPY" -m venv --system-site-packages .venv
fi
if [ "$DRY_RUN" = 0 ] && ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    .venv/bin/python -m ensurepip --upgrade >/dev/null
fi
# Always asked: pip finds a version that is too old or an installation that broke off, and
# downloads nothing when all is there.
PIP=(.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt)
say "Qt for Python (PySide6, about 90 MB to download the first time)"
run "${PIP[@]}"

# ---- 4. check and menu entry ----
loads() {   # everything the app imports from outside
    .venv/bin/python -c "import gi, proton.vpn.core.api
from PySide6 import QtCore, QtDBus, QtGui, QtQml, QtQuick, QtQuickControls2, QtWidgets"
}
if [ "$DRY_RUN" = 0 ]; then
    if ! loads 2>/dev/null; then
        warn "Qt for Python is incomplete; it is installed again."
        "${PIP[@]}" --force-reinstall
        loads || die "The check failed: see the error above."
    fi
    say "Check: Qt, PyGObject and Proton's libraries load"
fi
if [ "$MENU" = 1 ]; then
    say "Adding the application menu entry"
    # one that works stays: it may have been edited
    run .venv/bin/python -c "from tunnel import desktop; desktop.refresh_installed()
desktop.is_enabled('menu') or desktop.set_enabled('menu', True)"
fi

echo
say "Done. Start the app from the application menu or with:"
echo "   ./run.sh            (or ./run.sh --demo to try it without connecting)"
echo "   Settings → App adds autostart, the 'apvc' command and KRunner."
