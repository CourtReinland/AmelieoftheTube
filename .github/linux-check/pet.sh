#!/usr/bin/env bash
# linux-check's desktop pet job (.github/workflows/linux-check.yml, job "pet") on GitHub's Ubuntu runners themselves
# (24.04 and 26.04), not in a container: the kernel's own setting for unprivileged user namespaces (Chromium's
# sandbox) is one of the things it checks. It installs the README's Ubuntu packages for her brain Python and for Qt 6
# on X11 (libxcb-cursor0), a virtual X server with a window manager (openbox: _NET_WM_STATE_ABOVE and the stacking
# order) and a compositor (picom, which pet_check.py starts itself: her see-through window is checked without and
# with it), Mesa's software OpenGL (no GPU here) and the tools that read the screen. Then it makes envs/brain as the
# README does for that system (Ubuntu 24.04: the system's python3.12 -m venv; Ubuntu 26.04, whose python3 is newer
# than she supports: Python 3.11 from uv), with brain/requirements.txt (requirements-dev.txt for the pet tests), a
# second user for the socket check, and runs pet_check.py, which installs the pet's packages through the Use page's
# own code and opens her.
#     bash .github/linux-check/pet.sh <checkout> <out folder>
set -euo pipefail

root=$(cd -- "$1" && pwd -P)
out=$2
mkdir -p "$out"

. /etc/os-release
printf '::group::packages (%s)\n' "${PRETTY_NAME:-Linux}"
sudo apt-get update
# apparmor: apparmor_parser, for the profile README "On Linux" gives her window (pet.py --apparmor-profile)
packages=(libxcb-cursor0 xvfb openbox picom x11-utils x11-xserver-utils wmctrl xdotool imagemagick
          libgl1-mesa-dri libegl1 libglx-mesa0 apparmor)
if [[ ${VERSION_ID:-} == 24.04 ]]; then
    packages+=(python3.12-venv)                    # README, Ubuntu 24.04: her Python is the system's 3.12
fi
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${packages[@]}"
printf '::endgroup::\n'

# a runtime folder as a login session has one (/run/user/<uid>), but one that others may pass through (0711), so that
# another user's refusal comes from her own 0700 folder inside it, not from this one
XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg-run.XXXXXX)
chmod 0711 "$XDG_RUNTIME_DIR"
export XDG_RUNTIME_DIR DISPLAY=:99 LIBGL_ALWAYS_SOFTWARE=1
# Chromium's fake microphone: something for getUserMedia to open, while who may have it is still asked
export QTWEBENGINE_CHROMIUM_FLAGS=--use-fake-device-for-media-stream

Xvfb :99 -screen 0 1280x800x24 -nolisten tcp +extension Composite +extension RANDR >"$out/xvfb.log" 2>&1 &
for _ in $(seq 100); do xdpyinfo >/dev/null 2>&1 && break; sleep 0.1; done
xdpyinfo | grep -E 'dimensions|depths' || { printf 'Xvfb did not start\n' >&2; exit 1; }
xsetroot -solid '#0000ff'
openbox --sm-disable >"$out/openbox.log" 2>&1 &
for _ in $(seq 100); do xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q 'window id' && break; sleep 0.1; done

printf '::group::envs/brain (her Python -m venv, brain/requirements.txt, requirements-dev.txt)\n'
if [[ ${VERSION_ID:-} == 24.04 ]]; then
    her_python=python3
else
    # README, Ubuntu 26.04: Python 3.11 from uv (its installer puts uv in ~/.local/bin)
    if ! command -v uv >/dev/null; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
        export PATH="$HOME/.local/bin:$PATH"
    fi
    uv python install 3.11
    her_python=$(uv python find --managed-python --no-python-downloads --no-project 3.11)
fi
printf 'her Python: %s (%s); the check runs on %s\n' "$her_python" "$("$her_python" --version 2>&1)" "$(python3 --version 2>&1)"
"$her_python" -m venv "$root/envs/brain"
"$root/envs/brain/bin/python" -m pip install --disable-pip-version-check -r "$root/brain/requirements.txt" \
    -r "$root/requirements-dev.txt"
printf '::endgroup::\n'

sudo useradd --create-home --shell /bin/bash petother

status=0
(cd "$root" && python3 -I "$root/.github/linux-check/pet_check.py" "$root" "$out") || status=$?
chmod -R a+rX "$out"
exit "$status"
