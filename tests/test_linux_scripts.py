"""Linux entry points in temporary folders with stub scripts and processes."""
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ("scripts/setup_linux.sh", "start_openamika.sh", "start_openamika_pet.sh", "stop_openamika.sh",
           "update_openamika.sh")
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux shell and /proc")


def copy_scripts(root):
    for name in SCRIPTS:
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, dest)


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "OpenAmika with spaces"
    copy_scripts(root)
    (root / "launch.py").touch()
    return root


def run(root, script, *args, cwd=None, env=None):
    return subprocess.run([str(root / script), *args], cwd=cwd or root, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=30)


def write_executable(path, source):
    path.write_text("#!/bin/bash\n" + source, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def search_path(tmp_path):
    folder = tmp_path / "path"
    folder.mkdir()
    for name in ("bash", "dirname", "readlink", "git"):
        (folder / name).symlink_to(shutil.which(name))
    return folder


@pytest.fixture
def bare_env(search_path, tmp_path):
    """PATH holds only search_path, and HOME is an empty folder: the setup also looks for uv where its installer puts
    it (~/.local/bin, $XDG_BIN_HOME, ~/.cargo/bin), and a uv of this machine's own must not answer for the test."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "PATH": str(search_path), "HOME": str(home)}
    for name in ("XDG_BIN_HOME", "CARGO_HOME"):
        env.pop(name, None)
    return env


def fake_python(path, minor, has_venv=True):
    at_least_39 = tuple(int(part) for part in minor.split(".")) >= (3, 9)
    write_executable(path, f"""
if [[ $1 == -I && ( $2 == -c || $2 == -m ) ]]; then
    case "$3" in
        *"(3, 9)"*) exit {0 if at_least_39 else 1} ;;
        *sys.exit*) [[ ${{4:-}} == {minor} ]] ;;
        *print*) printf '%s\\n' {minor} ;;
        *) exit {0 if has_venv else 1} ;;
    esac
    exit $?
fi
OPENAMIKA_FAKE_PYTHON="$0" exec "{sys.executable}" "$@"
""")


@pytest.mark.parametrize("manager", ["uv", "pyenv", "mise"])
def test_setup_prefers_managed_python_311_and_forwards_options(checkout, search_path, bare_env, tmp_path, manager):
    prefix = tmp_path / "managed python"
    (prefix / "bin").mkdir(parents=True)
    python = prefix / "bin/python3.11"
    fake_python(python, "3.11")
    # If setup chooses 3.12 instead, its synthetic runner fails.
    write_executable(search_path / "python3.12",
                     'if [[ $1 == -I ]]; then [[ $4 == 3.12 ]]; else exit 42; fi\n')
    if manager == "uv":
        tool = f"""[[ "$*" == "python find --managed-python --no-python-downloads --no-project 3.11" ]] &&
printf '%s\\n' "{python}"
"""
    elif manager == "pyenv":
        tool = f"""case "$*" in
    "latest 3.11") printf '%s\\n' 3.11.9 ;;
    "prefix 3.11.9") printf '%s\\n' "{prefix}" ;;
    *) exit 1 ;;
esac
"""
    else:
        tool = f"""[[ "$*" == "where python@3.11" ]] && printf '%s\\n' "{prefix}"\n"""
    write_executable(search_path / manager, tool)
    (checkout / "scripts/setup_core.py").write_text(
        "import json, os, sys\n"
        "print(json.dumps([os.getcwd(), os.environ['OPENAMIKA_CALLER_DIR'], "
        "os.environ['OPENAMIKA_CALLER_SHELL'], sys.argv[1:]]))\n", encoding="utf-8")
    args = ("--check", "--vision", "off", "--python", "/another path/python", "--cpu")
    result = run(checkout, SCRIPTS[0], *args, cwd=tmp_path, env=bare_env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [str(checkout), str(tmp_path), "bash", list(args)]


def test_setup_reports_missing_venv_and_check_can_still_run(checkout, search_path, bare_env):
    fake_python(search_path / "python3.12", "3.12", has_venv=False)
    (checkout / "scripts/setup_core.py").write_text("print('checked')\n", encoding="utf-8")
    env = bare_env
    unavailable = run(checkout, SCRIPTS[0], env=env)
    assert unavailable.returncode == 1
    assert "python3.12-venv" in unavailable.stderr and "Arch" in unavailable.stderr
    checked = run(checkout, SCRIPTS[0], "--check", env=env)
    assert checked.returncode == 0 and checked.stdout.strip() == "checked"


def test_setup_reports_missing_python_and_git(checkout, search_path, bare_env):
    (checkout / "scripts/setup_core.py").touch()
    env = bare_env
    missing_python = run(checkout, SCRIPTS[0], env=env)
    assert missing_python.returncode == 1
    assert "Python 3.11 (preferred) or 3.12 was not found" in missing_python.stderr
    assert "apt install" in missing_python.stderr and "uv python install 3.11" in missing_python.stderr
    (search_path / "git").unlink()
    missing_git = run(checkout, SCRIPTS[0], env=env)
    assert missing_git.returncode == 1 and "Git is required" in missing_git.stderr


def test_setup_read_only_and_python_override_flags_work_without_ambient_311_or_312(checkout, search_path, bare_env):
    fake_python(search_path / "python3", "3.13", has_venv=False)
    (checkout / "scripts/setup_core.py").write_text(
        "import json, os, sys\nprint(json.dumps([os.environ['OPENAMIKA_FAKE_PYTHON'], sys.argv[1:]]))\n",
        encoding="utf-8")
    env = bare_env
    default_run = run(checkout, SCRIPTS[0], env=env)
    assert default_run.returncode == 1
    assert "Python 3.11 (preferred) or 3.12 was not found" in default_run.stderr

    for args in (("--help",), ("-h",), ("--check",), ("--python", "/custom/python3.11"), ("--python=/custom/python3.11",)):
        result = run(checkout, SCRIPTS[0], *args, env=env)
        assert result.returncode == 0, (args, result.stderr)
        assert json.loads(result.stdout) == [str(search_path / "python3"), list(args)]

    # Without any system python on PATH, read-only flags still fall back to envs/brain/bin/python.
    (search_path / "python3").unlink()
    brain_python = checkout / "envs/brain/bin/python"
    brain_python.parent.mkdir(parents=True)
    fake_python(brain_python, "3.11", has_venv=False)
    fallback = run(checkout, SCRIPTS[0], "--check", env=env)
    assert fallback.returncode == 0, fallback.stderr
    assert json.loads(fallback.stdout) == [str(brain_python), ["--check"]]


@pytest.mark.parametrize("fallback", ["python3.12", "uv"])
def test_setup_skips_venvless_python311_for_working_candidate(checkout, search_path, bare_env, tmp_path, fallback):
    fake_python(search_path / "python3.11", "3.11", has_venv=False)
    fake_python(search_path / "python3.12", "3.12", has_venv=True)
    expected = search_path / "python3.12"
    if fallback == "uv":
        managed = tmp_path / "uv python/bin/python3.11"
        managed.parent.mkdir(parents=True)
        fake_python(managed, "3.11", has_venv=True)
        write_executable(search_path / "uv", f"""
[[ "$*" == "python find --managed-python --no-python-downloads --no-project 3.11" ]] && printf '%s\\n' "{managed}"
""")
        expected = managed
    (checkout / "scripts/setup_core.py").write_text(
        "import os\nprint(os.environ['OPENAMIKA_FAKE_PYTHON'])\n", encoding="utf-8")
    result = run(checkout, SCRIPTS[0], env=bare_env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(expected)


@pytest.mark.parametrize("where", ["~/.local/bin", "~/.cargo/bin", "$XDG_BIN_HOME"])
def test_setup_finds_the_uv_its_installer_put_where_path_does_not_look_yet(checkout, search_path, bare_env, tmp_path,
                                                                           where):
    """Ubuntu 26.04: its python3 is newer than 3.12, so Python 3.11 comes from uv, which its installer puts in
    ~/.local/bin (or $XDG_BIN_HOME; ~/.cargo/bin before uv 0.5) and adds to the shell's profile. In the terminal that
    ran the installer uv is not on PATH yet: the setup finds it there and its 3.11 rather than saying that no Python
    was found, and with uv but no 3.11 yet it names that uv in the command to type. The scripts' own Python is still
    the system's python3, newer as it is (the start, stop and update need only its standard library)."""
    env = dict(bare_env)
    if where == "$XDG_BIN_HOME":
        env["XDG_BIN_HOME"] = str(tmp_path / "xdg bin")
        uv = tmp_path / "xdg bin/uv"
    else:
        uv = Path(env["HOME"]) / where[2:] / "uv"
    uv.parent.mkdir(parents=True)
    fake_python(search_path / "python3", "3.14")                     # the system's own, newer than she supports
    managed = tmp_path / "uv python/bin/python3.11"
    managed.parent.mkdir(parents=True)
    fake_python(managed, "3.11")
    write_executable(uv, f"""
[[ "$*" == "python find --managed-python --no-python-downloads --no-project 3.11" ]] && printf '%s\\n' "{managed}"
""")
    (checkout / "scripts/setup_core.py").write_text(
        "import json, os, sys\nprint(json.dumps([os.environ['OPENAMIKA_FAKE_PYTHON'], sys.argv[1:]]))\n",
        encoding="utf-8")
    for args in (("--cpu",), ("--check",)):
        result = run(checkout, SCRIPTS[0], *args, env=env)
        assert result.returncode == 0, (args, result.stderr)
        assert json.loads(result.stdout) == [str(managed), list(args)]
        assert "was not found" not in result.stderr

    tool = subprocess.run(["bash", "-c", 'source "$1"; openamika_tool_python', "tool", str(ROOT / SCRIPTS[0])],
                          env=env, capture_output=True, text=True, timeout=30)
    assert tool.returncode == 0 and tool.stdout.strip() == str(search_path / "python3"), tool.stderr

    write_executable(uv, "exit 2\n")                                  # uv is there, its Python 3.11 not yet
    missing = run(checkout, SCRIPTS[0], "--cpu", env=env)
    assert missing.returncode == 1
    assert "Python 3.11 (preferred) or 3.12 was not found" in missing.stderr
    assert f"uv is installed here ({uv}): {uv} python install 3.11" in missing.stderr


@pytest.mark.parametrize("setting", [None, "relative", "absolute"])
def test_start_runs_the_brain_interpreter_in_this_folder(checkout, tmp_path, setting):
    (checkout / "launch.py").write_text(
        "import json, os, sys\n"
        "print(json.dumps([sys.executable, os.getcwd(), os.environ['OPENAMIKA_PAUSE_ON_ERROR'], sys.argv[1:]]))\n",
        encoding="utf-8")
    default = checkout / "envs/brain/bin/python"
    custom = checkout / "custom interpreter/bin/python"
    for path in (default, custom):
        path.parent.mkdir(parents=True)
        path.symlink_to(sys.executable)
    configured = {"relative": str(custom.relative_to(checkout)), "absolute": str(custom)}
    settings = {} if setting is None else {"brain_python": configured[setting]}
    (checkout / "settings.json").write_text(json.dumps(settings), encoding="utf-8-sig")
    result = run(checkout, "start_openamika.sh", "--no-browser", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [str(default if setting is None else custom), str(checkout), "0", ["--no-browser"]]


def test_stop_and_its_check_run_with_the_brain_python_settings_json_names(checkout, search_path, bare_env, tmp_path):
    """Arch with no system python: her brain python is where settings.json says (not envs/brain), and the Python that
    reads settings.json is uv's 3.11. ./stop_openamika.sh and its --check used to give up with exit 2 there (they
    tried envs/brain/bin/python, then python3), and the update stopped with them."""
    (checkout / "launch.py").write_text(
        "import json, sys\nprint(json.dumps([sys.executable, sys.argv[1:]]))\n", encoding="utf-8")
    custom = checkout / "custom interpreter/bin/python"
    custom.parent.mkdir(parents=True)
    custom.symlink_to(sys.executable)
    (checkout / "settings.json").write_text(json.dumps({"brain_python": "custom interpreter/bin/python"}),
                                            encoding="utf-8")
    managed = tmp_path / "uv python/bin/python3.11"
    managed.parent.mkdir(parents=True)
    fake_python(managed, "3.11")
    write_executable(search_path / "uv", f"printf '%s\\n' '{managed}'\n")
    env = bare_env
    for args, flag in (((), "--stop"), (("--check",), "--is-running")):
        result = run(checkout, "stop_openamika.sh", *args, env=env)
        assert result.returncode == 0, result.stdout + result.stderr
        assert json.loads(result.stdout) == [str(custom), [flag]]
    (checkout / "settings.json").write_text("{not valid json", encoding="utf-8")      # unreadable: stopping still works
    result = run(checkout, "stop_openamika.sh", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)[1] == ["--stop"] and "settings.json" not in result.stderr


def test_the_scripts_find_her_folder_through_a_link_to_them(checkout, tmp_path):
    """~/bin/start_openamika.sh as a link to the script in her folder: each script finds her folder through the link
    (it used to look for scripts/setup_linux.sh next to the link)."""
    (checkout / "launch.py").write_text(
        "import json, sys\nprint(json.dumps([sys.argv[0], sys.argv[1:]]))\n", encoding="utf-8")
    (checkout / "scripts/setup_core.py").write_text("print('checked')\n", encoding="utf-8")
    brain = checkout / "envs/brain/bin/python"
    brain.parent.mkdir(parents=True)
    brain.symlink_to(sys.executable)
    (checkout / "settings.json").write_text("{}", encoding="utf-8")
    links = tmp_path / "bin"
    links.mkdir()
    for script in SCRIPTS:
        (links / Path(script).name).symlink_to(checkout / script)

    def through_link(name, *args):
        done = subprocess.run([str(links / name), *args], cwd=tmp_path, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)
        assert done.returncode == 0, (name, done.stdout, done.stderr)
        return done.stdout

    assert json.loads(through_link("start_openamika.sh", "--no-browser")) == [str(checkout / "launch.py"),
                                                                               ["--no-browser"]]
    assert json.loads(through_link("start_openamika_pet.sh", "--no-browser")) == [str(checkout / "launch.py"),
                                                                                   ["--pet", "--no-browser"]]
    assert json.loads(through_link("stop_openamika.sh", "--check")) == [str(checkout / "launch.py"), ["--is-running"]]
    assert through_link("setup_linux.sh", "--check").strip() == "checked"


def test_start_pet_script_is_executable_lf_and_valid_bash():
    script = ROOT / "start_openamika_pet.sh"
    raw = script.read_bytes()
    assert b"\r" not in raw, "start_openamika_pet.sh must use LF line endings"
    assert os.access(script, os.X_OK), "start_openamika_pet.sh must be executable"
    syntax = subprocess.run(["bash", "-n", str(script)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=15)
    assert syntax.returncode == 0, syntax.stderr


@pytest.mark.parametrize("extra_args", [(), ("--check",), ("--no-browser", "--extra", "arg with spaces")])
def test_start_pet_forwards_pet_flag_and_extra_args(checkout, tmp_path, extra_args):
    (checkout / "launch.py").write_text(
        "import json, os, sys\nprint(json.dumps([os.getcwd(), sys.argv[1:]]))\n", encoding="utf-8")
    (checkout / "settings.json").write_text("{}", encoding="utf-8")
    default = checkout / "envs/brain/bin/python"
    default.parent.mkdir(parents=True)
    default.symlink_to(sys.executable)
    result = run(checkout, "start_openamika_pet.sh", *extra_args, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [str(checkout), ["--pet", *extra_args]]


SLEEPER = """import signal, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN if sys.argv[-1] == "stubborn" else lambda *_: sys.exit(0))
Path(sys.argv[-2] if sys.argv[-1] == "stubborn" else sys.argv[-1]).touch()
while True:
    time.sleep(0.1)
"""


@pytest.fixture
def process(tmp_path):
    children = []

    def start(args, cwd, stubborn=False):
        ready = tmp_path / f"ready-{len(children)}"
        argv = [sys.executable, *args, str(ready), *(["stubborn"] if stubborn else [])]
        child = subprocess.Popen(argv, cwd=cwd)
        children.append(child)
        until = time.monotonic() + 5
        while not ready.exists() and child.poll() is None and time.monotonic() < until:
            time.sleep(0.01)
        assert ready.exists(), argv
        return child, argv

    yield start
    for child in children:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


def proc_start(pid):
    _, _, fields = Path(f"/proc/{pid}/stat").read_bytes().rpartition(b") ")
    return int(fields.split()[19])


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()


def write_instance(root, entries, current_boot=None):
    record = root / "logs/instance.json"
    record.parent.mkdir(exist_ok=True)
    payload = {
        "app": "OpenAmika",
        "boot_id": boot_id() if current_boot is None else current_boot,
        "processes": entries,
    }
    record.write_text(json.dumps(payload), encoding="utf-8")
    return record


def test_stop_selects_only_own_scripts_and_verified_service_records(checkout, process, tmp_path):
    shutil.copyfile(ROOT / "launch.py", checkout / "launch.py")
    (checkout / "brain").mkdir()
    (checkout / "brain/webui.py").write_text(SLEEPER, encoding="utf-8")
    other = tmp_path / "other checkout"
    (other / "brain").mkdir(parents=True)
    (other / "brain/webui.py").write_text(SLEEPER, encoding="utf-8")
    helper = tmp_path / "helper.py"
    helper.write_text(SLEEPER, encoding="utf-8")
    own, _ = process(["-X", "utf8", "brain/webui.py"], checkout)
    foreign, _ = process(["brain/webui.py"], other)
    unrelated, _ = process(["-c", SLEEPER, str(checkout / "brain/webui.py")], other)
    service, _ = process([str(helper)], other, stubborn=True)
    write_instance(checkout, [
        {"name": "tts", "pid": service.pid, "start": proc_start(service.pid)},
        {"name": "stale", "pid": unrelated.pid, "start": proc_start(unrelated.pid) - 1},
    ])
    checked = run(checkout, "stop_openamika.sh", "--check")
    assert checked.returncode == 1
    assert str(own.pid) in checked.stdout and str(service.pid) in checked.stdout
    assert str(foreign.pid) not in checked.stdout and str(unrelated.pid) not in checked.stdout
    assert own.poll() is None and service.poll() is None
    stopped = run(checkout, "stop_openamika.sh")
    assert stopped.returncode == 0, stopped.stderr
    assert own.wait(timeout=5) == 0
    assert service.wait(timeout=5) == -signal.SIGKILL
    assert foreign.poll() is None and unrelated.poll() is None
    assert not (checkout / "logs/instance.json").exists()
    assert run(checkout, "stop_openamika.sh", "--check").returncode == 0


def test_stop_ignores_a_stale_record_even_if_the_command_matches(checkout, process, tmp_path):
    shutil.copyfile(ROOT / "launch.py", checkout / "launch.py")
    helper = tmp_path / "generic-helper.py"
    helper.write_text(SLEEPER, encoding="utf-8")
    foreign, _ = process([str(helper)], tmp_path)
    write_instance(checkout, [{"name": "tts", "pid": foreign.pid, "start": proc_start(foreign.pid)}],
                   current_boot="00000000-0000-0000-0000-000000000000")
    stopped_boot = run(checkout, "stop_openamika.sh")
    assert stopped_boot.returncode == 0, stopped_boot.stderr
    assert "OpenAmika is not running." in stopped_boot.stdout
    assert foreign.poll() is None

    write_instance(checkout, [{"name": "tts", "pid": foreign.pid, "start": proc_start(foreign.pid) - 1}])
    stopped_start = run(checkout, "stop_openamika.sh")
    assert stopped_start.returncode == 0, stopped_start.stderr
    assert "OpenAmika is not running." in stopped_start.stdout
    assert not (checkout / "logs/instance.json").exists()
    assert foreign.poll() is None


def test_update_refuses_before_backing_up_or_running_git(checkout, process):
    shutil.copyfile(ROOT / "launch.py", checkout / "launch.py")
    (checkout / "brain").mkdir()
    (checkout / "brain/webui.py").write_text(SLEEPER, encoding="utf-8")
    child, _ = process(["brain/webui.py"], checkout)
    result = run(checkout, "update_openamika.sh")
    assert result.returncode == 1
    assert "Stop OpenAmika first" in result.stderr
    assert not (checkout / "backups").exists()
    assert child.poll() is None


def _git(cwd, *args):
    proc = subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                          cwd=cwd, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def _make_git_clone(tmp_path):
    origin, her = tmp_path / "origin", tmp_path / "her checkout"
    copy_scripts(origin)
    shutil.copyfile(ROOT / "launch.py", origin / "launch.py")
    (origin / "brain").mkdir()
    (origin / "brain/requirements.txt").write_text("first\n", encoding="utf-8")
    (origin / "scripts/MekaHime_Amika.manifest.json").write_text("{}\n", encoding="utf-8")
    (origin / "scripts/setup_core.py").write_text("print('core checked')\n", encoding="utf-8")
    (origin / "scripts/setup_tts.py").write_text("print('voice checked')\n", encoding="utf-8")
    (origin / ".gitignore").write_text("memory_f/\nsettings.json\nbackups/\n", encoding="utf-8")
    (origin / "tracked.txt").write_text("v1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q", "-b", "main", "origin")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "initial")
    _git(tmp_path, "clone", "-q", "origin", her.name)
    (origin / "upstream.txt").write_text("new\n", encoding="utf-8")
    _git(origin, "add", "upstream.txt")
    _git(origin, "commit", "-q", "-m", "upstream change")
    (her / "memory_f").mkdir()
    (her / "memory_f/ledger.json").write_text('{"turns": 1}', encoding="utf-8")
    return origin, her


def test_update_reports_backup_when_settings_json_is_malformed(tmp_path):
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text("{not valid json", encoding="utf-8")
    result = run(her, "update_openamika.sh")
    assert result.returncode == 1, result.stdout + result.stderr
    backup, = (her / "backups").glob("update-*.zip")
    assert f"Backed up her memory and your settings: {backup}" in result.stdout
    assert "Could not read settings.json" in result.stderr
    assert f"Git updated, but setup needs attention. Her memory backup: {backup}" in result.stderr
    assert _git(her, "rev-parse", "HEAD") == _git(origin, "rev-parse", "HEAD")


@pytest.mark.parametrize("has_previous_stash", [False, True])
def test_update_stops_before_pulling_when_git_stash_saves_nothing(tmp_path, has_previous_stash):
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text(json.dumps({"brain_python": sys.executable}), encoding="utf-8")
    existing_stash = ""
    if has_previous_stash:
        (her / "tracked.txt").write_text("prior stash\n", encoding="utf-8")
        _git(her, "stash", "push", "-m", "existing user stash")
        existing_stash = _git(her, "rev-parse", "refs/stash").strip()
    (her / "tracked.txt").write_text("local edit\n", encoding="utf-8")
    before = _git(her, "rev-parse", "HEAD")

    shim_dir = tmp_path / "git-shim"
    shim_dir.mkdir()
    real_git = shutil.which("git")
    write_executable(shim_dir / "git", f"""
if [[ ${{1:-}} == stash && ${{2:-}} == push ]]; then
    printf '%s\\n' 'No local changes to save'
    exit 0
fi
exec "{real_git}" "$@"
""")
    env = {**os.environ, "PATH": f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = run(her, "update_openamika.sh", env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Git did not save a new stash. The update stopped before pulling." in result.stderr
    assert _git(her, "rev-parse", "HEAD") == before
    assert len(list((her / "backups").glob("update-*.zip"))) == 1
    if has_previous_stash:
        assert _git(her, "rev-parse", "refs/stash").strip() == existing_stash
    else:
        assert _git(her, "stash", "list") == ""


def test_update_stopped_between_the_stash_and_its_return_says_how_to_put_the_changes_back(tmp_path):
    """Ctrl+C while the update is pulled: the person's changes are in the stash, the script ends there, and nothing but
    its last lines says so."""
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        pytest.skip("SIGINT is ignored here, and a script inherits that")
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text(json.dumps({"brain_python": sys.executable}), encoding="utf-8")
    (her / "tracked.txt").write_text("local edit\n", encoding="utf-8")
    before = _git(her, "rev-parse", "HEAD")
    shim_dir = tmp_path / "git-shim"
    shim_dir.mkdir()
    real_git = shutil.which("git")
    # Ctrl+C reaches the script and the git it is waiting for: both get SIGINT
    write_executable(shim_dir / "git", f"""
if [[ ${{1:-}} == pull ]]; then
    kill -INT "$PPID"
    kill -INT "$$"
    sleep 5
fi
exec "{real_git}" "$@"
""")
    env = {**os.environ, "PATH": f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = run(her, "update_openamika.sh", env=env)
    assert result.returncode in (-signal.SIGINT, 128 + signal.SIGINT), result.stdout + result.stderr
    stash = _git(her, "rev-parse", "refs/stash").strip()
    assert f"They are safe in git stash {stash}" in result.stderr and 'run "git stash pop"' in result.stderr
    assert _git(her, "rev-parse", "HEAD") == before                      # nothing was pulled
    assert (her / "tracked.txt").read_text(encoding="utf-8") == "v1\n"   # her edit waits in the stash
    _git(her, "stash", "pop")                                            # what the last lines say to do
    assert (her / "tracked.txt").read_text(encoding="utf-8") == "local edit\n"
    assert _git(her, "stash", "list") == ""


def test_update_that_puts_the_changes_back_ends_without_that_reminder(tmp_path):
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text(json.dumps({"brain_python": sys.executable}), encoding="utf-8")
    (her / "tracked.txt").write_text("local edit\n", encoding="utf-8")
    result = run(her, "update_openamika.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "git stash pop" not in result.stdout + result.stderr
    assert (her / "tracked.txt").read_text(encoding="utf-8") == "local edit\n"
    assert _git(her, "stash", "list") == "" and _git(her, "rev-parse", "HEAD") == _git(origin, "rev-parse", "HEAD")


SETUP_LOGGER = """import json, os, sys
with open(os.environ["OPENAMIKA_TEST_SETUP_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
sys.exit(1 if "--check" in sys.argv and os.environ.get("OPENAMIKA_TEST_CHECK_FAILS") else 0)
"""


@pytest.mark.parametrize("pulled", ["nothing new", "a package that does not import", "a changed requirements file"])
def test_update_runs_the_core_setup_when_the_pull_needs_a_package(tmp_path, pulled):
    """Update_OpenAmika.bat runs the core setup for real when its --check fails, which it does for a package that does
    not import (discord.py, since the speech environment's import check names it) and for a requirements file that
    changed since it was installed; the setup then installs the file (setup_core.ensure_env). update_openamika.sh does
    the same, and runs the setup also when the pull changed a requirements file: the update that brings discord.py
    into speech/requirements.txt installs it on Linux too."""
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text(json.dumps({"brain_python": sys.executable}), encoding="utf-8")
    (origin / "scripts/setup_core.py").write_text(SETUP_LOGGER, encoding="utf-8")
    if pulled == "a changed requirements file":
        (origin / "speech").mkdir()
        (origin / "speech/requirements.txt").write_text("aiohttp>=3.9\ndiscord.py>=2.3,<3\n", encoding="utf-8")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "an update")
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    fake_python(fakes / "python3.11", "3.11")          # the setup's own Python, with venv and ensurepip
    log = tmp_path / "setup-runs.jsonl"
    env = {**os.environ, "PATH": f"{fakes}{os.pathsep}{os.environ.get('PATH', '')}",
           "OPENAMIKA_TEST_SETUP_LOG": str(log)}
    env.pop("OPENAMIKA_TEST_CHECK_FAILS", None)
    if pulled == "a package that does not import":
        env["OPENAMIKA_TEST_CHECK_FAILS"] = "1"
    result = run(her, "update_openamika.sh", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Updated. Start her with ./start_openamika.sh." in result.stdout
    runs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert runs == ([["--check"]] if pulled == "nothing new" else [["--check"], ["--no-token-prompt"]])


def test_update_names_gits_own_reason_when_git_refuses_the_folder(checkout):
    """Not a clone (the ZIP): the README's ZIP steps. A clone git will not read (one that belongs to another user, a
    damaged one): git's own words, which name the fix, instead of "not a git clone"."""
    plain = run(checkout, "update_openamika.sh")
    assert plain.returncode == 2 and "not a git clone" in plain.stderr and '"Updating her" in README.md' in plain.stderr
    (checkout / ".git").write_text("this is not what git keeps here\n", encoding="utf-8")
    damaged = run(checkout, "update_openamika.sh")
    assert damaged.returncode == 2, damaged.stdout + damaged.stderr
    assert "Git cannot update this folder: " in damaged.stderr and "not a git clone" not in damaged.stderr
    assert len(list((checkout / "backups").glob("update-*.zip"))) == 2   # her memory is saved first, both times


def test_a_warning_from_git_does_not_stop_the_update(tmp_path):
    """git can warn on stderr and still answer (a config file of its own it cannot read, say): the folder it names is
    its answer alone, and the update goes on."""
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text(json.dumps({"brain_python": sys.executable}), encoding="utf-8")
    shim_dir = tmp_path / "git-shim"
    shim_dir.mkdir()
    real_git = shutil.which("git")
    write_executable(shim_dir / "git", f"""
if [[ ${{1:-}} == rev-parse && ${{2:-}} == --show-toplevel ]]; then
    printf '%s\\n' "warning: unable to access '/nowhere/.config/git/attributes': Permission denied" >&2
fi
exec "{real_git}" "$@"
""")
    env = {**os.environ, "PATH": f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = run(her, "update_openamika.sh", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Git cannot update this folder" not in result.stderr
    assert _git(her, "rev-parse", "HEAD") == _git(origin, "rev-parse", "HEAD")


def test_the_backup_is_made_where_hard_links_are_refused(tmp_path):
    """Some FUSE and CIFS mounts have no hard links, and every update stopped at "Could not back up". The backup takes
    its name first (empty, 0600), and the finished zip replaces it: still private, still never over another update's
    backup from the same minute, and nothing half-made left behind. Here os.link is refused in the Python that
    makes the backup."""
    origin, her = _make_git_clone(tmp_path)
    (her / "settings.json").write_text(json.dumps({"brain_python": sys.executable}), encoding="utf-8")
    shim_dir = tmp_path / "python-shim"
    shim_dir.mkdir()
    refuse = tmp_path / "no_hard_links.py"
    refuse.write_text("import errno, os, sys\n"
                      "def refused(*args, **kwargs):\n"
                      "    raise PermissionError(errno.EPERM, 'Operation not permitted')\n"
                      "os.link = refused\n"
                      "exec(compile(sys.stdin.read(), '<stdin>', 'exec'), {'__name__': '__main__'})\n",
                      encoding="utf-8")
    write_executable(shim_dir / "python3", f"""
if [[ ${{1:-}} == -I && ${{2:-}} == - ]]; then
    shift 2
    exec "{sys.executable}" -I "{refuse}" "$@"
fi
exec "{sys.executable}" "$@"
""")
    backups = her / "backups"
    backups.mkdir(mode=0o700)
    now = time.time()
    taken = {time.strftime("%Y%m%d-%H%M", time.localtime(now + delta)) for delta in (0, 60)}   # the update's minute
    for stamp in taken:
        (backups / f"update-{stamp}.zip").write_bytes(b"an earlier update's backup")
    env = {**os.environ, "PATH": f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = run(her, "update_openamika.sh", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    made = sorted(path.name for path in backups.iterdir())
    new = [name for name in made if name.endswith("-2.zip")]
    assert len(new) == 1 and len(made) == len(taken) + 1, made              # no .tmp and no empty name left
    backup = backups / new[0]
    assert f"Backed up her memory and your settings: {backup}" in result.stdout
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    with zipfile.ZipFile(backup) as archive:
        assert archive.read("memory_f/ledger.json") == b'{"turns": 1}' and "settings.json" in archive.namelist()
    for stamp in taken:
        assert (backups / f"update-{stamp}.zip").read_bytes() == b"an earlier update's backup"


@pytest.mark.parametrize("script, args, code, said", [
    ("scripts/setup_linux.sh", ("--check",), 0, "checked"),
    ("start_openamika.sh", (), 1, "settings.json is missing"),
    ("start_openamika_pet.sh", (), 1, "settings.json is missing"),
    ("stop_openamika.sh", ("--neither",), 2, "Usage: ./stop_openamika.sh [--check]"),
    ("update_openamika.sh", (), 2, "not a git clone"),
])
def test_a_script_started_with_sh_hands_over_to_bash(checkout, script, args, code, said):
    """`sh ./scripts/setup_linux.sh` is a habit, and sh is dash on Ubuntu: it stopped at "Bad substitution" (the setup)
    or "Illegal option -o pipefail" (the others). Each script now runs itself with bash."""
    (checkout / "scripts/setup_core.py").write_text("print('checked')\n", encoding="utf-8")
    result = subprocess.run(["sh", str(checkout / script), *args], cwd=checkout, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == code, result.stdout + result.stderr
    assert said in result.stdout + result.stderr
    assert "Bad substitution" not in result.stderr and "Illegal option" not in result.stderr


@pytest.mark.parametrize("how", ["bash --posix", "POSIXLY_CORRECT=1"])
@pytest.mark.parametrize("script, args, code, said", [
    ("scripts/setup_linux.sh", ("--check",), 0, "checked, POSIXLY_CORRECT unset"),
    ("start_openamika.sh", (), 1, "settings.json is missing"),
    ("start_openamika_pet.sh", (), 1, "settings.json is missing"),
    ("stop_openamika.sh", ("--neither",), 2, "Usage: ./stop_openamika.sh [--check]"),
    ("update_openamika.sh", (), 2, "not a git clone"),
])
def test_a_script_in_bashs_posix_mode_hands_over_to_bash_too(checkout, how, script, args, code, said):
    """On Arch sh is bash, and `sh ./x.sh` runs bash in its POSIX mode (BASH_VERSION is set there), as does a terminal
    that exports POSIXLY_CORRECT. Each script runs itself with plain bash then, once: POSIXLY_CORRECT is dropped, or
    every bash it starts would be in POSIX mode again and hand over for ever."""
    (checkout / "scripts/setup_core.py").write_text(
        "import os\nprint('checked, POSIXLY_CORRECT', os.environ.get('POSIXLY_CORRECT', 'unset'))\n", encoding="utf-8")
    argv, env = ["bash", str(checkout / script), *args], dict(os.environ)
    if how == "bash --posix":
        argv.insert(1, "--posix")
    else:
        env["POSIXLY_CORRECT"] = "1"
    result = subprocess.run(argv, cwd=checkout, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=60)
    assert result.returncode == code, result.stdout + result.stderr
    assert said in result.stdout + result.stderr


def refuses_root(folder, uid, **env):
    """Does the scripts' shared check refuse this folder to that user id? (returncode, what it said)"""
    done = subprocess.run(["bash", "-c", 'source "$1"; openamika_refuse_foreign_root "$2" "$3"', "check",
                           str(ROOT / "scripts/setup_linux.sh"), str(folder), str(uid)],
                          env={**os.environ, **env}, capture_output=True, text=True, timeout=30)
    return done.returncode, done.stderr


def test_root_is_refused_only_in_a_folder_that_belongs_to_someone_else(checkout):
    """sudo out of habit: the setup would leave envs/ and settings.json to root in the person's own folder."""
    assert refuses_root(checkout, os.geteuid()) == (0, "")                # the person, in their folder
    assert refuses_root(checkout, 0) == (0, "")                           # root in root's own folder (a container)
    elsewhere = Path("/")
    if os.geteuid() == 0 or elsewhere.stat().st_uid == os.geteuid():
        pytest.skip("this user owns /: no folder here belongs to someone else")
    code, said = refuses_root(elsewhere, 0)
    assert code == 1 and "runs as root (sudo?)" in said and "Run it again without sudo" in said
    assert "belongs to root" in said                                      # the owner of /, by name
    assert refuses_root(elsewhere, 0, OPENAMIKA_ALLOW_ROOT="1") == (0, "")
    assert refuses_root(elsewhere, os.geteuid()) == (0, "")               # not root: nothing to refuse


def test_sudo_in_the_persons_folder_is_refused_before_anything_is_made_and_stop_still_works(checkout):
    """The same with a real sudo, where it asks no password (the CI runner): the setup, a start and an update refuse
    and make nothing; stopping her stays possible, since a stack started as root can only be stopped as root."""
    if os.geteuid() == 0 or not shutil.which("sudo") or subprocess.run(
            ["sudo", "-n", "true"], capture_output=True, timeout=30).returncode != 0:
        pytest.skip("needs a sudo that asks no password, and not to be root already")
    (checkout / "scripts/setup_core.py").write_text("print('checked')\n", encoding="utf-8")
    before = sorted(p.relative_to(checkout).as_posix() for p in checkout.rglob("*"))
    for script in ("scripts/setup_linux.sh", "start_openamika.sh", "update_openamika.sh"):
        result = subprocess.run(["sudo", "-n", str(checkout / script)], cwd=checkout, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 1, (script, result.stdout, result.stderr)
        assert "runs as root (sudo?)" in result.stderr and "checked" not in result.stdout, (script, result.stderr)
    assert sorted(p.relative_to(checkout).as_posix() for p in checkout.rglob("*")) == before   # nothing made, no backup
    allowed = subprocess.run(["sudo", "-n", "env", "OPENAMIKA_ALLOW_ROOT=1", str(checkout / "scripts/setup_linux.sh"),
                              "--check"], cwd=checkout, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             timeout=60)
    assert allowed.returncode == 0 and allowed.stdout.strip() == "checked", allowed.stdout + allowed.stderr
    stop = subprocess.run(["sudo", "-n", str(checkout / "stop_openamika.sh"), "--check"], cwd=checkout,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert stop.returncode == 0 and "runs as root" not in stop.stderr, stop.stdout + stop.stderr
