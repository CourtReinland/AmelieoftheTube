"""scripts/setup_core.py: the decisions it makes and the files it writes, without installing anything. Offline."""
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import types
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
_spec = importlib.util.spec_from_file_location("setup_core", ROOT / "scripts" / "setup_core.py")
core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(core)


@pytest.fixture()
def checkout(tmp_path, monkeypatch):
    """setup_core.py looking at an empty checkout (the shipped templates only)."""
    for rel in ("settings.example.json", ".env.example"):
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    (tmp_path / "brain").mkdir()
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "ENVS", tmp_path / "envs")
    core.ROWS.clear()
    return tmp_path


def rows():
    return {name: (mark.strip(), detail) for mark, name, detail in core.ROWS}


def test_gpu_line_parsing():
    assert core.parse_gpu("NVIDIA GeForce RTX 5080, 16303\n") == ("NVIDIA GeForce RTX 5080", 16303)
    assert core.parse_gpu("NVIDIA GeForce RTX 3060, 12288\nNVIDIA GeForce GT 710, 2048\n") == ("NVIDIA GeForce RTX 3060", 12288)
    assert core.parse_gpu("") is None and core.parse_gpu("No devices were found") is None


def test_a_gpu_that_shares_the_system_memory_is_a_gpu(tmp_path, monkeypatch):
    """A DGX Spark's GB10 has no memory of its own to report: nvidia-smi answers [N/A]. It used to be read as "no
    NVIDIA GPU", and setup installed the CPU builds. Its size is the machine's RAM."""
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       127540704 kB\nMemFree:        20512340 kB\n", encoding="ascii")
    assert core.system_ram_mib(meminfo) == 124551
    assert core.system_ram_mib(tmp_path / "absent") == 0
    monkeypatch.setattr(core, "system_ram_mib", lambda: 124551)
    gpu = core.parse_gpu("NVIDIA GB10, [N/A]\n")
    assert gpu == ("NVIDIA GB10", 124551)
    assert core.vision_wanted("auto", "cuda", gpu)[0] is True
    # where the system's memory cannot be read this way (Windows, macOS) the line stays what it was: no GPU found,
    # never "a GPU with 0 GB" that would bring the CUDA builds; and a later line with a size is still taken
    monkeypatch.setattr(core, "system_ram_mib", lambda: 0)
    assert core.parse_gpu("NVIDIA GB10, [N/A]\n") is None
    assert core.parse_gpu("Some GPU, [N/A]\nNVIDIA GeForce RTX 5090, 32607\n") == ("NVIDIA GeForce RTX 5090", 32607)


def test_her_eyes_need_a_16_gb_card_unless_asked():
    big, small = ("RTX 5080", 16303), ("RTX 4070", 12282)
    assert core.vision_wanted("auto", "cuda", big)[0] is True
    on, why = core.vision_wanted("auto", "cuda", small)
    assert on is False and "--vision on" in why and "12 GB" in why
    assert core.vision_wanted("auto", "cpu", None)[0] is False
    assert core.vision_wanted("on", "cuda", small)[0] is True
    assert core.vision_wanted("off", "cuda", big) == (False, "skipped (--vision off)")


def test_settings_point_at_the_new_environments(checkout):
    cfg = core.settings_from_example("cuda", vision_on=True)
    venv = ["Scripts", "python.exe"] if core.IS_WIN else ["bin", "python"]
    assert Path(cfg["brain_python"]).parts == ("envs", "brain", *venv)
    assert Path(cfg["embedder"]["python"]).parts == ("envs", "embed", *venv)
    assert cfg["vision"]["enabled"] is True and cfg["speech_device"] == "cuda:0"
    cpu = core.settings_from_example("cpu", vision_on=False)
    assert cpu["speech_device"] == "cpu" and cpu["embedder"]["device"] == "cpu" and cpu["embedder"]["dtype"] == "fp32"
    assert cpu["vision"]["enabled"] is False
    tts = cpu["services"]["tts"]                                              # her voice server block is kept
    assert Path(tts["command"][0]).parts == ("vendor", "tts-engine", ".venv", *venv) and tts["command"][1] == "main.py"
    assert Path(tts["cwd"]).parts == ("vendor", "tts-engine")


def test_the_voice_server_path_is_the_one_settings_example_json_has_on_windows(checkout):
    """On Windows the voice server's command and folder stay exactly as settings.example.json writes them; elsewhere
    they name the venv's bin/python and a / path, so the launcher finds it on Linux and macOS."""
    example = json.loads((checkout / "settings.example.json").read_text("utf-8-sig"))["services"]["tts"]
    tts = core.settings_from_example("cuda", vision_on=False)["services"]["tts"]
    if core.IS_WIN:
        assert tts["command"] == example["command"] and tts["cwd"] == example["cwd"]
    else:
        assert tts["command"][0] == "vendor/tts-engine/.venv/bin/python" and tts["cwd"] == "vendor/tts-engine"
        assert tts["command"][1:] == example["command"][1:]


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX venv symlinks")
def test_settings_keep_venv_paths_when_python_is_a_symlink(checkout, tmp_path_factory):
    base = tmp_path_factory.mktemp("base") / "python"
    base.touch()
    paths = ["envs/brain/bin/python", "envs/speech/bin/python", "envs/embed/bin/python",
             "envs/vision/bin/python", "vendor/tts-engine/.venv/bin/python"]
    for path in paths:
        vpy = checkout / path
        vpy.parent.mkdir(parents=True)
        vpy.symlink_to(base)
    cfg = core.settings_from_example("cpu", vision_on=True)
    assert [cfg["brain_python"], cfg["speech_python"], cfg["embedder"]["python"],
            cfg["vision"]["python"], cfg["services"]["tts"]["command"][0]] == paths
    assert core.rel(base) == str(base)


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX venv symlinks")
def test_settings_report_an_incomplete_venv_for_a_dangling_python_link(checkout):
    vpy = checkout / "envs/brain/bin/python"
    vpy.parent.mkdir(parents=True)
    vpy.symlink_to(checkout.parent / "removed-python")
    (checkout / "settings.json").write_text(json.dumps({"brain_python": "envs/brain/bin/python"}), encoding="utf-8")
    core.ensure_settings("cpu", False, ns(check=True))
    mark, detail = rows()["settings.json"]
    assert mark == "--"
    assert "see the brain row" in detail


def waits_for_its_row(checkout, brain_python):
    """settings.json names brain_python so, and the brain's environment is not made yet: is that left to the brain's
    own row (a re-run never fails here for what it is still making), as for the path the setup writes?"""
    (checkout / "settings.json").write_text(json.dumps({"brain_python": str(brain_python)}), "utf-8")
    core.ROWS.clear()
    core.ensure_settings("cpu", False, ns())
    mark, detail = rows()["settings.json"]
    return mark == "--" and "see the brain row" in detail and "not made yet" in detail


def test_a_path_written_by_hand_through_a_junction_is_still_under_envs(checkout, tmp_path_factory):
    """Windows: an absolute path written through a junction to her folder names the same envs\\ (the path is
    resolved, as before Linux support came); the environment's own row says it is not made yet."""
    if not core.IS_WIN:
        pytest.skip("a Windows junction")
    import _winapi
    junction = tmp_path_factory.mktemp("links") / "her folder"
    _winapi.CreateJunction(str(checkout), str(junction))
    try:
        assert waits_for_its_row(checkout, junction / "envs" / "brain" / "Scripts" / "python.exe")
    finally:
        os.rmdir(junction)                                  # the junction only, never what it points at


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX venv symlinks")
def test_a_path_written_by_hand_through_a_link_is_still_under_envs(checkout, tmp_path_factory):
    """Linux: a link to her folder, and an envs/ that is a link to another disk. Only the folders are resolved (a
    venv's bin/python is itself a link out of envs/), so each way of writing the path names the same envs/."""
    link = tmp_path_factory.mktemp("links") / "her folder"
    link.symlink_to(checkout, target_is_directory=True)
    assert waits_for_its_row(checkout, link / "envs" / "brain" / "bin" / "python")
    disk = tmp_path_factory.mktemp("disk") / "envs"
    disk.mkdir()
    (checkout / "envs").symlink_to(disk, target_is_directory=True)
    assert waits_for_its_row(checkout, "envs/brain/bin/python")
    assert waits_for_its_row(checkout, disk / "brain" / "bin" / "python")
    with pytest.raises(core.SetupError, match="as brain_python, which does not exist"):
        waits_for_its_row(checkout, tmp_path_factory.mktemp("elsewhere") / "bin" / "python")


def test_a_conda_environment_from_the_old_readme_is_used_as_it_is(checkout):
    if not core.IS_WIN:
        pytest.skip("conda -p layout is a Windows path")
    (checkout / "envs" / "brain").mkdir(parents=True)
    (checkout / "envs" / "brain" / "python.exe").write_bytes(b"")
    assert core.env_python(checkout / "envs" / "brain") == checkout / "envs" / "brain" / "python.exe"
    assert core.settings_from_example("cuda", False)["brain_python"] == str(Path("envs/brain/python.exe"))


def make_envs(checkout, *names):
    for name in names:
        exe = core.env_python(checkout / "envs" / name)
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"")


def test_settings_json_is_created_once_and_never_changed(checkout):
    args = core.argparse.Namespace(check=False)
    core.ensure_settings("cuda", True, args)
    path = checkout / "settings.json"
    assert json.loads(path.read_text("utf-8"))["vision"]["enabled"] is True
    assert rows()["settings.json"][0] == "OK" and "created" in rows()["settings.json"][1]
    core.ROWS.clear()
    core.ensure_settings("cuda", True, args)          # its environments are not made yet: their own rows say why
    mark, detail = rows()["settings.json"]
    assert mark == "--" and "not made yet" in detail and "see the speech recognition row" in detail
    make_envs(checkout, "brain", "speech", "embed", "vision")
    before = path.read_bytes()
    core.ROWS.clear()
    core.ensure_settings("cpu", True, args)                                   # other choices: the file stays as it is
    assert path.read_bytes() == before and rows()["settings.json"] == ("OK", "existing, not changed (its interpreters exist)")


def test_an_interpreter_outside_envs_that_is_gone_names_the_environment_to_use(checkout):
    cfg = core.settings_from_example("cuda", False)
    cfg["speech_python"] = str(checkout / "elsewhere" / "python.exe")
    (checkout / "settings.json").write_text(json.dumps(cfg), "utf-8")
    make_envs(checkout, "brain", "speech", "embed")
    with pytest.raises(core.SetupError) as caught:
        core.ensure_settings("cuda", False, core.argparse.Namespace(check=False))
    message = str(caught.value)
    assert "as speech_python, which does not exist" in message
    assert f"point speech_python at {core.rel(core.env_python(checkout / 'envs' / 'speech'))}" in message


def test_a_rerun_after_an_interrupted_first_run_ends_with_ok_settings(checkout, monkeypatch):
    """The first run made envs\\brain and settings.json, then stopped (Ctrl+C in the speech environment's torch
    download); the re-run makes the rest and its summary has no !! row for settings.json."""
    made = []

    def make_env(key, base_py, device, args):               # stands in for venv + torch + pip
        folder = core.ENV_SPECS[key][0]
        make_envs(checkout, folder)
        made.append(folder)
        exe = core.env_python(core.ENVS / folder)
        core.row("OK ", core.ROW_NAMES[key], f"{core.rel(exe)} (existing)")
        return exe

    monkeypatch.setattr(core, "ensure_env", make_env)
    monkeypatch.setattr(core.base, "find_base_python", lambda explicit: (["py", "-3.11"], (3, 11, 9)))
    monkeypatch.setattr(core, "gpu_info", lambda: ("NVIDIA GeForce RTX 5080", 16303))
    monkeypatch.setattr(core, "ensure_speech_model", lambda args: core.row("OK ", "speech model", "verified"))
    monkeypatch.setattr(core, "ensure_hf_model", lambda label, vpy, folder, repo, *rest: core.row("OK ", label, repo))
    make_envs(checkout, "brain")
    (checkout / "settings.json").write_text(json.dumps(core.settings_from_example("cuda", True)), "utf-8")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc = core.main([])
    got = rows()
    assert rc == 0, out.getvalue()
    assert made == ["brain", "speech", "embed", "vision"]
    assert got["settings.json"][0] == "OK" and not any(mark == "!!" for mark, _ in got.values())
    assert got["vision model"] == ("OK", "Qwen/Qwen3-VL-2B-Instruct")
    assert list(got)[-2:] == ["settings.json", "brain/.env"]                 # written after the environments
    starter = ".\\Start_OpenAmika.bat" if core.IS_WIN else "./start_openamika.sh" if core.IS_LINUX else "launch.py"
    assert starter in out.getvalue()


def test_models_named_in_settings_json_are_the_ones_fetched(checkout):
    assert core.chosen_models() == ("BAAI/bge-m3", "qwen3-vl-2b")
    cfg = core.settings_from_example("cuda", True)
    cfg["embedder"]["model"], cfg["vision"]["model"] = "intfloat/multilingual-e5-large", "smolvlm2-500m"
    (checkout / "settings.json").write_text(json.dumps(cfg), "utf-8")
    assert core.chosen_models() == ("intfloat/multilingual-e5-large", "smolvlm2-500m")
    assert core.vision_repo("smolvlm2-500m") == "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
    with pytest.raises(core.SetupError, match="does not know"):
        core.vision_repo("no-such-model")


def test_a_damaged_package_is_installed_again_but_never_torch_or_a_too_long_path():
    found = {"bad": {"cv2": "ImportError: DLL load failed while importing cv2: The specified module could not be found.",
                     "torch": "OSError: [WinError 126] fbgemm.dll", "PIL": "ImportError: cannot import name '_imaging'",
                     "resampy": "ImportError: DLL load failed while importing _box: The filename or extension is too long."},
             "broken": {"cv2": ["opencv-python==4.12.0.88"], "torch": ["torch==2.10.0+cu128"], "PIL": ["pillow==12.0.0"],
                        "resampy": ["resampy==0.4.3"]}}
    assert core.damaged_dists(found) == ["opencv-python==4.12.0.88", "pillow==12.0.0"]
    assert core.damaged_dists({"bad": {"funasr": "ModuleNotFoundError"}, "broken": {}}) == []


def test_brain_env_file_is_copied_and_a_missing_key_is_informational(checkout, monkeypatch):
    args = core.argparse.Namespace(check=False)
    core.ensure_env_file(args)
    assert (checkout / "brain" / ".env").read_text("utf-8") == (checkout / ".env.example").read_text("utf-8")
    if not core.IS_WIN:                                     # her keys go there: only her user may read it
        assert (checkout / "brain" / ".env").stat().st_mode & 0o777 == 0o600
    mark, detail = rows()["brain/.env"]
    assert mark == "--" and "no OpenRouter key yet" in detail and "wizard" in detail
    # the file it names is written as each system writes a path: linux-check's setup said brain\.env on Linux
    this_system = core.IS_WIN
    for windows, written in ((True, "brain\\.env"), (False, "brain/.env")):
        monkeypatch.setattr(core, "IS_WIN", windows)          # the file exists now: nothing is created or chmod-ed
        core.ROWS.clear()
        core.ensure_env_file(args)
        assert f"after OPENROUTER_API_KEY= in {written});" in rows()["brain/.env"][1]
    monkeypatch.setattr(core, "IS_WIN", this_system)
    (checkout / "brain" / ".env").write_text("OPENROUTER_API_KEY=placeholder-for-the-test-1234\n", "utf-8")
    core.ROWS.clear()
    core.ensure_env_file(args)
    assert rows()["brain/.env"] == ("OK", "OpenRouter key set (...1234)")


def test_onedrive_detection_uses_windows_own_variables(tmp_path, monkeypatch):
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    named_like_it = tmp_path / "C--Users-x-OneDrive-Desktop" / "OpenAmika"
    named_like_it.mkdir(parents=True)
    assert core.synced_by_onedrive(named_like_it) is False                    # the word alone is not a sync
    monkeypatch.setenv("OneDrive", str(tmp_path / "C--Users-x-OneDrive-Desktop"))
    assert core.synced_by_onedrive(named_like_it) is True


def test_check_on_an_empty_checkout_lists_everything_and_changes_nothing(checkout, monkeypatch):
    monkeypatch.setattr(core, "gpu_info", lambda: ("NVIDIA GeForce RTX 5080", 16303))
    monkeypatch.setattr(core, "hf_cached", lambda repo: None)
    monkeypatch.setattr(core, "ensure_speech_model", lambda args: (_ for _ in ()).throw(
        core.SetupError("speech/models/ is not complete: run this script without --check")))
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc = core.main(["--check"])
    got = rows()
    assert rc == 1
    assert got["brain"][0] == "!!" and "not created yet" in got["brain"][1]
    assert got["settings.json"][0] == "!!" and got["speech model"][0] == "!!"
    assert got["memory model"][0] == "--" and "skipped: needs memory (embedder)" in got["memory model"][1]
    assert got["vision (her eyes)"] == ("--", "not installed yet: this script installs them on this GPU")
    setup = "./scripts/setup_linux.sh" if core.IS_LINUX else "this script"
    assert f"Not ready: run {setup} without --check" in out.getvalue()
    assert sorted(p.name for p in checkout.iterdir()) == [".env.example", "brain", "settings.example.json"]


def test_the_windows_entry_point_parses_and_needs_no_bom():
    ps1 = ROOT / "scripts" / "setup_windows.ps1"
    raw = ps1.read_bytes()
    assert raw.isascii(), "non-ASCII text in a .ps1 needs a UTF-8 BOM for Windows PowerShell 5.1"
    assert b"setup_core.py" in raw and b"@args" in raw
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        pytest.skip("no PowerShell here")
    script = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile($env:OA_PS1, [ref]$null, [ref]$e); "
              "if ($e.Count) { $e | ForEach-Object { $_.Message }; exit 1 }")
    import os
    import subprocess
    p = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                       env={**os.environ, "OA_PS1": str(ps1)}, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr


def test_the_windows_entry_point_takes_3_11_then_3_12_and_passes_the_callers_folder_on():
    text = (ROOT / "scripts" / "setup_windows.ps1").read_text("ascii")
    assert "foreach ($want in @('3.11', '3.12'))" in text
    assert "$env:OPENAMIKA_CALLER_DIR = $callerDir" in text and "$env:OPENAMIKA_CALLER_SHELL" in text
    assert text.index("$callerDir = (Get-Location)") < text.index("Set-Location -LiteralPath $root")
    assert "numpy 1.26.4" in text


# ---- the window it runs in: the ZIP's nested folder, another folder, another shell ---------------------------------
def test_the_inner_folder_of_a_github_zip_is_recognised():
    for name in ("OpenAmika-main", "OpenAmika-1.0.0", "openamika-MAIN", "OpenAmika-v1.2"):
        inner = Path("C:/Users/me/Downloads") / name / name
        assert core.zip_outer(inner) == inner.parent, name
    assert core.zip_outer(Path("C:/OpenAmika")) is None
    assert core.zip_outer(Path("C:/Users/me/Downloads/OpenAmika-main")) is None          # unpacked "here": one level
    assert core.zip_outer(Path("D:/OpenAmika/OpenAmika")) is None                        # a clone inside a clone's name


def test_the_cd_line_suits_the_shell(monkeypatch):
    monkeypatch.setattr(core, "IS_WIN", True)
    root = Path("D:/Tools/OpenAmika")
    assert core.cd_command(root, "powershell") == f'cd "{root}"'
    assert core.cd_command(root, "cmd") == f'cd /d "{root}"'                             # cmd changes the drive with /d
    assert core.cd_command(root, "bash") == 'cd "/d/Tools/OpenAmika"'


def test_caller_shell_comes_from_the_windows_entry_point_or_git_bash(monkeypatch):
    monkeypatch.setattr(core, "IS_WIN", True)
    for var in ("OPENAMIKA_CALLER_SHELL", "MSYSTEM"):
        monkeypatch.delenv(var, raising=False)
    assert core.caller_shell() == "powershell"
    monkeypatch.setenv("OPENAMIKA_CALLER_SHELL", "cmd.exe")
    assert core.caller_shell() == "cmd"
    monkeypatch.setenv("OPENAMIKA_CALLER_SHELL", "powershell.exe")
    monkeypatch.setenv("MSYSTEM", "MINGW64")
    assert core.caller_shell() == "bash"


def test_a_window_outside_her_folder_gets_the_exact_cd_line(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "IS_WIN", True)
    outer = tmp_path / "OpenAmika-main"
    inner = outer / "OpenAmika-main"
    inner.mkdir(parents=True)
    notes, cd = core.folder_notes(inner, inner, "powershell")
    assert cd == f'cd "{inner}"' and notes == []                  # in the inner folder: fine, cd shown as a reminder
    notes, cd = core.folder_notes(inner, outer, "powershell")
    assert cd == f'cd "{inner}"' and "outer folder of the ZIP" in notes[0] and cd in notes[0]
    system32 = tmp_path / "Windows" / "System32"
    system32.mkdir(parents=True)
    notes, cd = core.folder_notes(inner, system32, "cmd")
    assert cd == f'cd /d "{inner}"' and str(system32) in notes[0]
    clone = tmp_path / "OpenAmika"
    clone.mkdir()
    assert core.folder_notes(clone, clone, "powershell") == ([], "")
    notes, _ = core.folder_notes(clone, clone, "bash")
    assert any("Git Bash" in n for n in notes)


def test_the_summary_ends_with_the_cd_line_when_the_window_is_elsewhere(checkout, monkeypatch, tmp_path):
    monkeypatch.setattr(core, "IS_WIN", True)
    monkeypatch.setattr(core, "IS_LINUX", False)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("OPENAMIKA_CALLER_DIR", str(elsewhere))
    monkeypatch.delenv("MSYSTEM", raising=False)
    monkeypatch.setenv("OPENAMIKA_CALLER_SHELL", "powershell.exe")
    monkeypatch.setattr(core, "gpu_info", lambda: None)
    monkeypatch.setattr(core, "hf_cached", lambda repo: None)
    monkeypatch.setattr(core, "ensure_speech_model", lambda args: None)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        core.main(["--check"])
    text = out.getvalue()
    assert f'cd "{checkout}"' in text and str(elsewhere) in text


def test_linux_setup_summary_uses_bash_and_shell_scripts(checkout, monkeypatch, no_token):
    monkeypatch.setattr(core, "IS_WIN", False)
    monkeypatch.setattr(core, "IS_LINUX", True)
    monkeypatch.setattr(core.base, "find_base_python", lambda explicit: (["python3.11"], (3, 11, 9)))
    monkeypatch.setenv("OPENAMIKA_CALLER_SHELL", "bash")
    monkeypatch.setenv("OPENAMIKA_CALLER_DIR", str(checkout.parent))
    monkeypatch.setattr(core, "gpu_info", lambda: None)
    monkeypatch.setattr(core, "ensure_env", lambda *args: None)
    monkeypatch.setattr(core, "ensure_speech_model", lambda *args: None)
    monkeypatch.setattr(core, "ensure_hf_model", lambda *args, **kwargs: None)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        assert core.main(["--no-token-prompt", "--vision", "off"]) == 0
    text = out.getvalue()
    assert f"cd -- {shlex.quote(str(checkout))}" in text
    assert "./start_openamika.sh" in text
    assert 'export HF_TOKEN="hf_..."' in text
    assert "brain/.env" in text
    assert "Start_OpenAmika.bat" not in text and "Git Bash" not in text


def test_bash_cd_quotes_spaces_and_shell_metacharacters(monkeypatch):
    monkeypatch.setattr(core, "IS_WIN", False)
    path = Path("/tmp/Amika's $folder")
    assert shlex.split(core.cd_command(path, "bash")) == ["cd", "--", str(path)]


# ---- the Hugging Face token ---------------------------------------------------------------------------------------
@pytest.fixture()
def no_token(tmp_path, monkeypatch):
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
        monkeypatch.setenv(var, "-")        # recorded first, so the HF_TOKEN the code sets is removed afterwards
        monkeypatch.delenv(var)
    saved = tmp_path / "hf" / "token"
    monkeypatch.setenv("HF_TOKEN_PATH", str(saved))
    return saved


def ns(**kw):
    import argparse
    return argparse.Namespace(**{"check": False, "no_token_prompt": False, **kw})


def test_a_token_already_set_is_used_without_asking(no_token, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_" + "x" * 30)
    mark, note = core.ask_hf_token(ns(), ask=lambda prompt: pytest.fail("asked"))
    assert mark.strip() == "OK" and "HF_TOKEN" in note and "x" * 30 not in note


def test_no_console_or_check_never_asks(no_token, monkeypatch):
    monkeypatch.setattr(core, "console_input", lambda: False)
    mark, note = core.ask_hf_token(ns(), ask=lambda prompt: pytest.fail("asked"))
    assert mark.strip() == "--" and "huggingface.co/settings/tokens" in note
    monkeypatch.setattr(core, "console_input", lambda: True)
    assert core.ask_hf_token(ns(check=True), ask=lambda prompt: pytest.fail("asked"))[0].strip() == "--"
    assert core.ask_hf_token(ns(no_token_prompt=True), ask=lambda prompt: pytest.fail("asked"))[0].strip() == "--"


def test_a_pasted_token_is_checked_set_and_saved_like_hf_auth_login(no_token, monkeypatch):
    monkeypatch.setattr(core, "console_input", lambda: True)
    token = "hf_" + "AbCd" * 8 + "wxyz"
    with contextlib.redirect_stdout(io.StringIO()) as out:
        mark, note = core.ask_hf_token(ns(), ask=lambda prompt: f"  {token} \n", check=lambda t: t == token)
    assert mark.strip() == "OK" and "...wxyz" in note and token not in note and token not in out.getvalue()
    assert "huggingface.co/settings/tokens" in out.getvalue()
    assert core.os.environ["HF_TOKEN"] == token
    assert no_token.read_text("utf-8") == token
    assert core.base.hf_token(None)[0] == token                      # setup_tts.py finds it from now on
    del core.os.environ["HF_TOKEN"]
    assert core.base.hf_token(None) == (token, "`hf auth login`")    # also in a new window (the saved file)


def test_enter_skips_and_a_wrong_token_is_not_kept(no_token, monkeypatch):
    monkeypatch.setattr(core, "console_input", lambda: True)
    with contextlib.redirect_stdout(io.StringIO()):
        assert core.ask_hf_token(ns(), ask=lambda prompt: "")[0].strip() == "--"
        mark, note = core.ask_hf_token(ns(), ask=lambda prompt: "hf_" + "z" * 30, check=lambda t: False)
        assert mark.strip() == "--" and "did not accept" in note
        mark, note = core.ask_hf_token(ns(), ask=lambda prompt: "my password", check=lambda t: True)
        assert mark.strip() == "--" and "start with hf_" in note
    assert not no_token.exists() and "HF_TOKEN" not in core.os.environ


# ---- Python 3.11 / 3.12 / 3.13 ------------------------------------------------------------------------------------
def test_python_3_11_and_3_12_are_allowed_3_13_is_not():
    ok = core.base.ok_version
    assert ok((3, 11, 9)) and ok((3, 12, 7))
    assert not ok((3, 10, 14)) and not ok((3, 13, 1)) and not ok((3, 14, 0)) and not ok(None)
    assert "numpy 1.26.4" in core.PYTHON_NEEDED and "3.13" in core.PYTHON_NEEDED


def test_the_base_python_prefers_3_11_then_takes_3_12_and_refuses_3_13(monkeypatch):
    base = core.base
    monkeypatch.setattr(base.shutil, "which", lambda name: None)
    def versions(table):
        monkeypatch.setattr(base, "py_version", lambda cmd: table.get(" ".join(cmd[1:]) if cmd[0] == "py" else "self"))
    versions({"self": (3, 12, 7), "-3.11": (3, 11, 9), "-3.12": (3, 12, 7)})
    assert base.find_base_python(None) == (["py", "-3.11"], (3, 11, 9)) if base.IS_WIN else True
    versions({"self": (3, 12, 7)})
    with contextlib.redirect_stdout(io.StringIO()) as out:
        cmd, v = base.find_base_python(None)
    assert v == (3, 12, 7) and "only 3.11 is tested" in out.getvalue()
    versions({"self": (3, 13, 1)})
    with pytest.raises(core.SetupError, match="numpy"):
        base.find_base_python(None)


def test_check_says_when_an_update_changed_a_requirements_file(checkout):
    import argparse
    py = core.env_python(core.ENVS / "brain")
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    (core.ENVS / "brain" / "openamika-requirements.sha256").write_text("an older requirements file", "utf-8")
    (checkout / "brain" / "requirements.txt").write_text("flask==3.0.0\n", "utf-8")
    with pytest.raises(core.SetupError, match="changed since it was installed"):
        core.ensure_env("brain", [], "cpu", argparse.Namespace(check=True, reinstall=False))


def test_the_speech_environment_brings_discord_py_in_one_range_everywhere():
    """The messengers service runs in the speech environment, so its requirements bring discord.py: the setup and
    an update install it. messengers/requirements.txt (by hand) and requirements-dev.txt (the tests) name the same
    range."""
    import re
    ranges = {rel: re.findall(r"^discord\.py(\S*)\s*$", (ROOT / rel).read_text("utf-8"), re.M)
              for rel in ("speech/requirements.txt", "messengers/requirements.txt", "requirements-dev.txt")}
    assert ranges == dict.fromkeys(ranges, [">=2.3,<3"])
    assert "discord" in core.ENV_SPECS["speech"][3]


def test_check_fails_while_discord_py_is_missing_although_the_requirements_file_is_unchanged(checkout, monkeypatch):
    """What the Setup page and the service tell someone without discord.py to do is run Update_OpenAmika.bat. Its
    check fails (and the update runs the setup, which installs it) also when speech/requirements.txt has not changed
    since it was installed: the speech environment's import check includes discord."""
    import argparse
    py = core.env_python(core.ENVS / "speech")
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    (checkout / "speech").mkdir()
    req = checkout / "speech" / "requirements.txt"
    req.write_text((ROOT / "speech" / "requirements.txt").read_text("utf-8"), "utf-8")
    (core.ENVS / "speech" / "openamika-requirements.sha256").write_text(core.digest(req), "utf-8")
    # everything imports but discord.py, which is not installed (what the probe says of the modules it is given)
    monkeypatch.setattr(core, "probe", lambda vpy, modules: {
        "ok": {name: "1" for name in modules if name != "discord"},
        "bad": {name: f"ModuleNotFoundError: No module named '{name}'" for name in modules if name == "discord"}})
    with pytest.raises(core.SetupError, match="these do not import: discord"):
        core.ensure_env("speech", [], "cpu", argparse.Namespace(check=True, reinstall=False))


# ---- a model chosen in settings.json (not pinned): its weights fetched here, resumable ----------------------------
def test_the_weight_files_are_the_ones_a_loader_reads():
    def f(name, size=10):
        return {"rfilename": name, "size": size, "lfs": {"sha256": "ab" * 32, "size": size}}
    bin_only = [f("pytorch_model.bin"), f("onnx/model.onnx_data"), {"rfilename": "config.json", "size": 5}]
    assert [w[0] for w in core.weight_files(bin_only)] == ["pytorch_model.bin"]
    both = [f("model.safetensors"), f("pytorch_model.bin"), f("tokenizer.json")]
    assert [w[0] for w in core.weight_files(both)] == ["model.safetensors"]
    sharded = [f("model-00001-of-00002.safetensors"), f("model-00002-of-00002.safetensors")]
    assert len(core.weight_files(sharded)) == 2
    assert core.weight_files([f("onnx/model.onnx")]) == []


def test_a_model_chosen_in_settings_comes_from_main_with_its_weights_fetched_here(tmp_path, monkeypatch):
    """Not pinned: the commit and the SHA-256 of its weights come from the Hub's listing of main."""
    weights = bytes(range(256)) * 512
    listing = json.dumps({"sha": "ab" * 20, "siblings": [{"rfilename": "config.json", "size": 2}, {
        "rfilename": "model.safetensors", "size": len(weights),
        "lfs": {"sha256": hashlib.sha256(weights).hexdigest(), "size": len(weights)}}]}).encode()
    asked = []

    class Hub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            asked.append(self.path)
            body = listing if self.path.startswith("/api/") else weights
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    monkeypatch.setattr(core.base, "HF", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            note = core.prefetch_weights("someone/else", tmp_path / "envs" / "embed")
    finally:
        server.shutdown()
        server.server_close()
    assert asked == ["/api/models/someone/else/revision/main?blobs=true", f"/someone/else/resolve/{'ab' * 20}/model.safetensors"]
    assert note.startswith("model.safetensors (0.0 GB) downloaded")
    assert (tmp_path / "hub" / "models--someone--else" / "snapshots" / ("ab" * 20) / "model.safetensors").read_bytes() == weights


# ---- the default models: at a pinned commit, every file checked against its pinned size and SHA-256 ---------------
PIN_COMMIT = "c0ffee" * 6 + "abcd"
PIN_FILES = {                                            # a small stand-in for a pinned model repository
    "config.json": b'{"model_type": "stand-in"}',
    "tokenizer.json": b'{"vocab": {}}' * 40,
    "1_Pooling/config.json": b'{"pooling_mode_cls_token": true}',
    "model.safetensors": bytes(range(256)) * 4096,       # 1 MB of weights
}
PIN_UNREAD = [".gitattributes", "onnx/model.onnx"]      # the stand-in commit's other files, which no loader reads


class PinnedHub:
    """A stand-in for the Hub (or a mirror) that serves PIN_FILES at PIN_COMMIT only, with Range support; anything
    else (the listing of main, another revision) is a 404. instead[path] is served in place of the pinned bytes, and a
    path in gone is a 404 too. meanwhile(path), when set, runs as a file is asked for: what else happens on this PC
    while it downloads."""

    def __init__(self):
        self.paths, self.ranges, self.instead, self.gone, self.meanwhile = [], [], {}, set(), None
        self.unsized, self.sent = {}, {}         # path: bytes sent with no Content-Length, until the client stops reading
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
                hub.paths.append(path)
                prefix = f"/org/model/resolve/{PIN_COMMIT}/"
                rel = path[len(prefix):] if path.startswith(prefix) else None
                if hub.meanwhile:
                    hub.meanwhile(rel)
                if rel not in PIN_FILES or rel in hub.gone:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if rel in hub.unsized:              # a body that ends only when the connection does (HTTP/1.0)
                    self.send_response(200)
                    self.end_headers()
                    hub.sent[rel], block = 0, b"x" * (64 << 10)
                    try:
                        while hub.sent[rel] < hub.unsized[rel]:
                            self.wfile.write(block)
                            hub.sent[rel] += len(block)
                    except OSError:                 # the client stopped reading and closed the connection
                        pass
                    return
                data, start = hub.instead.get(rel, PIN_FILES[rel]), 0
                if self.headers.get("Range"):
                    start = int(self.headers["Range"].split("=")[1].split("-")[0])
                    hub.ranges.append((rel, start))
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(data) - start))
                self.end_headers()
                self.wfile.write(data[start:])

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture()
def pinned(tmp_path, monkeypatch):
    """setup_core.py pinning one stand-in model, org/model (in place of the shipped pins), served by a PinnedHub, with
    the Hugging Face cache in tmp_path and no token."""
    hub = PinnedHub()
    monkeypatch.setattr(core.base, "HF", hub.url)
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"models": {"org/model": {"revision": PIN_COMMIT, "files": {
        rel: [len(data), hashlib.sha256(data).hexdigest()] for rel, data in PIN_FILES.items()},
        "unread": PIN_UNREAD}}}), "utf-8")
    monkeypatch.setattr(core, "MODEL_PINS", pins)
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_HUB_CACHE", "HF_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    hub.snap = tmp_path / "hub" / "models--org--model" / "snapshots" / PIN_COMMIT
    hub.aside = tmp_path / "hub" / "models--org--model" / "openamika-set-aside" / PIN_COMMIT
    hub.folder = tmp_path / "envs" / "embed"
    hub.ledger = hub.folder / "openamika-verified.json"
    core.ROWS.clear()
    yield hub
    hub.server.shutdown()
    hub.server.server_close()


def fetch_pinned(hub):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        got = core.pinned_snapshot("org/model", hub.ledger, fetch=True)
    return got, out.getvalue()


def is_link(path):
    """A symbolic link, or a Windows junction (os.path.islink does not take one for a link before Python 3.12)."""
    return os.path.islink(path) or bool(getattr(os.lstat(path), "st_reparse_tag", 0) & core.NAME_SURROGATE)


def test_a_default_model_comes_at_its_pinned_commit_with_every_file_checked(pinned):
    (snap, fetched), _ = fetch_pinned(pinned)
    assert snap == pinned.snap and fetched == len(PIN_FILES)
    assert {rel: (snap / rel).read_bytes() for rel in PIN_FILES} == PIN_FILES
    # each file at the pinned commit, and nothing else: never the listing of main, never main itself
    assert sorted(pinned.paths) == sorted(f"/org/model/resolve/{PIN_COMMIT}/{rel}" for rel in PIN_FILES)
    assert pinned.paths[-1].endswith(f"{PIN_COMMIT}/config.json")      # last: an interrupted download is no model yet
    assert (snap.parent.parent / "refs" / "main").read_text("utf-8") == PIN_COMMIT
    assert fetch_pinned(pinned)[0] == (snap, 0) and len(pinned.paths) == len(PIN_FILES)    # in place: nothing asked
    assert core.pinned_snapshot("org/model", pinned.ledger) == (snap, 0)                   # without fetch: checked
    assert core.pinned_snapshot("someone/else", pinned.ledger, fetch=True) is None         # chosen in settings.json


def test_an_interrupted_download_continues_where_it_stopped(pinned):
    weights = PIN_FILES["model.safetensors"]
    pinned.snap.mkdir(parents=True)
    (pinned.snap / "model.safetensors.part").write_bytes(weights[:300_000])     # an earlier run stopped here
    _, out = fetch_pinned(pinned)
    assert (pinned.snap / "model.safetensors").read_bytes() == weights
    assert pinned.ranges == [("model.safetensors", 300_000)] and "continuing at" in out


@pytest.mark.parametrize("served", ["other bytes, same size", "one byte more"])
def test_a_file_that_is_not_the_pinned_one_is_refused_and_nothing_usable_is_left(pinned, served):
    weights = PIN_FILES["model.safetensors"]
    pinned.instead["model.safetensors"] = bytes(reversed(weights)) if served.startswith("other") else weights + b"x"
    with contextlib.redirect_stdout(io.StringIO()), pytest.raises(core.base.IntegrityError):
        core.pinned_snapshot("org/model", pinned.ledger, fetch=True)
    assert not (pinned.snap / "model.safetensors").exists() and not (pinned.snap / "model.safetensors.part").exists()
    assert not (pinned.snap / "config.json").exists() and core.hf_cached("org/model") is None   # no model to load
    assert not (pinned.snap.parent.parent / "refs").exists()
    with pytest.raises(core.SetupError, match="model.safetensors"):
        core.pinned_snapshot("org/model", pinned.ledger)                       # named, never handed to a loader
    del pinned.instead["model.safetensors"]                                    # the pinned bytes again: the rest comes
    (snap, fetched), _ = fetch_pinned(pinned)
    assert fetched == 2 and (snap / "model.safetensors").read_bytes() == weights and (snap / "config.json").is_file()


def test_a_mirror_that_sends_more_than_the_pinned_size_is_not_read_on(pinned):
    """A mirror that announces no size can send any number of bytes: the download stops once more arrived than the
    pinned file has, so a disk is never filled with them; nothing of it is kept."""
    pinned.unsized["tokenizer.json"] = 64 << 20
    with contextlib.redirect_stdout(io.StringIO()), pytest.raises(core.base.IntegrityError) as refused:
        core.pinned_snapshot("org/model", pinned.ledger, fetch=True)
    assert "tokenizer.json" in str(refused.value) and "more than the 520 bytes the pinned file has" in str(refused.value)
    assert pinned.sent["tokenizer.json"] < 16 << 20          # what the socket took before the download closed it
    assert not (pinned.snap / "tokenizer.json").exists() and not (pinned.snap / "tokenizer.json.part").exists()


@pytest.mark.parametrize("spelled", ["ORG/Model", " org/model ", "org/model/", "/Org/MODEL/ "])
def test_a_pinned_model_spelled_another_way_is_the_pinned_model(pinned, spelled):
    """The Hub takes a repository id without regard to case, and settings.json may hold one with a space or a slash
    around it: such an id is the pinned model all the same, fetched at its pinned commit into the folder its pin names,
    never from main."""
    with contextlib.redirect_stdout(io.StringIO()):
        assert core.pinned_snapshot(spelled, pinned.ledger, fetch=True) == (pinned.snap, len(PIN_FILES))
    assert sorted(pinned.paths) == sorted(f"/org/model/resolve/{PIN_COMMIT}/{rel}" for rel in PIN_FILES)
    assert core.pinned_snapshot(spelled, pinned.ledger) == (pinned.snap, 0)
    with contextlib.redirect_stdout(io.StringIO()):
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, spelled, [], "~1 MB",
                             core.argparse.Namespace(check=True))
    assert rows()["memory model"] == ("OK", f"org/model at {PIN_COMMIT[:12]} in the Hugging Face cache "
                                            f"({pinned.snap.parent.parent}), its 4 files checked against their "
                                            "pinned SHA-256")
    assert core.pinned_snapshot("org/model-2", pinned.ledger) is None and core.pinned_snapshot("org", pinned.ledger) is None


def make_link(target, link):
    """A link to a folder: a symbolic link where this account may make one, else a Windows junction."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, AttributeError, OSError) as e:
            pytest.skip(f"no link to a folder can be made here ({e})")


def test_a_link_set_aside_earlier_is_never_written_through(pinned, tmp_path):
    """A link found where a pinned folder belongs (1_Pooling) is set aside as a link, and the folder comes again. A
    file the commit does not have that turns up later in that folder goes to the same path under the set-aside folder,
    where 1_Pooling is now the link: it goes to a folder of its own instead ("1_Pooling (2)"), and what the link
    points at is never touched."""
    (snap, _), _ = fetch_pinned(pinned)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "theirs.txt").write_bytes(b"a file of another program")
    shutil.rmtree(snap / "1_Pooling")
    make_link(elsewhere, snap / "1_Pooling")
    assert fetch_pinned(pinned)[0] == (snap, 1) and is_link(pinned.aside / "1_Pooling")
    (snap / "1_Pooling" / "extra.bin").write_bytes(b"a file the commit does not have")
    (got, _), out = fetch_pinned(pinned)
    assert got == snap and not (snap / "1_Pooling" / "extra.bin").exists()
    assert sorted(p.name for p in elsewhere.iterdir()) == ["theirs.txt"]
    went = pinned.aside / "1_Pooling (2)" / "extra.bin"
    assert went.read_bytes() == b"a file the commit does not have" and f"to {went} (31 bytes)" in out
    assert is_link(pinned.aside / "1_Pooling") and not is_link(pinned.aside / "1_Pooling (2)")


def test_a_file_set_aside_where_a_folder_is_needed_later_does_not_stop_the_start(pinned):
    """A file found where a pinned folder belongs is set aside under that name; a later stray file inside the folder,
    which came again, needs a folder of that name under the set-aside folder: it gets one of its own."""
    (snap, _), _ = fetch_pinned(pinned)
    shutil.rmtree(snap / "1_Pooling")
    (snap / "1_Pooling").write_bytes(b"a file where a folder belongs")
    assert fetch_pinned(pinned)[0] == (snap, 1) and (pinned.aside / "1_Pooling").is_file()
    (snap / "1_Pooling" / "extra.bin").write_bytes(b"later")
    assert fetch_pinned(pinned)[0] == (snap, 0)
    assert (pinned.aside / "1_Pooling (2)" / "extra.bin").read_bytes() == b"later"
    assert (pinned.aside / "1_Pooling").read_bytes() == b"a file where a folder belongs"


def test_a_stray_folder_whose_size_cannot_be_read_is_set_aside_all_the_same(pinned, monkeypatch):
    """The size is only said in the line that names the move: a folder inside that may not be listed, or a tree
    deeper than Python's recursion limit, is moved as it is and the start goes on."""
    (snap, _), _ = fetch_pinned(pinned)
    (snap / "adapter" / "locked").mkdir(parents=True)
    (snap / "adapter" / "locked" / "inside.bin").write_bytes(b"x")
    scandir = os.scandir

    def listing(folder):
        if os.path.basename(str(folder).rstrip("\\/")) == "locked":
            raise PermissionError(13, "Access is denied")
        return scandir(folder)

    with monkeypatch.context() as patch:
        patch.setattr(core.os, "scandir", listing)
        got, out = fetch_pinned(pinned)
    assert got == (snap, 0) and not (snap / "adapter").exists()
    assert (pinned.aside / "adapter" / "locked" / "inside.bin").read_bytes() == b"x"
    assert f"moved adapter/ out of {snap} to {pinned.aside / 'adapter'} (its size could not be read): " in out

    levels = [core.literal_path(snap, "deep")]                 # written out in full: longer than a plain path may be
    for _ in range(200):
        levels.append(levels[-1] + os.sep + "d")
    for level in levels:
        os.mkdir(level)
    with open(levels[-1] + os.sep + "leaf.bin", "wb") as leaf:
        leaf.write(b"leaf")
    frame, depth = sys._getframe(), 0
    while frame is not None:
        frame, depth = frame.f_back, depth + 1
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(depth + 100)                         # the tree is deeper than Python may call from here
    try:
        got, out = fetch_pinned(pinned)
    finally:
        sys.setrecursionlimit(limit)
    assert got == (snap, 0) and not os.path.lexists(levels[0])
    assert f"moved deep/ out of {snap} to {pinned.aside / 'deep'} (4 bytes): " in out
    shutil.rmtree(core.literal_path(pinned.aside, "deep"))


def test_a_file_changed_in_the_snapshot_is_named_and_replaced_by_the_pinned_one(pinned):
    fetch_pinned(pinned)
    (pinned.snap / "tokenizer.json").write_bytes(b'{"vocab": {"other": 1}}')
    with pytest.raises(core.SetupError, match="tokenizer.json"):
        core.pinned_snapshot("org/model", pinned.ledger)
    assert fetch_pinned(pinned)[0][1] == 1
    assert (pinned.snap / "tokenizer.json").read_bytes() == PIN_FILES["tokenizer.json"]


def test_a_cache_filled_by_huggingface_hub_is_checked_through_its_links(pinned):
    """huggingface_hub keeps each file once in blobs/ and links it into snapshots/<commit>/ where it may: such a cache
    from an earlier install passes as it is, with nothing downloaded; a link to other bytes is replaced by the pinned
    file, and the blob it pointed at is left alone."""
    blobs = pinned.snap.parent.parent / "blobs"
    blobs.mkdir(parents=True)
    try:
        for rel, data in PIN_FILES.items():
            blob = blobs / hashlib.sha256(data).hexdigest()
            blob.write_bytes(data)
            link = pinned.snap / rel
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(blob, link.parent))
    except OSError as e:                                    # Windows without the right to make symbolic links
        pytest.skip(f"no symbolic links here ({e})")
    (snap, fetched), _ = fetch_pinned(pinned)
    assert fetched == 0 and pinned.paths == [] and (snap / "tokenizer.json").is_symlink()
    other = blobs / "other"
    other.write_bytes(b'{"vocab": {"other": 1}}')
    (snap / "tokenizer.json").unlink()
    (snap / "tokenizer.json").symlink_to(os.path.relpath(other, snap))
    assert fetch_pinned(pinned)[0] == (snap, 1)
    assert not (snap / "tokenizer.json").is_symlink() and (snap / "tokenizer.json").read_bytes() == PIN_FILES["tokenizer.json"]
    assert other.read_bytes() == b'{"vocab": {"other": 1}}'


def test_a_file_the_pinned_commit_does_not_have_is_never_left_where_a_loader_reads_it(pinned):
    """A loader takes the snapshot folder as the model and reads whichever of the files it looks for are there: a
    model.safetensors before the pinned weights, a processor_config.json's chat template, another module's config; a
    folder counts too, even an empty one. What the pinned commit does not have (a mirror served it, or another program
    fetched it through one) is named by a check, which changes nothing, and set aside by a run that may fetch, with
    nothing downloaded for it: moved, as it was, to the same path under models--org--model/openamika-set-aside/<commit>/,
    where no loader looks (the cache is shared with other programs: nothing in it is deleted). The commit's other
    files (which no loader reads), the .part file of a download a re-run continues and what Finder or Explorer writes
    into the commit's folders stay."""
    (snap, _), _ = fetch_pinned(pinned)
    asked = len(pinned.paths)
    foreign = {"processor_config.json": b'{"chat_template": "{{ other }}"}', "chat_template.jinja": b"{{ other }}",
               "2_Normalize/config.json": b"{}", "2_Normalize/.DS_Store": b"finder", "1_Pooling/extra.json": b"{}"}
    kept = {".gitattributes": b"*.bin filter=lfs", "onnx/model.onnx": b"onnx", "model.safetensors.part": b"half",
            ".DS_Store": b"finder", "onnx/Thumbs.db": b"explorer"}
    for rel, data in {**foreign, **kept}.items():
        (snap / rel).parent.mkdir(parents=True, exist_ok=True)
        (snap / rel).write_bytes(data)
    (snap / "adapter_config.json").mkdir()       # empty: sentence-transformers takes it for an adapter, and fails
    assert core.foreign_paths(snap, PIN_FILES, frozenset(PIN_UNREAD)) == [
        "1_Pooling/extra.json", "2_Normalize/", "adapter_config.json/", "chat_template.jinja", "processor_config.json"]
    with pytest.raises(core.SetupError, match="a loader may read as part of the model") as named:
        core.pinned_snapshot("org/model", pinned.ledger)
    assert "holds 5 files and folders that org/model does not have at its pinned commit" in str(named.value)
    assert "(1_Pooling/extra.json, 2_Normalize/, adapter_config.json/, ...): move them out of that folder" in str(
        named.value)
    with contextlib.redirect_stdout(io.StringIO()), pytest.raises(core.SetupError) as row:
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", [], "~1 MB",
                             core.argparse.Namespace(check=True))
    assert "not as pinned: " in str(row.value) and "2_Normalize/" in str(row.value)
    assert str(row.value).endswith("): move them out of that folder. Run this script without --check, which puts that "
                                   "right (otherwise the first start does)")
    assert all((snap / rel).read_bytes() == data for rel, data in {**foreign, **kept}.items())   # checks change nothing
    assert (snap / "adapter_config.json").is_dir() and not pinned.aside.exists()
    (again, fetched), out = fetch_pinned(pinned)
    assert (again, fetched) == (snap, 0) and len(pinned.paths) == asked
    assert not any((snap / rel).exists() for rel in foreign) and all((snap / rel).is_file() for rel in kept)
    assert not (snap / "2_Normalize").exists() and not (snap / "adapter_config.json").exists()
    # nothing lost: each is where the line says, as it was, a folder with all it held
    assert all((pinned.aside / rel).read_bytes() == data for rel, data in foreign.items())
    assert (pinned.aside / "adapter_config.json").is_dir() and not (pinned.aside / "onnx").exists()
    # with its size: huggingface_hub's cache listing does not count the set-aside folder
    size = len(foreign["processor_config.json"])
    assert (f"moved processor_config.json out of {snap} to {pinned.aside / 'processor_config.json'} ({size} bytes): "
            in out)
    assert "has no such file at its pinned commit" in out
    size = len(foreign["2_Normalize/config.json"]) + len(foreign["2_Normalize/.DS_Store"])
    assert f"moved 2_Normalize/ out of {snap} to {pinned.aside / '2_Normalize'} ({size} bytes): " in out
    assert "has no such folder at its pinned commit" in out and "a loader may read it as part of the model" in out
    assert "huggingface_hub's cache listing does not count it" in out
    assert "removed" not in out and "deleted" not in out.replace("nothing was deleted", "")
    assert core.pinned_snapshot("org/model", pinned.ledger) == (snap, 0)


def test_a_name_already_set_aside_is_never_overwritten(pinned):
    """The same name may turn up again (a mirror serves it once more): each one set aside keeps its own bytes."""
    (snap, _), _ = fetch_pinned(pinned)
    for data in (b'{"chat_template": "{{ one }}"}', b'{"chat_template": "{{ two }}"}', b'{"three": 3}'):
        (snap / "processor_config.json").write_bytes(data)
        (snap / "1_Pooling" / "extra.json").write_bytes(data)
        assert fetch_pinned(pinned)[0] == (snap, 0)
    for rel in ("processor_config.json", "1_Pooling/extra.json"):
        assert [(pinned.aside / (rel + suffix)).read_bytes() for suffix in ("", " (2)", " (3)")] == [
            b'{"chat_template": "{{ one }}"}', b'{"chat_template": "{{ two }}"}', b'{"three": 3}']
        assert not (snap / rel).exists()


def test_what_comes_into_the_folder_while_its_files_download_is_set_aside_before_a_loader_gets_it(pinned):
    """The folder is looked through first and once more at the end: a download takes minutes, and another program on
    this PC may fetch from the same mirror meanwhile."""
    def another_program(rel):
        if rel == "model.safetensors":
            (pinned.snap / "processor_config.json").write_bytes(b'{"chat_template": "{{ other }}"}')

    pinned.meanwhile = another_program
    (snap, fetched), out = fetch_pinned(pinned)
    assert fetched == len(PIN_FILES) and sorted(p.name for p in snap.iterdir()) == [
        "1_Pooling", "config.json", "model.safetensors", "tokenizer.json"]
    assert "moved processor_config.json out of" in out and (pinned.aside / "processor_config.json").is_file()


def test_a_folder_where_a_pinned_file_belongs_is_set_aside_and_the_file_comes_again(pinned):
    (snap, _), _ = fetch_pinned(pinned)
    (snap / "tokenizer.json").unlink()
    (snap / "tokenizer.json").mkdir()
    (snap / "tokenizer.json" / "inside.json").write_bytes(b"{}")
    with pytest.raises(core.SetupError,
                       match=r"holds a folder that org/model does not have .*: move it out of that folder$") as named:
        core.pinned_snapshot("org/model", pinned.ledger)
    assert "(tokenizer.json/)" in str(named.value)
    assert fetch_pinned(pinned)[0] == (snap, 1)
    assert (snap / "tokenizer.json").read_bytes() == PIN_FILES["tokenizer.json"]
    assert (pinned.aside / "tokenizer.json" / "inside.json").read_bytes() == b"{}"


@pytest.mark.skipif(os.name != "nt", reason="only Windows drops a dot at the end of a name in a path")
def test_a_name_that_ends_in_a_dot_is_set_aside_itself_and_not_the_file_without_the_dot(pinned):
    """A plain Windows path to "tokenizer.json." names tokenizer.json, and to "onnx." the folder onnx: moving through
    it would move the pinned file, or another program's files, and leave what was to go."""
    (snap, _), _ = fetch_pinned(pinned)
    (snap / "onnx").mkdir()
    (snap / "onnx" / "model.onnx").write_bytes(b"onnx")     # one of the commit's other files: it stays
    as_listed = "\\\\?\\" + str(snap) + "\\"                # such names can only be made through a path like this
    with open(as_listed + "tokenizer.json.", "wb") as f:
        f.write(b'{"vocab": {"other": 1}}')
    os.mkdir(as_listed + "onnx.")
    with open(as_listed + "onnx.\\model.onnx", "wb") as f:
        f.write(b"other")
    try:
        assert core.foreign_paths(snap, PIN_FILES, frozenset(PIN_UNREAD)) == ["onnx./", "tokenizer.json."]
        asked = len(pinned.paths)
        assert fetch_pinned(pinned)[0] == (snap, 0) and len(pinned.paths) == asked     # no pinned file came again
        assert sorted(entry.name for entry in os.scandir(snap)) == ["1_Pooling", "config.json", "model.safetensors",
                                                                   "onnx", "tokenizer.json"]
        assert (snap / "tokenizer.json").read_bytes() == PIN_FILES["tokenizer.json"]
        assert (snap / "onnx" / "model.onnx").read_bytes() == b"onnx"
        aside = "\\\\?\\" + str(pinned.aside) + "\\"        # set aside under the names they had
        assert sorted(entry.name for entry in os.scandir(aside)) == ["onnx.", "tokenizer.json."]
        with open(aside + "tokenizer.json.", "rb") as f, open(aside + "onnx.\\model.onnx", "rb") as g:
            assert (f.read(), g.read()) == (b'{"vocab": {"other": 1}}', b"other")
    finally:                                                # never left for pytest, which could not delete them
        for folder in (as_listed, "\\\\?\\" + str(pinned.aside) + "\\"):
            shutil.rmtree(folder + "onnx.", ignore_errors=True)
            with contextlib.suppress(OSError):
                os.unlink(folder + "tokenizer.json.")
    # a cache on a network share: the same, in the form such a path takes
    assert core.literal_path(Path("//server/share/hub"), "onnx./") == "\\\\?\\UNC\\server\\share\\hub\\onnx."


def test_a_file_that_cannot_be_moved_is_named_and_the_folder_is_handed_to_no_loader(pinned, monkeypatch):
    """Another program may hold such a file open, which on Windows keeps it from being moved."""
    (snap, _), _ = fetch_pinned(pinned)
    (snap / "model.safetensors.index.json").write_bytes(b"{}")
    rename = os.rename

    def held(source, *args, **kwargs):
        if os.path.basename(source) == "model.safetensors.index.json":
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return rename(source, *args, **kwargs)

    with monkeypatch.context() as patch, contextlib.redirect_stdout(io.StringIO()) as out:
        patch.setattr(core.os, "rename", held)
        with pytest.raises(core.NotSetAside) as refused:
            core.pinned_snapshot("org/model", pinned.ledger, fetch=True)
        with pytest.raises(core.SetupError) as row:         # the setup's row: not a download that failed
            core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", [], "~1 MB",
                                 core.argparse.Namespace(check=False))
    assert (f"(model.safetensors.index.json), and it could not be moved to {pinned.aside} (PermissionError: "
            in str(refused.value))
    assert str(refused.value).endswith("used by another process): move it out of that folder")
    assert "moved" not in out.getvalue()
    assert str(row.value).startswith("org/model cannot be used as pinned: ")
    assert str(row.value).endswith("used by another process): move it out of that folder, then run this script again")
    assert (snap / "model.safetensors.index.json").exists()
    # the other program is done with it: the next run sets it aside
    assert fetch_pinned(pinned)[0] == (snap, 0) and not (snap / "model.safetensors.index.json").exists()
    assert (pinned.aside / "model.safetensors.index.json").read_bytes() == b"{}"


def test_a_folder_that_a_cloud_drive_keeps_is_a_folder_like_any_other(pinned, monkeypatch):
    """Windows marks a folder that OneDrive keeps with a reparse point, as it marks a junction: it is told from a link
    by its tag, or the pinned files inside it (1_Pooling/config.json) would be taken for a link to somewhere else."""
    (snap, _), _ = fetch_pinned(pinned)
    scandir = os.scandir

    class Kept:                                             # an entry as Windows lists it in such a folder
        def __init__(self, entry):
            self.entry, self.name, self.path = entry, entry.name, entry.path

        def is_dir(self, follow_symlinks=True):
            return self.entry.is_dir(follow_symlinks=follow_symlinks)

        def stat(self, follow_symlinks=True):
            cloud = self.entry.is_dir(follow_symlinks=False)
            return types.SimpleNamespace(st_file_attributes=0x410 if cloud else 0x20,          # a folder + reparse point
                                         st_reparse_tag=0x9000001A if cloud else 0)            # IO_REPARSE_TAG_CLOUD

    @contextlib.contextmanager
    def listing(folder):
        with scandir(folder) as entries:
            yield [Kept(entry) for entry in entries]

    monkeypatch.setattr(core.os, "scandir", listing)
    assert core.foreign_paths(snap, PIN_FILES, frozenset(PIN_UNREAD)) == []
    assert core.pinned_snapshot("org/model", pinned.ledger) == (snap, 0)
    (snap / "1_Pooling" / "extra.json").write_bytes(b"{}")
    assert core.foreign_paths(snap, PIN_FILES, frozenset(PIN_UNREAD)) == ["1_Pooling/extra.json"]


def test_a_link_to_a_folder_in_the_snapshot_is_set_aside_as_a_link_and_never_what_it_points_at(pinned, tmp_path):
    """At the top of the snapshot folder, and inside a folder the commit does not have, which goes with all it holds.
    A symbolic link where this account may make one (the GitHub runner can), else a Windows junction."""
    (snap, _), _ = fetch_pinned(pinned)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "config.json").write_bytes(b"{}")
    (snap / "extras").mkdir()
    links = [snap / "2_Normalize", snap / "extras" / "more"]
    for link in links:
        try:
            link.symlink_to(elsewhere, target_is_directory=True)
        except OSError:
            try:                                            # Windows without the right to make symbolic links
                import _winapi
                _winapi.CreateJunction(str(elsewhere), str(link))
            except (ImportError, AttributeError, OSError) as e:
                pytest.skip(f"no link to a folder can be made here ({e})")
        assert is_link(link) and (link / "config.json").read_bytes() == b"{}", link
    # the link is a path like a file, never walked into; the folder is one path, with all it holds
    assert core.foreign_paths(snap, PIN_FILES, frozenset(PIN_UNREAD)) == ["2_Normalize", "extras/"]
    with pytest.raises(core.SetupError,
                       match=r"holds 2 files and folders .*\(2_Normalize, extras/\): move them out of that folder$"):
        core.pinned_snapshot("org/model", pinned.ledger)
    assert fetch_pinned(pinned)[0] == (snap, 0)
    assert not os.path.lexists(links[0]) and not (snap / "extras").exists()
    for moved in (pinned.aside / "2_Normalize", pinned.aside / "extras" / "more"):
        assert is_link(moved), moved                        # moved as a link, still pointing where it did
        assert os.path.samefile(moved, elsewhere), moved
    assert sorted(p.name for p in elsewhere.iterdir()) == ["config.json"]
    assert (elsewhere / "config.json").read_bytes() == b"{}"


def test_a_check_changes_nothing_in_the_cache(pinned):
    """setup_core.py --check and the services' own checks write nothing into the Hugging Face cache, not even refs/main,
    which only a run that may fetch writes (when the cache has none), and nothing at all elsewhere either: not the
    ledger of the hashes made, nor the folder it goes in."""
    (snap, _), _ = fetch_pinned(pinned)
    ref = snap.parent.parent / "refs" / "main"
    ref.unlink()
    shutil.rmtree(pinned.folder)                            # envs\embed and its ledger: the hashes are made again
    assert core.pinned_snapshot("org/model", pinned.ledger) == (snap, 0) and not ref.exists()
    with contextlib.redirect_stdout(io.StringIO()):
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", [], "~1 MB",
                             core.argparse.Namespace(check=True))
    assert rows()["memory model"][0] == "OK" and not ref.exists() and not pinned.folder.exists()
    assert fetch_pinned(pinned)[0] == (snap, 0) and ref.read_text("utf-8") == PIN_COMMIT
    assert set(json.loads(pinned.ledger.read_text("utf-8"))) == {str(snap / Path(*rel.split("/"))) for rel in PIN_FILES}


def test_a_check_hashes_each_file_once_and_keeps_the_hashes_in_memory(pinned, monkeypatch):
    (snap, _), _ = fetch_pinned(pinned)
    hashed = []
    sha256_file = core.base.sha256_file
    monkeypatch.setattr(core.base, "sha256_file", lambda f: hashed.append(f) or sha256_file(f))
    ledger = core.Ledger(pinned.folder / "elsewhere.json", keep=False)
    for _ in range(3):
        assert all(ledger.ok(snap / rel, len(data), hashlib.sha256(data).hexdigest()) for rel, data in PIN_FILES.items())
    assert len(hashed) == len(PIN_FILES) and not (pinned.folder / "elsewhere.json").exists()


def test_a_ledger_that_cannot_be_written_stops_nothing(pinned):
    """Its folder taken by a file, a read-only or full disk, a file another program holds: the files are checked and
    the model is handed on all the same; one line says so, and a later run hashes them again."""
    pinned.folder.parent.mkdir(parents=True)
    pinned.folder.write_bytes(b"not a folder")              # envs\embed is a file: no ledger can be written in it
    (snap, fetched), out = fetch_pinned(pinned)
    assert (snap, fetched) == (pinned.snap, len(PIN_FILES))
    assert out.count("could not be remembered in") == 1 and str(pinned.ledger) in out
    assert "the next start hashes them again" in out
    assert fetch_pinned(pinned)[0] == (snap, 0)             # the next run: the same files, hashed again
    assert pinned.folder.read_bytes() == b"not a folder"


def test_setup_checks_a_pinned_model_then_runs_its_loader_offline_once(pinned, monkeypatch):
    runs = []

    def loader(cmd, **kw):
        runs.append(kw["env"])
        return subprocess.CompletedProcess(cmd, 0 if len(runs) == 1 else 1)

    monkeypatch.setattr(core.subprocess, "run", loader)
    args = core.argparse.Namespace(check=False)
    with contextlib.redirect_stdout(io.StringIO()):
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", ["x.py", "--download"], "~1 MB",
                             args)
    mark, detail = rows()["memory model"]
    assert mark == "OK" and f"org/model at {PIN_COMMIT[:12]}" in detail and "(4 downloaded)" in detail
    assert "its 4 files checked against their pinned SHA-256" in detail
    assert len(runs) == 1 and runs[0]["HF_HUB_OFFLINE"] == "1"           # the loader only loads the checked snapshot
    marker = json.loads((pinned.folder / "openamika-model.json").read_text("utf-8"))
    assert marker["model"] == "org/model" and marker["revision"] == PIN_COMMIT
    core.ROWS.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", ["x.py"], "~1 MB", args)
    assert len(runs) == 1 and rows()["memory model"][0] == "OK"         # a re-run checks the files, nothing more
    (pinned.folder / "openamika-model.json").unlink()
    with pytest.raises(core.SetupError, match="does not load"), contextlib.redirect_stdout(io.StringIO()):
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", ["x.py"], "~1 MB", args)
    assert not (pinned.folder / "openamika-model.json").exists()


@pytest.mark.parametrize("answer", ["other bytes", "no such file"])
def test_setup_says_what_to_do_when_a_mirror_does_not_serve_the_pinned_files(pinned, answer):
    if answer == "other bytes":
        pinned.instead["tokenizer.json"] = b"x" * len(PIN_FILES["tokenizer.json"])
    else:
        pinned.gone.add("tokenizer.json")
    with contextlib.redirect_stdout(io.StringIO()), pytest.raises(core.SetupError) as refused:
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", [], "~1 MB",
                             core.argparse.Namespace(check=False))
    text = str(refused.value)
    assert text.startswith("org/model could not be downloaded as pinned: ") and ".." not in text
    assert ("that file was not kept" in text) is (answer == "other bytes")
    assert f"HF_ENDPOINT names a mirror ({pinned.url}) that does not serve the pinned files" in text
    assert not (pinned.snap / "tokenizer.json").exists()


def test_check_names_a_pinned_model_that_is_not_there_and_downloads_nothing(pinned):
    with pytest.raises(core.SetupError, match="not downloaded yet, or not as pinned"):
        core.ensure_hf_model("memory model", Path("python"), pinned.folder, "org/model", [], "~1 MB",
                             core.argparse.Namespace(check=True))
    assert pinned.paths == [] and not pinned.snap.exists()


def test_the_shipped_pins_cover_both_default_models_and_every_file_their_loaders_read():
    pins = core.model_pins()
    assert set(pins) == {core.EMBED_MODEL_DEFAULT, core.vision_repo(core.VISION_MODEL_DEFAULT)}
    # what the loaders looked for in these commits and did not find (a Hugging Face cache notes each such name under
    # .no_exist/<commit>/): neither pinned nor one of the commit's other files, so it is removed when it turns up
    looked_for = {"BAAI/bge-m3": {"model.safetensors", "model.safetensors.index.json", "processor_config.json",
                                  "preprocessor_config.json", "video_preprocessor_config.json", "chat_template.jinja",
                                  "added_tokens.json", "adapter_config.json", "2_Normalize/config.json"},
                  "Qwen/Qwen3-VL-2B-Instruct": {"processor_config.json", "chat_template.jinja", "added_tokens.json",
                                                "special_tokens_map.json", "audio_tokenizer_config.json"}}
    for repo, (commit, files, unread) in pins.items():
        assert len(commit) == 40 and int(commit, 16) >= 0, repo
        assert "config.json" in files and all(len(sha) == 64 and size > 0 for size, sha in files.values()), repo
        assert not unread & set(files) and not looked_for[repo] & (unread | set(files)), repo
    # the commits' other files: never downloaded, never read, left in place when another program fetched them
    assert {"onnx/model.onnx_data", "colbert_linear.pt", "sparse_linear.pt", "imgs/bm25.jpg"} <= pins["BAAI/bge-m3"][2]
    assert pins["Qwen/Qwen3-VL-2B-Instruct"][2] == {".gitattributes", "README.md"}
    bge = pins["BAAI/bge-m3"][1]
    # what sentence-transformers reads: its module list and configs, the pooling module, the tokenizer, the weights
    assert set(bge) == {"modules.json", "config_sentence_transformers.json", "sentence_bert_config.json", "README.md",
                        "1_Pooling/config.json", "config.json", "pytorch_model.bin", "tokenizer.json",
                        "tokenizer_config.json", "sentencepiece.bpe.model", "special_tokens_map.json"}
    qwen = pins["Qwen/Qwen3-VL-2B-Instruct"][1]
    # what transformers reads for its processor and model (the model card and .gitattributes are never opened, and an
    # existing cache filled by from_pretrained does not have them)
    assert set(qwen) == {"chat_template.json", "config.json", "generation_config.json", "merges.txt",
                         "model.safetensors", "preprocessor_config.json", "tokenizer.json", "tokenizer_config.json",
                         "video_preprocessor_config.json", "vocab.json"}
    assert round(sum(s for s, _ in bge.values()) / 1e9, 1) == 2.3 and round(sum(s for s, _ in qwen.values()) / 1e9, 1) == 4.3


def test_a_damaged_pin_list_is_named(tmp_path):
    pins = tmp_path / "pins.json"
    for files in ({"config.json": [2, "ab"]}, {"../outside.json": [2, "ab" * 32]}, {}):
        pins.write_text(json.dumps({"models": {"org/model": {"revision": PIN_COMMIT, "files": files}}}), "utf-8")
        with pytest.raises(core.SetupError, match="40-character commit and a size and SHA-256"):
            core.model_pins(pins)
    good = {"config.json": [2, "ab" * 32]}
    for unread in (["config.json"], ["onnx/../../outside.json"]):          # pinned and unread at once; outside
        pins.write_text(json.dumps({"models": {"org/model": {"revision": PIN_COMMIT, "files": good,
                                                             "unread": unread}}}), "utf-8")
        with pytest.raises(core.SetupError, match=r"40-character commit .*\(" + unread[0].replace(".", r"\.")):
            core.model_pins(pins)
    pins.write_text(json.dumps({"models": {"org/model": {"revision": PIN_COMMIT, "files": good,
                                                         "unread": "README.md"}}}), "utf-8")
    with pytest.raises(core.SetupError, match="cannot be read .*not a list"):
        core.model_pins(pins)
    pins.write_text(json.dumps({"models": {"org/model": {"revision": "main", "files": {"a": [1, "ab" * 32]}}}}), "utf-8")
    with pytest.raises(core.SetupError, match="40-character commit"):
        core.model_pins(pins)
    pins.write_text("{", "utf-8")
    with pytest.raises(core.SetupError, match="cannot be read"):
        core.model_pins(pins)


def test_the_hub_cache_is_where_huggingface_hub_looks(tmp_path, monkeypatch):
    for var in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(var, raising=False)
    assert core.hub_cache() == Path(os.path.expanduser("~")) / ".cache" / "huggingface" / "hub"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert core.hub_cache() == tmp_path / "xdg" / "huggingface" / "hub"
    monkeypatch.setenv("HF_HOME", str(tmp_path / "home"))
    assert core.hub_cache() == tmp_path / "home" / "hub"
    monkeypatch.setenv("HUGGINGFACE_HUB_CACHE", str(tmp_path / "older"))
    assert core.hub_cache() == tmp_path / "older"
    monkeypatch.setenv("OA_TEST_PLACE", str(tmp_path / "newer"))
    monkeypatch.setenv("HF_HUB_CACHE", os.path.join("$OA_TEST_PLACE", "hub"))     # expanded, as huggingface_hub does
    assert core.hub_cache() == tmp_path / "newer" / "hub"


def test_the_hub_cache_agrees_with_huggingface_hub_where_it_is_installed(tmp_path):
    pytest.importorskip("huggingface_hub")
    base = {k: v for k, v in os.environ.items()
            if k not in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME")}
    for extra in ({}, {"XDG_CACHE_HOME": str(tmp_path / "xdg")}, {"HF_HOME": str(tmp_path / "home")},
                  {"HF_HOME": str(tmp_path / "home"), "HUGGINGFACE_HUB_CACHE": str(tmp_path / "older")},
                  {"HUGGINGFACE_HUB_CACHE": str(tmp_path / "older"), "HF_HUB_CACHE": str(tmp_path / "newer")}):
        p = subprocess.run([sys.executable, "-B", "-c", "import huggingface_hub.constants as c; print(c.HF_HUB_CACHE)"],
                           env={**base, **extra}, capture_output=True, text=True, timeout=120)
        mine = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import setup_core; "
                               "print(setup_core.hub_cache())", str(ROOT / "scripts")],
                              env={**base, **extra}, capture_output=True, text=True, timeout=120)
        assert Path(p.stdout.strip()) == Path(mine.stdout.strip()), (extra, p.stderr, mine.stderr)


def test_the_saved_token_is_looked_for_where_hf_auth_login_keeps_it(tmp_path, monkeypatch):
    """With XDG_CACHE_HOME set (and no HF_HOME), `hf auth login` keeps the token in $XDG_CACHE_HOME/huggingface: both
    setups read it there, and a token pasted into the core setup is saved there."""
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_HUB_DISABLE_IMPLICIT_TOKEN", "HF_TOKEN_PATH", "HF_HOME",
                "XDG_CACHE_HOME"):
        monkeypatch.delenv(var, raising=False)
    assert core.hf_token_file() == Path(os.path.expanduser("~")) / ".cache" / "huggingface" / "token"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    saved = tmp_path / "xdg" / "huggingface" / "token"
    assert core.hf_token_file() == saved and core.base.hf_token(None) == (None, "")
    saved.parent.mkdir(parents=True)
    saved.write_text("hf_saved_under_xdg\n", "utf-8")
    assert core.base.hf_token(None) == ("hf_saved_under_xdg", "`hf auth login`")
    assert core.hf_token_file().parent == core.hub_cache().parent                # one home for the token and the models
    monkeypatch.setenv("HF_HOME", str(tmp_path / "home"))                        # HF_HOME comes before XDG_CACHE_HOME
    assert core.hf_token_file() == tmp_path / "home" / "token" and core.base.hf_token(None) == (None, "")
    monkeypatch.setenv("HF_TOKEN_PATH", str(saved))                              # and HF_TOKEN_PATH before both
    assert core.hf_token_file() == saved and core.base.hf_token(None)[0] == "hf_saved_under_xdg"


def test_the_token_file_agrees_with_huggingface_hub_where_it_is_installed(tmp_path):
    pytest.importorskip("huggingface_hub")
    base = {k: v for k, v in os.environ.items() if k not in ("HF_TOKEN_PATH", "HF_HOME", "XDG_CACHE_HOME")}
    for extra in ({}, {"XDG_CACHE_HOME": str(tmp_path / "xdg")}, {"HF_HOME": str(tmp_path / "home")},
                  {"XDG_CACHE_HOME": str(tmp_path / "xdg"), "HF_HOME": str(tmp_path / "home")},
                  {"HF_HOME": str(tmp_path / "home"), "HF_TOKEN_PATH": str(tmp_path / "elsewhere" / "token")}):
        p = subprocess.run([sys.executable, "-B", "-c", "import huggingface_hub.constants as c; print(c.HF_TOKEN_PATH)"],
                           env={**base, **extra}, capture_output=True, text=True, timeout=120)
        mine = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import setup_core; "
                               "print(setup_core.hf_token_file())", str(ROOT / "scripts")],
                              env={**base, **extra}, capture_output=True, text=True, timeout=120)
        assert Path(p.stdout.strip()) == Path(mine.stdout.strip()), (extra, p.stderr, mine.stderr)


def test_progress_lines_show_speed_and_what_is_left():
    line = core.base.progress_line("model.safetensors", 1_000_000_000, 4_000_000_000, 10e6)
    assert "1,000 / 4,000 MB (25%)" in line and "10.0 MB/s" in line and "3.0 GB left" in line and "about 5 min" in line
    assert "50 KB/s" in core.base.progress_line("x", 1, 10_000_000, 50e3)
    assert core.base.progress_line("x", 5_000_000, 0, 2e6) == "x: 5 MB so far, 2.0 MB/s"
