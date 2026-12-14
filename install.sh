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
cd "$(dirname "$0")"

DRY_RUN=0
MENU=1
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --no-menu) MENU=0 ;;
        -h|--help) sed -n '5,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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
command -v python3 >/dev/null || die "python3 is missing. Install Python 3 with your package manager first."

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
            case "${ID:-}" in linuxmint) GUIDE="https://protonvpn.com/support/linux-vpn-mint" ;; esac ;;
    fedora) GUIDE="https://protonvpn.com/support/official-linux-vpn-fedora" ;;
    arch)   GUIDE="https://protonvpn.com/support/linux-vpn-arch" ;;
    *)      GUIDE="https://protonvpn.com/support/linux-vpn-setup" ;;
esac

# ---- 1. the official Proton VPN app ----
if ! python3 -c "import proton.vpn.core.api" 2>/dev/null; then
    die "The official Proton VPN app is not installed (its Python libraries are missing).
  Install it as described here, sign in once, then run this script again:
  $GUIDE"
fi
say "Proton VPN libraries: found"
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
if [ -x .venv/bin/python ] && grep -q "include-system-site-packages = true" .venv/pyvenv.cfg 2>/dev/null; then
    VENV_OK=1                                     # a working .venv: no venv module needed
else
    need "python3 -c 'import venv, ensurepip'" python3-venv python3 python "Python's venv module with ensurepip"
fi
need "python3 -c 'import gi'" python3-gi python3-gobject python-gobject "PyGObject (python3-gi)"
need "ldconfig -p | grep 'libxcb-cursor\\.so\\.0'" libxcb-cursor0 xcb-util-cursor xcb-util-cursor "libxcb-cursor (Qt on X11)"

if [ "${#UNKNOWN[@]}" -gt 0 ]; then
    die "Missing: $(IFS=,; echo "${UNKNOWN[*]}" | sed 's/,/, /g').
  This script knows Debian, Ubuntu, Mint, Fedora and Arch. Install these with your
  package manager, then run it again."
elif [ "${#MISSING[@]}" -gt 0 ]; then
    say "Installing system packages: ${MISSING[*]}"
    case "$FAMILY" in
        debian) run sudo apt-get install -y "${MISSING[@]}" ;;
        fedora) run sudo dnf install -y "${MISSING[@]}" ;;
        arch)   run sudo pacman -S --needed --noconfirm "${MISSING[@]}" ;;
    esac
else
    say "System packages: complete"
fi

# ---- 3. the virtual environment with PySide6 ----
if [ "$VENV_OK" = 0 ] && [ -e .venv ]; then
    warn ".venv exists but cannot see Proton's system libraries; it is created again."
    run rm -rf .venv
fi
if [ "$VENV_OK" = 0 ]; then
    say "Creating .venv"
    run python3 -m venv --system-site-packages .venv
fi
if [ -x .venv/bin/python ] && .venv/bin/python -c "import PySide6" 2>/dev/null; then
    say "Qt for Python: already installed ($(.venv/bin/python -c 'import PySide6; print(PySide6.__version__)'))"
else
    say "Installing Qt for Python (PySide6, about 300 MB download)"
    if [ "$DRY_RUN" = 0 ] && [ ! -x .venv/bin/pip ]; then
        .venv/bin/python -m ensurepip --upgrade >/dev/null
    fi
    run .venv/bin/python -m pip install --upgrade -r requirements.txt
fi

# ---- 4. check and menu entry ----
if [ "$DRY_RUN" = 0 ]; then
    .venv/bin/python -c "import PySide6, gi, proton.vpn.core.api" \
        || die "The check failed: see the error above."
    say "Check: Qt, PyGObject and Proton's libraries load"
fi
if [ "$MENU" = 1 ]; then
    say "Adding the application menu entry"
    run .venv/bin/python -c "from tunnel import desktop; desktop.set_enabled('menu', True)"
fi

echo
say "Done. Start the app from the application menu or with:"
echo "   ./run.sh            (or ./run.sh --demo to try it without connecting)"
echo "   Settings → App adds autostart, the 'apvc' command and KRunner."
