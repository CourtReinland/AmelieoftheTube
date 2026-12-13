#!/bin/sh
# Linux: her desktop pet window's way under her AppArmor profile (pet.py enter_apparmor_profile, through_script).
# Ubuntu 23.10 and later let a program make user namespaces, which Chromium's sandbox needs, only under an AppArmor
# profile of its own. The profile that "envs/brain/bin/python pet.py --apparmor-profile" prints names this file by its
# path, so the kernel puts it under that profile when pet.py executes it. It then runs the command it was given in its
# place: pet.py's own Python with pet.py's own command line, which keeps the profile (a profile in unconfined mode
# passes itself on to a program that no profile names). pet.py executes this file itself; it does not start her window.
if [ "$#" -eq 0 ]; then
    echo "scripts/pet_apparmor.sh: pet.py executes this file itself; it does not start her window" >&2
    exit 2
fi
exec "$@"
