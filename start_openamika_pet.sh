#!/usr/bin/env bash
# Start OpenAmika with her desktop pet window instead of the browser page (launch.py --pet, pet.py).
# started with sh (dash on Ubuntu, bash's POSIX mode on Arch): this is a bash script (scripts/setup_linux.sh says more)
if [ -z "${BASH_VERSION:-}" ] || shopt -oq posix; then unset POSIXLY_CORRECT; exec bash "$0" "$@"; fi
set -euo pipefail

root=$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd -P)   # through a link too
exec "$root/start_openamika.sh" --pet "$@"
