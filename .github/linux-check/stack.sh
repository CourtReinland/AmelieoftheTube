#!/usr/bin/env bash
# linux-check (.github/workflows/linux-check.yml): the whole of her on a real Linux machine without a GPU, as a person
# runs her from the README's Linux section. Run as a normal user, on a machine that has the README's packages.
#
#   bash stack.sh <source checkout> <work folder> <output folder>
#
# <work folder>/upstream is a clone of the source that stands in for GitHub, and <work folder>/Open Amika (a space in
# the name on purpose) is her folder, cloned from it. Every command runs from the work folder, not from hers. A check
# that fails ends the run with an ::error:: line; what cannot run here (no GPU, no API key, her license not accepted
# for this run) is written into the summary as not tested, never as passed. The output folder gets every log.
#
# OA_VOICE=engine (the default) installs her voice server without her voice, her Live2D model and the paper doll;
# OA_VOICE=full accepts their license (personal use, 18+) for this run and downloads them: the setup's self-test has
# her say a line on the CPU (its length and loudness are checked), launch.py --check and her stage must find all
# three, and the running stack has her say one English sentence (/api/tts_say, the Setup page's "Hear her say it")
# whose audio goes to her ears (/api/v1/asr), which must hear most of its words in one of at most three takes (each
# take is told in the row: her voice is sampled, and a take can come out short). None of it reaches the output folder: her
# audio stays in the work folder, her models are fetched and not kept, and the workflow uploads only what
# probe.py outgoing lets through. HF_TOKEN, when set, is used by the setups for the Hugging Face downloads (it is never
# written to the output). OA_EXPECT_PYTHON and OA_EXPECT_PYTHON_FROM (in_container.sh) are the Python the README names
# for this system and where it comes from (apt or uv).
set -euo pipefail

src=$(cd -- "$1" && pwd -P)
mkdir -p -- "$2" "$3"
work=$(cd -- "$2" && pwd -P)
out=$(cd -- "$3" && pwd -P)
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
voice=${OA_VOICE:-engine}
install="$work/Open Amika"
upstream="$work/upstream"
py="$install/envs/brain/bin/python"        # her brain python, once the setup made it: it runs probe.py
probe="$here/probe.py"
[[ $voice == full ]] || voice=engine
[[ -n ${HF_TOKEN:-} ]] || unset HF_TOKEN
unset DISPLAY WAYLAND_DISPLAY BROWSER      # a server: no graphical session, so she cannot open a browser
mkdir -p "$out/http"

rows=()
current=start
launchers=()

row() {      # row <what> <result> <detail>: a line of the summary, and on screen now
    rows+=("| $1 | $2 | ${3//|/\\|} |")
    printf '[%s] %s: %s\n' "$2" "$1" "$3"
}
fail() {
    printf '::endgroup::\n::error title=linux-check (%s)::%s\n' "$current" "$*"
    row "$current" "**FAILED**" "$*"
    exit 1
}
step() {
    current=$1
    printf '::group::%s\n' "$1"
    t0=$SECONDS
}
end_step() { printf '::endgroup::\n'; }
took() { printf '%s s' "$((SECONDS - t0))"; }
in_dir() { local dir=$1; shift; (cd -- "$dir" && exec "$@"); }
run() {      # run <name> <command…>: its output on screen and in <output>/<name>.txt; its exit code in $rc
    local name=$1; shift
    set +e
    "$@" 2>&1 | tee "$out/$name.txt"
    rc=${PIPESTATUS[0]}
    set -e
    printf '[exit %s] %s\n' "$rc" "$name"
}
probe() { "$py" -I "$probe" "$@"; }
backups() { local n=0 file; for file in "$install"/backups/update-*.zip; do [[ -e $file ]] && n=$((n + 1)); done; echo "$n"; }
ended() {    # ended <pid>: the exit code of a launcher started here (it has ended), into $launcher_rc
    launcher_rc=0
    wait "$1" || launcher_rc=$?
}

start_her() {   # start_her <name>: ./start_openamika.sh in the background, in a process group of its own (a terminal's)
    set -m
    (cd -- "$work" && exec "$install/start_openamika.sh" </dev/null >"$out/$1.console.txt" 2>&1) &
    launcher=$!
    set +m
    launchers+=("$launcher")
    printf 'started ./start_openamika.sh: launcher pid %s\n' "$launcher"
}

finish() {
    local status=$?
    set +e
    trap - EXIT
    printf '::group::cleanup and logs\n'
    for pid in "${launchers[@]}"; do
        if kill -0 "$pid" 2>/dev/null; then
            printf 'launcher %s still runs: stopping it\n' "$pid"
            kill -TERM "$pid"
        fi
    done
    if [[ -x $install/stop_openamika.sh ]]; then
        in_dir "$work" "$install/stop_openamika.sh" >"$out/cleanup-stop.txt" 2>&1
    fi
    [[ -x $py ]] && in_dir "$install" "$py" launch.py --diagnose >"$out/diagnose.txt" 2>&1   # its zip lands in logs/
    [[ -d $install/logs ]] && cp -r "$install/logs" "$out/logs"
    [[ -f $install/settings.json ]] && cp "$install/settings.json" "$out/settings.json"
    { df -h "$work" /; free -m; du -sh "$install/envs" "$install/vendor/tts-engine" "$install/speech/models" \
        "${HF_HOME:-${XDG_CACHE_HOME:-$HOME/.cache}/huggingface}" "${XDG_CACHE_HOME:-$HOME/.cache}/pip"; } >"$out/disk.txt" 2>&1
    if [[ -n ${HF_TOKEN:-} ]]; then          # nothing should hold it; if something does, it does not leave the runner
        if [[ -x $py ]]; then                # a zip's members too: the diagnose zip is deflated, grep cannot see in
            "$py" -I "$probe" scrub "$out"
        else
            find "$out" -name '*.zip' -type f -delete -printf '::warning::%P was left out of the logs (not read through)\n'
        fi
        grep -rlF -- "$HF_TOKEN" "$out" 2>/dev/null | while IFS= read -r file; do
            rm -f -- "$file"
            printf '::warning::%s held the Hugging Face token and was left out of the logs\n' "${file#"$out"/}"
        done
    fi
    chmod -R a+rX -- "$out" 2>/dev/null || true   # the runner's own user uploads them: in a container it is another
    printf '::endgroup::\n'
    {
        printf '## linux-check: %s\n\n' "${os_name:-Linux}"
        printf 'Her folder: `%s` (a git clone), as user `%s`; her voice server: **%s**.\n\n' "$install" "$(id -un)" "$voice"
        printf '| what | result | detail |\n|---|---|---|\n'
        printf '%s\n' "${rows[@]}"
        printf '\n### Not tested here\n\n'
        printf -- '- **Her CUDA builds on an NVIDIA card** (the setup without `--cpu`; speech recognition, memory and voice on the GPU): GitHub'"'"'s runners have no GPU. The CPU builds the README names for a PC without an NVIDIA card were installed and run instead.\n'
        printf -- '- **Her eyes** (the camera model): they need a 16 GB GPU, so the setup leaves them off.\n'
        printf -- '- **Her answers**: her brain runs and answers its health check, but no reply is generated: there is no OpenRouter key and no Ollama here.\n'
        if [[ $voice == full ]]; then
            printf -- '- **Her ears on a person'"'"'s voice**: they heard her own voice (the line she said through /api/tts_say), not a person speaking into a microphone; what they heard in a second of quiet is not checked.\n'
            printf -- '- **A browser**: there is no display. Her pages and their files were fetched, not rendered, and so were her Live2D model and the paper doll (as the stage asks for them, not drawn); the microphone, the stage and the sounds were not used, and her voice was not played (tests.yml'"'"'s browser job renders the pages in Chromium).\n'
        else
            printf -- '- **Her ears on speech**: no recording of a voice is in the repository, so speech recognition was sent a second of quiet: the model loaded, decoded it and answered, and the words it heard there (a model hears something in quiet too) are not checked.\n'
            printf -- '- **Her voice, her Live2D model and the paper doll**: one license (personal use, 18+) covers them, and this run did not accept it (run the workflow with voice: full). Her voice server'"'"'s install was tested; without her voice it is not hers, so its rows are not counted.\n'
            printf -- '- **A browser**: there is no display. Her pages and their files were fetched, not rendered; the microphone, the stage and the sounds were not used (tests.yml'"'"'s browser job renders the pages in Chromium).\n'
        fi
        printf -- '- **Discord and Telegram on a real bot**: no token here. discord.py in her speech environment, `launch.py --check` with Discord switched on, the messengers service'"'"'s status and a save from the Setup page were checked; no bot connected, and no message was sent or answered.\n'
        printf -- '- **Hermes, nanoMuse, the smart home**: none is set up here.\n'
        printf -- '- **A terminal window on a desktop**: she ran in a pseudo-terminal (her dashboard drew there, and closing it sent SIGHUP), and Ctrl+C was sent as SIGINT to her process group, as a terminal does; no terminal emulator, desktop session or login manager was used.\n'
        printf -- '- **A desktop installation**: this was a fresh %s container on GitHub'"'"'s Ubuntu runner (its kernel), with the README'"'"'s packages and no compiler; a desktop has more installed.\n' "${os_name:-Linux}"
    } >"$out/summary.md"
    [[ -n ${GITHUB_STEP_SUMMARY:-} ]] && cat "$out/summary.md" >>"$GITHUB_STEP_SUMMARY"
    exit "$status"
}
trap finish EXIT

# ── the machine ───────────────────────────────────────────────────────────────────────────
step "the machine"
os_name=$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-$ID}")
os_id=$(. /etc/os-release && printf '%s-%s' "$ID" "${VERSION_ID:-}")      # ubuntu-24.04, ubuntu-26.04, arch-
# uv where its installer puts it, which is not on PATH until a new terminal reads the profile it edited
uv_bin=$(bash -c 'source "$1/scripts/setup_linux.sh" && openamika_uv' uv "$src" 2>/dev/null || true)
system_python=$(command -v python3 2>/dev/null || true)
system_python_version=$([[ -n $system_python ]] && "$system_python" -I -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || true)
archive=()       # what apt offers for her Python, on a system with apt: "python3.12 3.12.3-1ubuntu0.9", "python3.11 none"
if command -v apt-cache >/dev/null; then
    for package in python3 python3.11 python3.12 python3.13 python3.14 pipx; do
        policy=$({ apt-cache policy "$package" 2>/dev/null || true; } | sed -n 's/^ *Candidate: *//p' | sed -n 1p)
        [[ -n $policy && $policy != '(none)' ]] || policy=none
        archive+=("$package $policy")
    done
fi
{
    uname -a; printf '%s\n' "$os_name"; id; nproc; free -m; df -h "$work" /
    git --version
    for tool in python3 python3.11 python3.12 uv sudo nvidia-smi cc gcc g++ sh; do
        printf '%-12s %s\n' "$tool" "$(command -v "$tool" || printf 'not found')"
    done
    printf 'python3 --version: %s\n' "${system_python_version:-no python3 here}"
    if [[ -n $uv_bin ]]; then
        printf 'uv: %s (%s)\n' "$uv_bin" "$("$uv_bin" --version 2>&1)"
        "$uv_bin" python list --only-installed 2>&1 || true
    else
        printf 'uv: not on PATH, nor where its installer puts it\n'
    fi
    if ((${#archive[@]})); then
        printf 'apt-cache policy, candidate: %s\n' "${archive[@]}"
    fi
} 2>&1 | tee "$out/machine.txt"
gpu="no GPU"
command -v nvidia-smi >/dev/null && gpu="nvidia-smi present"
compilers=$({ command -v cc gcc g++ c++ clang || true; } 2>/dev/null | paste -sd ' ' -)   # a fresh desktop has none
row "machine" "info" "$os_name, kernel $(uname -r), $(nproc) CPUs, $(free -g | awk '/^Mem:/{print $2}') GB RAM, $gpu, $(df -h "$work" | awk 'NR==2{print $4}') free, ${compilers:-no C compiler}"
if ((${#archive[@]})); then
    facts="python3 ${system_python_version:-not installed}; apt has $(printf '%s, ' "${archive[@]}")"
    facts=${facts%, }
    if [[ $os_id == ubuntu-26.04 ]]; then
        # The README's sentence for Ubuntu 26.04: its own python3 is newer than 3.12 and apt has no python3.11 or
        # python3.12, so her Python 3.11 comes from uv. If the archive says otherwise here, the README is wrong.
        newer=0
        [[ $system_python_version =~ ^3\.([0-9]+)\. ]] && ((BASH_REMATCH[1] > 12)) && newer=1
        if ((!newer)) || [[ " ${archive[*]} " != *" python3.11 none "* || " ${archive[*]} " != *" python3.12 none "* ]]; then
            fail "the README says that Ubuntu 26.04's own python3 is newer than 3.12 and that apt has no python3.11 or python3.12, which is not so here: $facts"
        fi
        row "Python on Ubuntu 26.04" "ok" "as the README says: its python3 is newer than she supports and apt has no python3.11 or python3.12, so her 3.11 comes from uv ($facts)"
    else
        row "Python in the archive" "info" "$facts"
    fi
fi
end_step

# ── her folder ────────────────────────────────────────────────────────────────────────────
step "her folder: a git clone, with a space in its path"
rm -rf -- "$upstream" "$install"
git -c safe.directory='*' clone -q --no-local -- "$src" "$upstream"
git -C "$upstream" checkout -q -B main
git clone -q -- "$upstream" "$install"
row "clone" "ok" "$(git -C "$install" log -1 --format='%h %s')"
end_step

# ── the core setup (README, Linux step 2), twice, and its check ─────────────────────────────
step "core setup: ./scripts/setup_linux.sh --cpu"
run setup-core in_dir "$work" "$install/scripts/setup_linux.sh" --cpu </dev/null
((rc == 0)) || fail "./scripts/setup_linux.sh --cpu ended with exit code $rc (setup-core.txt)"
[[ -x $py ]] || fail "the setup ended with 0 but made no $py"
probe settings "$install" | tee "$out/settings-check.txt" || fail "settings.json is not what the setup writes on Linux"
read -r brain_port chat_port messengers_port embedder_port tts_port < <(sed -n 's/^PORTS //p' "$out/settings-check.txt" |
    sed 's/[a-z]*=//g') || fail "her ports are not in settings.json"
want_python=${OA_EXPECT_PYTHON:-}      # the Python the README names for this distribution (in_container.sh)
want_from=${OA_EXPECT_PYTHON_FROM:-}   # and where it comes from: apt (the system's /usr) or uv
if [[ -n $want_python ]]; then
    probe versions "$install" "$want_python" envs/brain/bin/python envs/speech/bin/python envs/embed/bin/python |
        tee "$out/python-versions.txt" || fail "her environments are not on Python $want_python, the README's for $os_name"
fi
if [[ -n $want_from ]]; then
    probe base "$py" "$want_from" "$uv_bin" | tee -a "$out/python-versions.txt" ||
        fail "her environments' Python is not $want_from's, as the README says for $os_name (python-versions.txt)"
fi
from_text=
[[ $want_from == uv ]] && from_text=", uv's"
[[ $want_from == apt ]] && from_text=", the system's"
row "core setup" "ok" "$(took), from another folder; settings.json: envs/<name>/bin/python as written, CPU${want_python:+; Python $want_python$from_text}"
# Discord (Setup → Text her) needs discord.py where the messengers service runs: speech/requirements.txt brings it
run discord-py in_dir "$install" envs/speech/bin/python -I -c 'import discord; print("discord.py", discord.__version__)' </dev/null
((rc == 0)) || fail "envs/speech/bin/python cannot import discord.py after the setup (discord-py.txt)"
row "discord.py" "ok" "$(tail -n 1 "$out/discord-py.txt") imports in envs/speech/bin/python, where the messengers service runs (speech/requirements.txt)"
end_step

step "core setup, run again"
run setup-core-again in_dir "$install" ./scripts/setup_linux.sh --cpu </dev/null
((rc == 0)) || fail "the second run ended with exit code $rc (setup-core-again.txt)"
# "kept" is what it says, not only exit 0: no environment made again, no pip install, no model downloaded again
again=$(grep -E '^\[setup\] \$ .* -m (venv|pip install)|^\[setup\] downloading |^  downloading ' \
    "$out/setup-core-again.txt" || true)
[[ -z $again ]] || fail "the second run installed or downloaded again: ${again%%$'\n'*} (setup-core-again.txt)"
row "core setup, run again" "ok" "$(took): what was installed is checked and kept (no venv, pip install or download)"
run setup-core-check in_dir "$install" ./scripts/setup_linux.sh --check </dev/null
((rc == 0)) || fail "./scripts/setup_linux.sh --check ended with exit code $rc (setup-core-check.txt)"
row "./scripts/setup_linux.sh --check" "ok" "exit 0"
sh_is=$(readlink -f -- "$(command -v sh)")      # dash on Ubuntu; bash on Arch, which runs in its POSIX mode as sh
# -x shows the hand-over: sh traces its first line up to "exec bash", and the bash it starts does not trace. On Arch
# exit 0 alone would not show it: the script may well run in bash's POSIX mode too.
run setup-core-check-sh in_dir "$install" sh -x ./scripts/setup_linux.sh --check </dev/null
((rc == 0)) || fail "sh ./scripts/setup_linux.sh --check ended with exit code $rc (sh is $sh_is; setup-core-check-sh.txt)"
grep -q '^+ exec bash ' "$out/setup-core-check-sh.txt" ||
    fail "sh ./scripts/setup_linux.sh --check did not hand over to bash (sh is $sh_is; setup-core-check-sh.txt)"
row "sh ./scripts/setup_linux.sh --check" "ok" "exit 0; sh is $sh_is, and the script handed over to bash (sh -x: exec bash)"
if ((EUID != 0)) && sudo -n true 2>/dev/null; then
    run sudo-setup in_dir "$install" sudo -n ./scripts/setup_linux.sh --check </dev/null
    ((rc == 1)) && grep -q 'runs as root (sudo?)' "$out/sudo-setup.txt" ||
        fail "sudo ./scripts/setup_linux.sh in her folder was not refused (exit $rc)"
    rooted=$(find "$install" -user 0 -print -quit 2>/dev/null || true)
    [[ -z $rooted ]] || fail "sudo ./scripts/setup_linux.sh left a file that belongs to root in her folder: $rooted"
    row "sudo ./scripts/setup_linux.sh" "ok" "refused in her folder, before anything is made (nothing in it belongs to root)"
else
    row "sudo ./scripts/setup_linux.sh" "not tested" "no sudo here that runs without a password, or already root"
fi
end_step

# ── her voice server (README, Linux step 2, second line) ───────────────────────────────────
step "voice setup: envs/brain/bin/python scripts/setup_tts.py --cpu ($voice)"
if [[ $voice == full ]]; then
    voice_args=(--cpu --accept-voice-license --self-test)
    verify_args=(--verify)
else
    voice_args=(--cpu --skip-voice --skip-avatar --skip-paper-doll)
    verify_args=(--verify --skip-voice --skip-avatar --skip-paper-doll)
fi
run setup-voice in_dir "$install" envs/brain/bin/python scripts/setup_tts.py "${voice_args[@]}" </dev/null
# with voice: full, --self-test starts her voice server once and has her say 【happy2】.おかえりなさい。今日もおつかれさま。;
# its WAV stays in her folder (vendor/tts-engine/cache/self-test.wav), and only what it is goes into the logs
selftest=$(sed -n 's/^  \(OK\|!!\|--\) *self-test  *//p' "$out/setup-voice.txt" | tail -n 1)
((rc == 0)) || fail "setup_tts.py ${voice_args[*]} ended with exit code $rc${selftest:+ (its self-test: $selftest)} (setup-voice.txt)"
row "voice setup" "ok" "$(took): setup_tts.py ${voice_args[*]}"
if [[ $voice == full ]]; then
    grep -q '^  OK self-test ' "$out/setup-voice.txt" ||
        fail "the voice setup's self-test did not synthesize her line: ${selftest:-it wrote no self-test row} (setup-voice.txt)"
    cp "$install/vendor/tts-engine/cache/self-test.log" "$out/self-test.log" 2>/dev/null || true   # her server's log
    probe wav-info "$install/vendor/tts-engine/cache/self-test.wav" 1.0 | tee "$out/self-test-audio.txt" ||
        fail "the self-test's audio is not her saying a line (self-test-audio.txt)"
    row "her voice in the self-test" "ok" "on the CPU she said おかえりなさい。今日もおつかれさま。: $(sed -n 's/^AUDIO //p' "$out/self-test-audio.txt"); ${selftest%% -> *} (the WAV stays on the runner)"
fi
run setup-voice-verify in_dir "$install" envs/brain/bin/python scripts/setup_tts.py "${verify_args[@]}" </dev/null
((rc == 0)) || fail "setup_tts.py ${verify_args[*]} ended with exit code $rc (setup-voice-verify.txt)"
row "setup_tts.py ${verify_args[*]}" "ok" "exit 0"
if [[ -n $want_python ]]; then
    probe versions "$install" "$want_python" vendor/tts-engine/.venv/bin/python | tee -a "$out/python-versions.txt" ||
        fail "her voice server's environment is not on Python $want_python"
fi
# pip says "Building wheel for <name>" for a package that came without a wheel for this Python and was built here.
# There is no compiler here, as on a fresh desktop: a package with C or C++ code would have stopped the setup, so what
# was built is plain Python. Were a compiler here, a build would hide what a desktop without one cannot install.
built=$({ grep -ho 'Building wheel for [^ ]*' "$out"/setup-core*.txt "$out/setup-voice.txt" 2>/dev/null || true; } |
    awk '{print $4}' | sort -u | paste -sd ' ' -)
if [[ -n $compilers && -n $built ]]; then
    fail "built from source here with a compiler ($compilers), which a fresh desktop does not have: $built"
fi
row "built from source" "$([[ -n $built ]] && echo info || echo ok)" "${built:-nothing: every package came as a wheel}${built:+ (no compiler here: plain Python only)}"
end_step

# ── the pre-flight: launch.py --check, and a port another program holds ───────────────────────
step "pre-flight: envs/brain/bin/python launch.py --check"
run preflight-check in_dir "$install" envs/brain/bin/python launch.py --check </dev/null
cp "$install/logs/preflight.json" "$out/preflight-check.json" || fail "launch.py --check wrote no logs/preflight.json (exit $rc)"
probe preflight "$out/preflight-check.json" check "$voice" || fail "launch.py --check: a row is not as expected"
row "launch.py --check" "ok" "exit $rc; every row of her environments, models and ports OK (the others are in preflight-check.txt)"
if [[ $voice == full ]]; then
    probe licensed "$out/preflight-check.json" | tee "$out/licensed-check.txt" ||
        fail "launch.py --check does not find her voice, her Live2D model and the paper doll (licensed-check.txt)"
    row "her voice, Live2D model and paper doll" "ok" "launch.py --check finds each: $(head -n 1 "$out/licensed-check.txt")"
fi
# With Discord switched on and a token in config/messengers.json the check also asks envs/speech for discord.py, and
# a missing one is a warning row of its own ("speech_python discord.py"). The token is a stand-in for this check
# only: --check starts nothing, so nothing sends it, and the file goes again before her first start.
[[ ! -e $install/config/messengers.json ]] || fail "config/messengers.json is there before anything saved it"
printf '%s\n' '{"discord": {"enabled": true, "token": "linux-check stand-in, never sent"}}' >"$install/config/messengers.json"
run preflight-discord in_dir "$install" envs/brain/bin/python launch.py --check </dev/null
rm -f -- "$install/config/messengers.json"
cp "$install/logs/preflight.json" "$out/preflight-discord.json" || fail "launch.py --check with Discord on wrote no logs/preflight.json (exit $rc)"
probe preflight "$out/preflight-discord.json" check "$voice" || fail "launch.py --check with Discord on: a row is not as expected"
probe absent "$out/preflight-discord.json" 'speech_python discord.py' ||
    fail "launch.py --check with Discord on warns that envs/speech has no discord.py (preflight-discord.txt)"
row "launch.py --check with Discord on" "ok" "exit $rc; speech_python imports OK, and no \"speech_python discord.py\" warning (Discord on with a stand-in token for this check only)"
"$py" -I "$probe" hold "$messengers_port" "$out/hold.ready" &      # another program on her messengers port
holder=$!
for _ in $(seq 100); do [[ -s $out/hold.ready ]] && break; sleep 0.1; done
[[ -s $out/hold.ready ]] || fail "could not hold port $messengers_port for the check"
run preflight-port-held in_dir "$install" envs/brain/bin/python launch.py --check </dev/null
kill "$holder"; wait "$holder" 2>/dev/null || true
probe port-row "$install/logs/preflight.json" 'messengers port' "$(cat "$out/hold.ready")" ||
    fail "a port held by another program was not named with its pid"
row "a port another program holds" "ok" "the pre-flight names it with its pid ($messengers_port, /proc/net/tcp)"
# The start and stop scripts' own Python (openamika_tool_python reads settings.json with it), in their bash -x trace
# (BASH_XTRACEFD: the trace in a file of its own). ./start_openamika.sh --check runs a start's lines up to launch.py,
# which then only checks; ./update_openamika.sh is traced when it runs below.
run start-check in_dir "$work" env BASH_XTRACEFD=9 bash -x "$install/start_openamika.sh" --check </dev/null \
    9>"$out/start-check.trace.txt"
run stop-check in_dir "$work" env BASH_XTRACEFD=9 bash -x "$install/stop_openamika.sh" --check </dev/null \
    9>"$out/stop-check.trace.txt"
((rc == 0)) || fail "./stop_openamika.sh --check gave $rc before her first start (stop-check.txt)"
end_step

# ── start her, and look at every part ─────────────────────────────────────────────────────────
check_running() {   # check_running <name>: her launcher $launcher is up; every part answers
    local name=$1 body tries=0
    probe instance "$install" "$launcher" embedder brain speech messengers $([[ $voice == full ]] && echo tts) ||
        fail "logs/instance.json does not match the processes"
    curl -fsS --max-time 30 -o "$out/http/$name-brain.json" "http://127.0.0.1:$brain_port/api/evo/health" ||
        fail "her brain does not answer at $brain_port"
    probe json "$out/http/$name-brain.json" app=OpenAmika || fail "her brain's health is not hers"
    curl -fsS --max-time 30 -o "$out/http/$name-speech.json" "http://127.0.0.1:$chat_port/health" ||
        fail "her speech gateway does not answer at $chat_port"
    probe json "$out/http/$name-speech.json" app=OpenAmika cuda_available=False || fail "the gateway's health is not as expected"
    # the messengers service answers before its Socket.IO client has reached her brain, which serves Socket.IO over
    # WebSocket only (no long-polling): its health says when it has ("brain": true), the one place that link shows
    while :; do
        curl -fsS --max-time 30 -o "$out/http/$name-messengers.json" "http://127.0.0.1:$messengers_port/health" ||
            fail "the messengers service does not answer at $messengers_port"
        probe json "$out/http/$name-messengers.json" app=OpenAmika brain=True && break
        tries=$((tries + 1))
        ((tries < 30)) || fail "the messengers service did not reach her brain over WebSocket in 60 s (logs/messengers.log)"
        sleep 2
    done
    if ((tries == 0)); then linked="at the first ask"; else linked="after $((tries * 2)) s of asking"; fi   # in the row
    curl -fsS --max-time 30 -o "$out/http/$name-embedder.json" "http://127.0.0.1:$embedder_port/health" ||
        fail "her memory's embedder does not answer at $embedder_port"
    probe json "$out/http/$name-embedder.json" ok=True device=cpu || fail "the embedder's health is not as expected"
    curl -fsS --max-time 30 -o "$out/http/$name-preflight.json" "http://127.0.0.1:$chat_port/api/preflight" ||
        fail "the gateway does not give the launcher's report"
    probe preflight "$out/http/$name-preflight.json" run "$voice" || fail "the launcher's own report says a part is not up"
    if [[ $voice == full ]]; then
        # her page answers before her voice is loaded (on the CPU it takes longer): the launcher says when it is up
        probe wait-up "$install/logs/launcher.log" "$launcher" tts 900 | tee "$out/$name-tts-up.txt" ||
            fail "her voice server did not come up (logs/tts.log, logs/launcher.log)"
        tts_up=" (up $(sed -n 's/^UP //p' "$out/$name-tts-up.txt") s after its start)"
    fi
    if curl -fsS --max-time 10 -o "$out/http/$name-tts-characters.json" "http://127.0.0.1:$tts_port/api/characters"; then
        body=$(head -c 300 "$out/http/$name-tts-characters.json")
        if [[ $voice == full ]]; then
            grep -q MekaHime_Amika "$out/http/$name-tts-characters.json" || fail "her voice server runs without her voice"
        fi
        tts_state="answers at $tts_port${tts_up:-}: $body"
    else
        [[ $voice == full ]] && fail "her voice server does not answer at $tts_port"
        tts_state="not running (see logs/tts.log): without her voice it does not start, as designed"
    fi
}

step "start: ./start_openamika.sh"
start_her start-1
first=$launcher
probe wait-log "$install/logs/launcher.log" "$first" 1800 || fail "her start did not finish (start-1.console.txt, logs/)"
row "start" "ok" "$(took) until her page answered; no display, so the launcher says where it is (logs/launcher.log)"
check_running first
row "instance.json and her processes" "ok" "launcher $first; each part a session of its own, its start time recorded, this boot"
row "health" "ok" "brain $brain_port, speech $chat_port (no CUDA), messengers $messengers_port (its brain link up over WebSocket $linked), embedder $embedder_port (CPU)"
# /api/preflight is the launcher's pre-flight report (logs/preflight.json), as her Setup page shows it: it holds a row
# for a part only when its start failed. That each part is up is what the health row above checked.
row "the launcher's own report" "ok" "/api/preflight (her Setup page's lights): her environments, files and clock OK, and no row of a core part whose start failed"
row "her voice server" "$([[ $voice == full ]] && echo ok || echo 'not tested')" "$tts_state"
end_step

step "Text her: the messengers service as the Setup page reads it, and a save from the page"
# A channel open to everyone needs a brain that keeps audiences apart: its health lists "origin" in its features,
# and the messengers service reads them once linked (public_ready.brain in its status), a moment after its health
# says the link is up.
probe has "$out/http/first-brain.json" features origin || fail "her brain's health does not list the feature \"origin\""
tries=0
while :; do
    curl -fsS --max-time 30 -o "$out/http/messengers-status.json" "http://127.0.0.1:$messengers_port/api/status" ||
        fail "the messengers service's status (/api/status) does not answer at $messengers_port"
    probe json "$out/http/messengers-status.json" live.discord.public_ready.brain=True >/dev/null && break
    tries=$((tries + 1))
    ((tries < 30)) || fail "the messengers service did not read her brain's features in 60 s (http/messengers-status.json)"
    sleep 2
done
probe json "$out/http/messengers-status.json" ok=True brain=True discord_library=True discord.enabled=False \
    discord.token_present=False live.discord.enabled=False live.discord.connected=False telegram.token_present=False ||
    fail "the messengers service's status is not as expected (http/messengers-status.json)"
row "the messengers service" "ok" "/api/status: its brain linked, with \"origin\" in the brain's features (public_ready.brain); discord.py importable (discord_library); Discord off and no token, nor one for Telegram"
# The Setup page's save of Text her, sent as the page sends it: through the gateway, with the page's Origin, the
# header X-Build-F-Action: messengers and a JSON body. No token: one setting, her sounds as emoji, which no bot uses
# here. config/messengers.json holds the bots' tokens and the never-say list: it is made readable by her user only.
[[ ! -e $install/config/messengers.json ]] || fail "config/messengers.json is there before the first save"
meta=$(curl -sS --max-time 60 -o "$out/http/messengers-save.json" -w '%{http_code}' \
    -H "Origin: http://127.0.0.1:$chat_port" -H 'Content-Type: application/json' -H 'X-Build-F-Action: messengers' \
    --data '{"sfx_emoji": true}' "http://127.0.0.1:$chat_port/api/build_f/messengers") ||
    fail "the gateway's /api/build_f/messengers did not answer"
[[ $meta == 200 ]] || fail "the Setup page's save of Text her answered $meta: $(head -c 300 "$out/http/messengers-save.json")"
probe json "$out/http/messengers-save.json" ok=True sfx_emoji=True discord.token_present=False saved.restarted=[] ||
    fail "the save's answer is not as expected (http/messengers-save.json)"
probe mode "$install/config/messengers.json" 600 ||
    fail "config/messengers.json, saved from the Setup page, can be read by others than her user"
row "Text her, saved from the Setup page" "ok" "POST /api/build_f/messengers through the gateway (Origin, X-Build-F-Action: messengers, JSON), no token: saved, no bot started, and config/messengers.json made with mode 600 (her user only)"
end_step

step "her pages and what they load"
code=$(curl -sS --max-time 30 -o /dev/null -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$chat_port/") ||
    fail "/ does not answer"
[[ $code == "307 "*"/use" ]] || fail "/ answers $code, not a redirect to /use"
for page in use setup tools about flow; do
    meta=$(curl -fsS --max-time 30 -o "$out/http/page-$page.html" -w '%{http_code} %{content_type}' \
        "http://127.0.0.1:$chat_port/$page") || fail "/$page does not answer"
    [[ $meta == "200 text/html"* ]] && grep -qi '<html' "$out/http/page-$page.html" || fail "/$page: $meta, not her page"
done
curl -fsS --max-time 30 -o /dev/null "http://localhost:$chat_port/use" || fail "http://localhost:$chat_port/use (the README's address) does not answer"
fetched=0
while IFS= read -r asset; do
    meta=$(curl -fsS --max-time 30 -o /dev/null -w '%{http_code} %{content_type}' "http://127.0.0.1:$chat_port$asset") ||
        fail "$asset does not answer"
    [[ $asset != *.woff2 || $meta == *font/woff2* ]] || fail "$asset goes out as $meta"
    printf '  %s  %s\n' "$asset" "$meta"
    fetched=$((fetched + 1))
done < <(probe assets "$out"/http/page-{use,setup,tools,about,flow}.html)    # each of their scripts and stylesheets
((fetched > 1)) || fail "found no files her pages load"
row "her pages" "ok" "/ → /use; /use, /setup, /tools, /about, /flow; $fetched files they load (every script and stylesheet, and a font as font/woff2); http://localhost:$chat_port/use"
if [[ $voice == full ]]; then
    # what the Use page's stage loads (/api/avatar/models, then each model's files): fetched, never kept
    probe stage "http://127.0.0.1:$chat_port" | tee "$out/stage-check.txt" ||
        fail "her stage does not find her Live2D model and the paper doll (stage-check.txt)"
    row "her stage" "ok" "/api/avatar/models, as the Use page asks: $(sed -n 's/^ROW //p' "$out/stage-check.txt") (fetched, not kept)"
fi
end_step

step "her ears and her memory on the CPU"
probe wav "$out/quiet.wav"
curl -fsS --max-time 120 -o "$out/http/asr.json" -F "files=@$out/quiet.wav;type=audio/wav" \
    "http://127.0.0.1:$chat_port/api/v1/asr" || fail "speech recognition (/api/v1/asr) failed on a second of quiet"
probe asr "$out/http/asr.json" quiet.wav 1.0 ||
    fail "speech recognition answered, but not with one decoded result for a second of quiet (http/asr.json)"
curl -fsS --max-time 120 -o "$out/http/embed.json" -H 'Content-Type: application/json' \
    --data '{"texts": ["Amika runs on Linux."], "task_type": "document"}' "http://127.0.0.1:$embedder_port/embed" ||
    fail "the embedder (/embed) failed"
probe embedding "$out/http/embed.json" 768 || fail "the embedder's answer is not one vector of 768 finite numbers"
row "speech recognition" "ok" "SenseVoiceSmall on the CPU decoded a second of quiet: one result for 1.0 s of audio (/api/v1/asr); its words are not checked (below)"
row "her memory's embedder" "ok" "bge-m3 on the CPU embedded a sentence: 768 dims (/embed)"
end_step

if [[ $voice == full ]]; then
    # The Setup page's "Hear her say it" (ui/setup.js): POST /api/tts_say from her own page, which the running gateway
    # has her voice server speak in one piece; then that audio to her ears (/api/v1/asr). Her voice stays in the work
    # folder, never in the output folder: only what it is and what was heard go into the logs.
    step "her voice and her ears: a line through the running stack"
    # One sentence, as her conversation hands her voice one sentence at a time. Her voice is sampled, so a take can
    # come out short: the first run of this step on Ubuntu 26.04 was given two sentences in one line and she stopped
    # 2.7 s in, before the second (3.6 s and 3.8 s on the other two systems, both heard whole). So up to three takes,
    # every one of them told in the row; one that her ears hear shows that her voice and her ears work here.
    line='Hello, it is very nice to meet you today.'
    said="$work/said"
    mkdir -p -- "$said"
    : >"$out/voice-said.txt"
    takes=0 first_ask='' heard_it=0 told=''
    while ((takes < 3 && ! heard_it)); do
        takes=$((takes + 1))
        asks=0
        while :; do
            asks=$((asks + 1))
            meta=$(curl -sS --max-time 120 -o "$said/answer.json" -w '%{http_code} %{time_total}' \
                -H "Origin: http://127.0.0.1:$chat_port" -H 'Content-Type: application/json' -H 'X-Build-F-Action: tts-say' \
                --data "{\"text\": \"$line\", \"emotion\": \"intimate_caring\", \"voice\": \"happy1\"}" \
                "http://127.0.0.1:$chat_port/api/tts_say") || fail "/api/tts_say did not answer"
            [[ $meta == "200 "* ]] && break
            refusal=$(head -c 300 "$said/answer.json")        # an error's body is the gateway's words, never audio
            # the gateway gives her voice server 25 s for a line: a first ask on the CPU may find it still warming up
            [[ $meta == "504 "* ]] && ((asks == 1 && takes == 1)) ||
                fail "/api/tts_say answered ${meta%% *} after ${meta#* } s: $refusal"
            first_ask="the first ask timed out after ${meta#* } s ($refusal); "
        done
        probe said "$said/answer.json" "$said/said.wav" >"$said/take.txt" || {
            cat "$said/take.txt" | tee -a "$out/voice-said.txt"
            fail "/api/tts_say did not give one WAV of her saying the line (voice-said.txt)"
        }
        curl -fsS --max-time 120 -o "$out/http/asr-said-$takes.json" -F "files=@$said/said.wav;type=audio/wav" \
            -F lang=en "http://127.0.0.1:$chat_port/api/v1/asr" || fail "her ears (/api/v1/asr) failed on the line she said"
        if probe heard "$out/http/asr-said-$takes.json" said.wav "$line" >>"$said/take.txt"; then
            heard_it=1
        fi
        { printf 'TAKE %s (answered in %s s)\n' "$takes" "${meta#* }"; cat "$said/take.txt"; } | tee -a "$out/voice-said.txt"
        told+="take $takes, in ${meta#* } s: $(sed -n 's/^AUDIO //p' "$said/take.txt"); /api/v1/asr (lang en) heard $(sed -n 's/^HEARD //p' "$said/take.txt"). "
    done
    ((heard_it)) || fail "her ears did not hear most of the words she said, in none of $takes takes: $told"
    row "her voice and her ears" "ok" "${first_ask}/api/tts_say (the Setup page's \"Hear her say it\") had her say \"$line\", one sentence as her conversation speaks them, and her ears heard it at take $takes of at most 3 (her voice is sampled: a take can come out short). ${told}(her audio stays on the runner)"
    end_step
fi

step "while she runs: --is-running, and an update is refused"
run is-running-1 in_dir "$work" "$install/stop_openamika.sh" --check
((rc == 1)) && grep -q "$first (launcher)" "$out/is-running-1.txt" || fail "./stop_openamika.sh --check gave $rc while she runs"
run is-running-2 in_dir "$work" "$py" "$install/launch.py" --is-running
((rc == 1)) || fail "launch.py --is-running gave $rc while she runs"
# an update waits upstream from now on (the update below pulls it), so that "nothing pulled" says something here
printf 'linux-check: an update\n' >"$upstream/linux-check-update.txt"
git -C "$upstream" add linux-check-update.txt
git -C "$upstream" -c user.name=linux-check -c user.email=linux-check@example.invalid commit -q -m "An update"
backups_before=$(backups)
head_before=$(git -C "$install" rev-parse HEAD)
fetched_before=$(git -C "$install" rev-parse origin/main)
run update-refused in_dir "$work" "$install/update_openamika.sh" </dev/null
((rc == 1)) && grep -q 'Stop OpenAmika first' "$out/update-refused.txt" || fail "an update while she runs was not refused (exit $rc)"
(($(backups) == backups_before)) || fail "the refused update made a backup"
[[ $(git -C "$install" rev-parse HEAD) == "$head_before" && $(git -C "$install" rev-parse origin/main) == "$fetched_before" ]] ||
    fail "the refused update fetched or pulled the update that waits upstream"
row "--is-running" "ok" "exit 1 while she runs (./stop_openamika.sh --check and launch.py --is-running), naming her launcher"
row "update while she runs" "ok" "refused with exit 1 while an update waited upstream: nothing backed up, fetched or pulled"
end_step

# ── a second start while she runs: the new launcher stops the old one first ─────────────────────
step "a second ./start_openamika.sh while she runs"
first_parts=$(probe pids "$install")
start_her start-2
second=$launcher
probe gone 120 "$first" || fail "the second start did not stop the first launcher"
ended "$first"
probe wait-log "$install/logs/launcher.log" "$second" 1800 || fail "the second start did not finish (start-2.console.txt)"
probe gone 30 $first_parts || fail "parts the first launcher started still run"
grep -q "\[$second\] grace: stopping previous launcher (pid $first)" "$install/logs/launcher.log" ||
    fail "the second launcher's log does not say it stopped the first"
check_running second
row "a second start" "ok" "$(took): the new launcher stopped the old one ($first, exit $launcher_rc) and its parts first, then came up"
end_step

step "stop: ./stop_openamika.sh"
second_parts=$(probe pids "$install")
run stop in_dir "$work" "$install/stop_openamika.sh"
((rc == 0)) && grep -q 'OpenAmika stopped (' "$out/stop.txt" || fail "./stop_openamika.sh ended with exit code $rc"
probe gone 30 "$second" $second_parts || fail "processes are left after ./stop_openamika.sh"
ended "$second"
[[ ! -e $install/logs/instance.json ]] || fail "logs/instance.json is left after the stop"
probe leftovers "$install" || fail "processes are left after ./stop_openamika.sh"
probe listening "$brain_port" "$chat_port" "$messengers_port" "$embedder_port" "$tts_port" || fail "her ports are still held"
run is-running-3 in_dir "$work" "$install/stop_openamika.sh" --check
((rc == 0)) || fail "./stop_openamika.sh --check gave $rc after the stop"
grep -q "\[$second\] SIGTERM: stopping everything started here" "$install/logs/launcher.log" ||
    fail "the launcher's log does not say SIGTERM stopped it"
row "stop" "ok" "$(took): the launcher (exit $launcher_rc) and every part gone, logs/instance.json removed, her ports free, --check exit 0"
end_step

# ── Ctrl+C in her terminal ───────────────────────────────────────────────────────────────────
step "Ctrl+C"
start_her start-3
third=$launcher
probe wait-log "$install/logs/launcher.log" "$third" 1800 || fail "the third start did not finish (start-3.console.txt)"
third_parts=$(probe pids "$install")
group=$(probe pgid "$third")
if [[ $group == "$third" ]]; then
    kill -INT -- "-$third"        # what a terminal does on Ctrl+C: SIGINT to its foreground process group
    how="SIGINT to her process group"
else
    kill -INT "$third"
    how="SIGINT to her launcher (its process group is $group)"
fi
probe gone 60 "$third" $third_parts || fail "Ctrl+C left processes running"
ended "$third"
grep -q "\[$third\] SIGINT: stopping everything started here" "$install/logs/launcher.log" ||
    fail "the launcher's log does not say Ctrl+C (SIGINT) stopped it"
[[ ! -e $install/logs/instance.json ]] || fail "logs/instance.json is left after Ctrl+C"
probe leftovers "$install" || fail "processes are left after Ctrl+C"
row "Ctrl+C" "ok" "$how: the launcher (exit $launcher_rc) stopped every part and removed logs/instance.json"
end_step

# ── in a terminal: her dashboard, and a terminal that closes ────────────────────────────────────
step "in a terminal: her dashboard, and the terminal closed"
rm -f -- "$out/terminal.pid"
(cd -- "$work" && exec "$py" -I "$probe" terminal "$out/start-4.console.txt" "$out/terminal.pid" \
    "$install/start_openamika.sh") &
term=$!
for _ in $(seq 100); do [[ -s $out/terminal.pid ]] && break; sleep 0.1; done
[[ -s $out/terminal.pid ]] || fail "could not open a terminal for her"
fourth=$(cat "$out/terminal.pid")
launchers+=("$fourth")
probe wait-log "$install/logs/launcher.log" "$fourth" 1800 || fail "her start in a terminal did not finish (start-4.console.txt)"
probe tty "$fourth" || fail "her launcher does not lead a session with the terminal as its own"
fourth_parts=$(probe pids "$install")
probe dashboard "$out/start-4.console.txt" 60 || fail "her dashboard did not draw in the terminal (start-4.console.txt)"
kill -KILL "$term"                # the terminal closes, as its window does: the kernel hangs up her session
wait "$term" 2>/dev/null || true
probe gone 90 "$fourth" $fourth_parts || fail "a terminal that closed left processes running"
grep -q "\[$fourth\] SIGHUP: stopping everything started here" "$install/logs/launcher.log" ||
    fail "the launcher's log does not say SIGHUP (its terminal closed) stopped it"
[[ ! -e $install/logs/instance.json ]] || fail "logs/instance.json is left after the terminal closed"
probe leftovers "$install" || fail "processes are left after the terminal closed"
probe listening "$brain_port" "$chat_port" "$messengers_port" "$embedder_port" "$tts_port" ||
    fail "her ports are still held after the terminal closed"
row "in a terminal" "ok" "$(took): her dashboard drew in a 120 x 60 terminal; closing it sent SIGHUP, and the launcher stopped every part, removed logs/instance.json and freed her ports"
end_step

# ── an update from the clone she came from ─────────────────────────────────────────────────────
step "update: ./update_openamika.sh"
probe set-json "$install/config/build_f.json" linux_check_marker true          # her own change to a tracked file
# traced like the start and stop checks above (its own Python made the backup); the scripts it runs are not traced
run update in_dir "$work" env BASH_XTRACEFD=9 bash -x "$install/update_openamika.sh" </dev/null 9>"$out/update.trace.txt"
[[ $(git -C "$install" rev-parse HEAD) == "$(git -C "$upstream" rev-parse HEAD)" ]] || fail "the update did not pull (exit $rc)"
grep -q linux_check_marker "$install/config/build_f.json" || fail "her own change to config/build_f.json was lost"
[[ -z $(git -C "$install" stash list) ]] || fail "the update left a stash although nothing conflicted"
backup=$(sed -n 's/^Backed up her memory and your settings: //p' "$out/update.txt")
[[ -f $backup ]] || fail "the update named no backup"
probe backup "$backup" "$install" | tee "$out/backup-check.txt" || fail "the backup is not what it must be (backup-check.txt)"
# "update-….zip: 27 files, 3 of her memory (3 in memory_f), mode 0o600 in a 0o700 folder"
memory=$(sed -n 's/.*, \([0-9]*\) of her memory (\([0-9]*\) in memory_f).*/\1 of the \2 files of memory_f/p' "$out/backup-check.txt")
kept="pulled, her change kept, a private backup (0600, in a 0700 folder) with ${memory:-her memory} and her settings"
if [[ $voice == full ]]; then
    ((rc == 0)) && grep -q 'Updated. Start her with ./start_openamika.sh' "$out/update.txt" ||
        fail "the update ended with exit code $rc"
    row "update" "ok" "$kept; exit 0"
else
    # without her voice, setup_tts.py --verify finds it missing, and the voice setup it then runs asks for her license,
    # which nobody here can accept: the update says that her setup needs attention, as for a person who said no
    ((rc == 1)) && grep -q 'Git updated, but setup needs attention' "$out/update.txt" &&
        grep -q 'her license was not accepted' "$out/update.txt" || fail "the update ended with exit code $rc"
    row "update" "ok" "$kept; exit 1: her voice is not installed and its license cannot be accepted here (as designed)"
fi
run after-update-check in_dir "$install" envs/brain/bin/python launch.py --check </dev/null
cp "$install/logs/preflight.json" "$out/preflight-after-update.json"
probe preflight "$out/preflight-after-update.json" check "$voice" || fail "launch.py --check after the update"
end_step

# ── the scripts' own Python ──────────────────────────────────────────────────────────────────────
# start, stop and update need only the standard library: they use the system's python3 (or python) when there is one,
# of whatever version, else her brain Python (scripts/setup_linux.sh, openamika_tool_python). On Ubuntu 26.04 that is
# a python3 newer than she supports, which nothing else here runs.
step "the scripts' own Python"
if [[ -n $system_python ]] && "$system_python" -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    tool_python=$system_python
    tool_why="the system's python3"
    [[ $system_python_version =~ ^3\.([0-9]+)\. ]] && ((BASH_REMATCH[1] > 12)) && tool_why+=", newer than she supports"
elif other=$(command -v python 2>/dev/null) && "$other" -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    tool_python=$other
    tool_why="the system's python"
else
    tool_python="$install/envs/brain/bin/python"
    tool_why="her brain Python, as there is no python3 command here"
fi
probe scripts-python "$install" "$tool_python" "$out/start-check.trace.txt" "$out/stop-check.trace.txt" \
    "$out/update.trace.txt" | tee "$out/scripts-python.txt" ||
    fail "the start, stop and update scripts did not run with $tool_python ($tool_why) for themselves (scripts-python.txt)"
row "the scripts' own Python" "ok" "./start_openamika.sh, ./stop_openamika.sh and ./update_openamika.sh ran with $(sed -n 's/^ROW //p' "$out/scripts-python.txt") for themselves ($tool_why): it read settings.json for the start and the stop and made the update's backup (bash -x traces); her parts ran on envs/brain/bin/python, Python ${want_python:-$("$py" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])')}"
end_step

step "nothing left"
probe leftovers "$install" || fail "processes are left at the end"
probe listening "$brain_port" "$chat_port" "$messengers_port" "$embedder_port" "$tts_port" || fail "her ports are still held at the end"
row "at the end" "ok" "nothing runs from her folder, her ports are free"
end_step
