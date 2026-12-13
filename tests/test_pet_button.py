"""The Use page's "Desktop pet" button: speech/pet_window.py (who may ask, which Python, the two Windows events, open /
close / install), speech/api.py's /api/pet routes and the socket's "she is in her window" answer, pet.py's side of the
hand-over, and what ships with it.

Offline and windowless: no pywebview, no WebView2, no server. Her window's process is played by a small stub script
that makes (or does not make) the two named events with pet.py's own helpers.
"""
import ast
import asyncio
import copy
import ctypes
import errno
import importlib.util
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
LINUX = sys.platform == "linux"
SUPPORTED = WINDOWS or LINUX
ME = str(Path(sys.executable))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pet = _load("openamika_pet_for_button", ROOT / "pet.py")
pw = _load("openamika_pet_window", ROOT / "speech" / "pet_window.py")
WHEELS_REASON = pw.wheels_reason        # the real one: InstallCase stands in for it on Linux


def fresh_name():
    """An IPC handle name of this test's own: never the real window's."""
    prefix = r"Local\OpenAmika-pet-test-" if WINDOWS else "openamika-pet-test-"
    return prefix + uuid.uuid4().hex[:16]


def private_runtime(test, parent=None):
    """Linux: an XDG_RUNTIME_DIR of the test's own (mkdtemp makes it 0700), so its sockets never meet a real window's
    and its stub windows (started with this environment) use the same folder. Returns it (None elsewhere)."""
    if not LINUX:
        return None
    folder = tempfile.mkdtemp(prefix="pet-run-", dir=parent)
    test.addCleanup(shutil.rmtree, folder, True)
    patcher = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": folder})
    patcher.start()
    test.addCleanup(patcher.stop)
    return Path(folder)


class WhoMayAskTests(unittest.TestCase):
    def test_this_pc_itself(self):
        for client, host in (("127.0.0.1", "localhost:53000"), ("127.0.0.1", "127.0.0.1:53000"),
                             ("::1", "[::1]:53000"), ("::ffff:127.0.0.1", "localhost:53000"),
                             ("127.0.0.1", "LOCALHOST:53010"), ("::1%lo", "localhost")):
            self.assertTrue(pw.is_local(client, {"host": host}), (client, host))

    def test_not_another_device(self):
        self.assertFalse(pw.is_local("192.168.1.20", {"host": "192.168.1.5:53000"}))
        self.assertFalse(pw.is_local("100.101.102.103", {"host": "localhost:53000"}))     # a made-up Host does not help
        self.assertFalse(pw.is_local("fe80::1%eth0", {"host": "localhost:53000"}))
        for client in (None, "", "testclient", "localhost"):
            self.assertFalse(pw.is_local(client, {"host": "localhost:53000"}), client)

    def test_not_through_a_tunnel_or_a_proxy(self):
        # Tailscale Serve, a tunnel and a reverse proxy all arrive from 127.0.0.1: the header gives them away
        for header in pw.FORWARDED:
            self.assertFalse(pw.is_local("127.0.0.1", {"host": "localhost:53000", header: "100.64.0.2"}), header)
        self.assertIn("x-forwarded-for", pw.FORWARDED)
        self.assertIn("tailscale-user-login", pw.FORWARDED)

    def test_not_a_web_page_that_points_its_own_name_at_this_pc(self):
        for host in ("other.example:53000", "localhost.other.example", "pc.tail1234.ts.net", "", "[not-a-host"):
            self.assertFalse(pw.is_local("127.0.0.1", {"host": host}), host)
        self.assertFalse(pw.is_local("127.0.0.1", {}))


class WhichPythonTests(unittest.TestCase):
    def setUp(self):
        pw.forget_pywebview()
        self.addCleanup(pw.forget_pywebview)

    def test_the_launcher_names_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            named = str(Path(tmp) / "brain-env" / "python.exe")
            (Path(tmp) / "settings.json").write_text(json.dumps({"brain_python": "other/python.exe"}), "utf-8")
            self.assertEqual(pw.pet_python({"AMIKA_PET_PYTHON": named}, root=tmp), Path(named))

    def test_without_the_launcher_settings_then_the_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            default = (root / "envs" / "brain" / "Scripts" / "python.exe" if WINDOWS
                       else root / "envs" / "brain" / "bin" / "python")
            self.assertEqual(pw.pet_python({}, root=root), default)                    # no settings.json
            (root / "settings.json").write_text("\ufeff" + json.dumps({"brain_python": "py311/python.exe"}), "utf-8")
            self.assertEqual(pw.pet_python({}, root=root), root / "py311" / "python.exe")   # a BOM, as Notepad saves
            absolute = str(root / "elsewhere" / "python.exe")
            (root / "settings.json").write_text(json.dumps({"brain_python": absolute}), "utf-8")
            self.assertEqual(pw.pet_python({}, root=root), Path(absolute))
            for broken in ("{not json", "[]", json.dumps({"brain_python": ""}), json.dumps({"brain_python": None})):
                (root / "settings.json").write_text(broken, "utf-8")
                self.assertEqual(pw.pet_python({"AMIKA_PET_PYTHON": "  "}, root=root), default, broken)
            # Explicit cross-platform fallback check (swap module's os binding so pathlib.Path stays native)
            (root / "settings.json").unlink()
            with mock.patch.object(pw, "os", SimpleNamespace(name="nt", environ=os.environ, path=os.path)):
                self.assertEqual(pw.pet_python({}, root=root), root / "envs" / "brain" / "Scripts" / "python.exe")
            with mock.patch.object(pw, "os", SimpleNamespace(name="posix", environ=os.environ, path=os.path)):
                self.assertEqual(pw.pet_python({}, root=root), root / "envs" / "brain" / "bin" / "python")

    def test_supported_platform_and_graphical_session(self):
        with mock.patch.object(pw, "os", SimpleNamespace(name="nt", environ={})):
            self.assertTrue(pw.supported({}))
        with mock.patch.object(pw, "os", SimpleNamespace(name="posix", environ={})), \
                mock.patch.object(pw.sys, "platform", "linux"):
            self.assertTrue(pw.supported({"DISPLAY": ":0"}))
            self.assertTrue(pw.supported({"WAYLAND_DISPLAY": "wayland-1"}))
            self.assertTrue(pw.supported({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1"}))
            self.assertFalse(pw.supported({}))
            self.assertFalse(pw.supported({"DISPLAY": "", "WAYLAND_DISPLAY": ""}))
        with mock.patch.object(pw, "os", SimpleNamespace(name="posix", environ={})), \
                mock.patch.object(pw.sys, "platform", "darwin"):
            self.assertFalse(pw.supported({"DISPLAY": ":0"}))

    def test_has_pywebview_uses_platform_check_script(self):
        asked = []

        def run(command, **kwargs):
            asked.append(command)
            return SimpleNamespace(returncode=0)

        with mock.patch.object(pw.subprocess, "run", run):
            with mock.patch.object(pw.sys, "platform", "linux"):
                self.assertTrue(pw.has_pywebview("/bin/py-linux", fresh=True))
            with mock.patch.object(pw.sys, "platform", "win32"):
                self.assertTrue(pw.has_pywebview("py-win.exe", fresh=True))
        self.assertEqual(asked[0][2], pw.CHECK_LINUX)
        self.assertIn("QtWebEngineWidgets", asked[0][2])
        self.assertEqual(asked[1][2], pw.CHECK)

    def test_the_launcher_passes_its_own_python(self):
        launch = (ROOT / "launch.py").read_text("utf-8")
        self.assertIn("AMIKA_PET_PYTHON=sys.executable", launch)

    def test_a_yes_is_kept_and_a_no_is_asked_again(self):
        answers, asked = [3, 0], []

        def run(command, **kwargs):
            asked.append(command)
            return SimpleNamespace(returncode=answers.pop(0))

        with mock.patch.object(pw.subprocess, "run", run):
            self.assertFalse(pw.has_pywebview("py.exe"))
            self.assertFalse(pw.has_pywebview("py.exe"))                 # a fresh no is not asked again at once
            self.assertEqual(len(asked), 1)
            self.assertEqual(asked[0][:2], ["py.exe", "-c"])
            self.assertIn('find_spec("webview")', asked[0][2])
            self.assertTrue(pw.has_pywebview("py.exe", fresh=True))      # after the install
            self.assertTrue(pw.has_pywebview("py.exe"))
            self.assertEqual(len(asked), 2)
            answers.append(0)
            pw._installed["old.exe"] = (False, time.monotonic() - pw.RECHECK_S - 1)
            self.assertTrue(pw.has_pywebview("old.exe"))                 # an old no is asked again
            answers.append(3)
            pw.forget_pywebview("py.exe")                                # her window said it is missing after all
            self.assertFalse(pw.has_pywebview("py.exe"))
            self.assertEqual(len(asked), 4)

    def test_a_python_that_does_not_run_has_none(self):
        def run(command, **kwargs):
            raise FileNotFoundError(command[0])

        with mock.patch.object(pw.subprocess, "run", run):
            self.assertFalse(pw.has_pywebview("missing.exe"))


class NameTests(unittest.TestCase):
    def test_the_page_side_and_her_window_use_one_name(self):
        self.assertEqual(pw.event_name(), pet.instance_name())
        self.assertEqual(pw.READY, pet.READY)
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            self.assertEqual(pw.event_name(one), pet.instance_name(one))
            self.assertNotEqual(pw.event_name(one), pw.event_name(two))      # two installs: two windows
            expected_re = r"^Local\\OpenAmika-pet-[0-9a-f]{16}$" if WINDOWS else r"^openamika-pet-[0-9a-f]{16}$"
            self.assertRegex(pw.event_name(one), expected_re)
            nt_os = SimpleNamespace(name="nt", path=os.path)
            posix_os = SimpleNamespace(name="posix", path=os.path)
            with mock.patch.object(pw, "os", nt_os), mock.patch.object(pet, "os", nt_os):
                self.assertEqual(pw.event_name(one), pet.instance_name(one))
                self.assertRegex(pw.event_name(one), r"^Local\\OpenAmika-pet-[0-9a-f]{16}$")
            with mock.patch.object(pw, "os", posix_os), mock.patch.object(pet, "os", posix_os):
                self.assertEqual(pw.event_name(one), pet.instance_name(one))
                self.assertRegex(pw.event_name(one), r"^openamika-pet-[0-9a-f]{16}$")
            if WINDOWS:                                                      # C:\OpenAmika and c:\openamika are one
                self.assertEqual(pw.event_name(one.upper()), pw.event_name(one.lower()))

    def test_the_page_side_and_her_window_use_one_folder_on_linux(self):
        runtime = tempfile.gettempdir()                                  # an absolute path on any system
        with tempfile.TemporaryDirectory() as one:
            for env, expected in (({"XDG_RUNTIME_DIR": runtime}, Path(runtime) / "openamika"),
                                  ({}, Path(one) / "logs" / "pet-window" / "ipc"),
                                  ({"XDG_RUNTIME_DIR": ""}, Path(one) / "logs" / "pet-window" / "ipc"),
                                  ({"XDG_RUNTIME_DIR": "relative/run"}, Path(one) / "logs" / "pet-window" / "ipc")):
                self.assertEqual(pw.ipc_folder(one, env), expected, env)
                self.assertEqual(pet.ipc_folder(one, env), expected, env)
        self.assertEqual(pw.SUN_PATH_MAX, pet.SUN_PATH_MAX)

    def test_no_state_in_the_address(self):
        # what the page had on travels through PetApi.handover(), never in the address of her window's page
        self.assertEqual(pet.pet_url("http://localhost:53000"), "http://localhost:53000/use?pet=1")


class HandoverTests(unittest.TestCase):
    def test_audio_selection_waits_for_confirmation(self):
        ready = []
        audio = {"mic": "USB microphone", "speaker": "Headphones"}
        api = pet.PetApi("http://localhost:53000", power=True, audio=audio, on_ready=lambda: ready.append(1))
        self.assertEqual(api.handover(), {"power": True, "mic": False, "audio": audio})
        self.assertEqual(api.handover(), {"power": False, "mic": False})
        self.assertEqual(ready, [])
        api.handover_done()
        api.handover_done()
        self.assertEqual(ready, [1])

    def test_voice_output_choice_survives_handover_and_page_reload(self):
        for voice_output in (False, True):
            api = pet.PetApi("http://localhost:53000", power=True, voice_output=voice_output)
            self.assertEqual(api.handover(), {"power": True, "mic": False, "voice_output": voice_output})
            self.assertEqual(api.handover(), {"power": False, "mic": False, "voice_output": voice_output})

    def test_audio_failure_closes_without_reporting_ready(self):
        ready = []
        api = pet.PetApi("http://localhost:53000", audio={"mic": "Missing mic", "speaker": ""}, on_ready=lambda: ready.append(1))
        api._window = mock.Mock()
        api.handover()
        with mock.patch.object(sys, "stderr", new=mock.Mock()):
            api.handover_done("The selected microphone is unavailable.")
        api._window.destroy.assert_called_once()
        self.assertEqual(ready, [])

    def test_her_page_takes_it_over_once(self):
        ready = []
        api = pet.PetApi("http://localhost:53000", power=True, mic=True, on_ready=lambda: ready.append(1))
        self.assertEqual(api.handover(), {"power": True, "mic": True})
        self.assertEqual(api.handover(), {"power": False, "mic": False})     # a reload of her page starts nothing
        self.assertEqual(ready, [1])

    def test_a_window_opened_by_hand_hands_nothing_over(self):
        self.assertEqual(pet.PetApi("http://localhost:53000").handover(), {"power": False, "mic": False})
        only_power = pet.PetApi("http://localhost:53000", power=True)
        self.assertEqual(only_power.handover(), {"power": True, "mic": False})

    def test_a_failing_ready_signal_does_not_cost_her_the_session(self):
        def broken():
            raise OSError("no event today")

        api = pet.PetApi("http://localhost:53000", power=True, on_ready=broken)
        with mock.patch.object(sys, "stderr", new=mock.Mock()):
            self.assertEqual(api.handover(), {"power": True, "mic": False})


class OtherSystemsTests(unittest.TestCase):
    def test_unsupported_systems_and_headless_linux_are_harmless(self):
        posix_os = SimpleNamespace(name="posix", path=os.path, environ={})
        with mock.patch.object(pw, "os", posix_os), mock.patch.object(pw.sys, "platform", "darwin"):
            self.assertFalse(pw.supported())
            self.assertFalse(pw.running("anything"))
            self.assertEqual(pw.start("http://localhost:53000")["code"], "unsupported")
            self.assertEqual(pw.install()["code"], "unsupported")
            self.assertEqual(pw.close(), {"ok": True, "was_running": False})

        with mock.patch.object(pw, "os", posix_os), mock.patch.object(pw.sys, "platform", "linux"):
            self.assertFalse(pw.supported())
            start_res = pw.start("http://localhost:53000")
            self.assertEqual(start_res["code"], "unsupported")
            self.assertIn("DISPLAY", start_res["reason"])
            self.assertEqual(pw.install()["code"], "unsupported")


@unittest.skipUnless(SUPPORTED, "her desktop window is Windows and Linux only")
class EventTests(unittest.TestCase):
    def setUp(self):
        self.runtime = private_runtime(self)
        self.name, self.handles = fresh_name(), []
        self.addCleanup(lambda: pet.release(self.handles))

    def claim(self):
        handle, already = pet.claim_instance(self.name)
        self.handles.append(handle)
        return handle, already

    def test_open_means_the_event_exists(self):
        self.assertFalse(pw.running(self.name))
        handle, already = self.claim()
        self.assertTrue(handle)
        self.assertFalse(already)
        self.assertTrue(pw.running(self.name))
        self.assertFalse(pw.running(self.name + pw.READY))               # her page has not asked yet
        self.handles.append(pet.page_alive(self.name))
        self.assertTrue(pw.running(self.name + pw.READY))
        self.assertEqual(pet.claim_instance(self.name), (None, True))    # a second window leaves
        pet.release(self.handles)
        del self.handles[:]
        self.assertFalse(pw.running(self.name))                          # nothing stale after she has gone
        self.assertFalse(pw.running(self.name + pw.READY))

    def test_nothing_to_close(self):
        self.assertEqual(pw.close(self.name), {"ok": True, "was_running": False})

    def test_bring_her_back_closes_her_window(self):
        handle, _ = self.claim()
        destroyed = threading.Event()

        class Window:
            def destroy(window):                 # pywebview: webview.start() returns, main() drops the events
                pet.release(self.handles)
                del self.handles[:]
                destroyed.set()

        pet.close_when(Window(), handle)
        self.assertEqual(pw.close(self.name, wait=10), {"ok": True, "was_running": True})
        self.assertTrue(destroyed.wait(5))
        self.assertFalse(pw.running(self.name))

    def test_a_window_that_stays_is_reported(self):
        self.claim()                                                     # nobody listens to "close now"
        answer = pw.close(self.name, wait=0.3)
        self.assertFalse(answer["ok"])
        self.assertIn("did not close", answer["reason"])
        self.assertTrue(pw.running(self.name))

    def test_she_goes_with_the_server_that_opened_her(self):
        handle, _ = self.claim()
        destroyed = threading.Event()
        server = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(server.kill)
        pet.close_when(SimpleNamespace(destroy=destroyed.set), handle, server.pid)
        self.assertFalse(destroyed.wait(0.3))                            # the server lives: so does her window
        server.stdin.close()                                             # the server stops
        server.wait(20)
        self.assertTrue(destroyed.wait(10))

    def test_a_window_that_closes_by_itself_is_not_closed_twice(self):
        handle, _ = self.claim()
        destroyed, closing = threading.Event(), threading.Event()
        pet.close_when(SimpleNamespace(destroy=destroyed.set), handle, None, closing)
        time.sleep(0.2)                                                  # the watcher is waiting by now
        closing.set()                                                    # her own ✕: main() says so, then lets go
        pet.release(self.handles)
        del self.handles[:]
        for thread in threading.enumerate():
            if thread.name == "pet-close":
                thread.join(10)
        self.assertFalse(destroyed.is_set())

    @unittest.skipUnless(LINUX, "Linux Unix socket probes")
    def test_linux_socket_ignores_non_close_probes(self):
        handle, _ = self.claim()
        destroyed = threading.Event()

        class Window:
            def destroy(window):
                pet.release(self.handles)
                del self.handles[:]
                destroyed.set()

        pet.close_when(Window(), handle)
        # Running probes connect and disconnect without sending b"close": must NOT trigger shutdown
        for _ in range(3):
            self.assertTrue(pw.running(self.name))
        self.assertFalse(destroyed.wait(0.3))
        # Sending b"close" through pw.close() triggers shutdown and releases the socket
        self.assertEqual(pw.close(self.name, wait=10), {"ok": True, "was_running": True})
        self.assertTrue(destroyed.wait(5))
        self.assertFalse(pw.running(self.name))


@unittest.skipUnless(LINUX, "Linux Unix sockets, file modes and SO_PEERCRED")
class LinuxSocketTests(unittest.TestCase):
    """Her window's sockets on Linux: a 0700 folder of her user, a socket file that a crash leaves behind, a close
    from another user, a folder that is not hers, a path longer than a socket address holds."""

    def setUp(self):
        self.runtime = private_runtime(self)
        self.folder = self.runtime / "openamika"
        self.name, self.handles = fresh_name(), []
        self.addCleanup(lambda: pet.release(self.handles))

    def claim(self):
        handle, already = pet.claim_instance(self.name)
        self.handles.append(handle)
        return handle, already

    def test_her_sockets_are_files_in_a_folder_of_her_user_alone(self):
        handle, already = self.claim()
        self.assertTrue(handle and not already)
        info = os.lstat(self.folder)
        self.assertEqual((oct(info.st_mode & 0o777), info.st_uid), ("0o700", os.getuid()))
        sock = self.folder / (self.name + ".sock")
        self.assertTrue(sock.is_socket())
        self.handles.append(pet.page_alive(self.name))
        self.assertTrue((self.folder / (self.name + pw.READY + ".sock")).is_socket())
        with open("/proc/net/unix", encoding="utf-8") as table:                        # no abstract name any more
            self.assertNotIn("@" + self.name, table.read())
        pet.release(self.handles)
        del self.handles[:]
        self.assertFalse(sock.exists())
        self.assertFalse((self.folder / (self.name + pw.READY + ".sock")).exists())
        self.assertEqual(pet.page_alive(self.name), None)                              # not hers to say any more

    def test_a_folder_left_open_is_closed_and_one_that_is_not_hers_is_not_used(self):
        self.folder.mkdir(mode=0o755)
        os.chmod(self.folder, 0o755)
        handle, _ = self.claim()
        self.assertTrue(handle)
        self.assertEqual(oct(os.lstat(self.folder).st_mode & 0o777), "0o700")         # hers: closed again
        pet.release(self.handles)
        del self.handles[:]
        shutil.rmtree(self.folder)
        elsewhere = Path(tempfile.mkdtemp(prefix="pet-elsewhere-"))
        self.addCleanup(shutil.rmtree, elsewhere, True)
        self.folder.symlink_to(elsewhere, target_is_directory=True)                     # a link: not used
        with mock.patch.object(sys, "stderr", new=mock.Mock()):
            self.assertEqual(self.claim(), (None, False))                              # she opens without it
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertFalse(pw.running(self.name))
        self.assertEqual(pw.close(self.name), {"ok": True, "was_running": False})

    def test_a_window_that_crashed_leaves_a_file_that_reads_as_closed(self):
        self.folder.mkdir(mode=0o700)
        left = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        left.bind(str(self.folder / (self.name + ".sock")))                           # bound, then the process died:
        left.listen(1)
        left.close()                                                                   # the file stays, nobody listens
        ready = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ready.bind(str(self.folder / (self.name + pw.READY + ".sock")))
        ready.close()
        self.assertFalse(pw.running(self.name))                                        # ECONNREFUSED: not open
        self.assertFalse(pw.running(self.name + pw.READY))
        self.assertEqual(pw.close(self.name), {"ok": True, "was_running": False})
        handle, already = self.claim()                                                 # the next window replaces it
        self.assertTrue(handle and not already)
        self.assertTrue(pw.running(self.name))
        self.assertFalse(pw.running(self.name + pw.READY))                             # the old "ready" is gone

    def test_a_second_window_finds_the_first_through_its_lock(self):
        self.claim()
        code = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('p', sys.argv[1]); "
                "p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p); "
                "print(p.claim_instance(sys.argv[2]))")
        done = subprocess.run([sys.executable, "-c", code, str(ROOT / "pet.py"), self.name], capture_output=True,
                              text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), "(None, True)", done.stderr)

    def test_a_close_from_another_user_is_not_heard(self):
        handle, _ = self.claim()
        destroyed = threading.Event()
        with mock.patch.object(pet, "_peer_uid", lambda conn: os.getuid() + 1):     # as root or someone else sees it
            pet.close_when(SimpleNamespace(destroy=destroyed.set), handle)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
                other.connect(str(self.folder / (self.name + ".sock")))
                other.sendall(b"close")
            self.assertFalse(destroyed.wait(1.0))
        self.assertTrue(pw.running(self.name))

    def test_her_window_answers_through_a_path_longer_than_a_socket_address(self):
        deep = Path(tempfile.mkdtemp(prefix="pet-deep-"))
        self.addCleanup(shutil.rmtree, deep, True)
        runtime = deep / ("x" * 60) / ("y" * 60)
        runtime.mkdir(parents=True, mode=0o700)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
            path = pet.ipc_folder() / (self.name + ".sock")
            self.assertGreater(len(os.fsencode(str(path))), pet.SUN_PATH_MAX)
            handle, _ = self.claim()
            self.assertTrue(path.is_socket())
            destroyed = threading.Event()

            class Window:
                def destroy(window):
                    pet.release(self.handles)
                    del self.handles[:]
                    destroyed.set()

            pet.close_when(Window(), handle)
            self.assertTrue(pw.running(self.name))
            self.assertEqual(pw.close(self.name, wait=10), {"ok": True, "was_running": True})
            self.assertTrue(destroyed.wait(5))
            self.assertFalse(path.exists())


class KnockTests(unittest.TestCase):
    """speech/pet_window.py's Linux answers, with a stand-in socket module (runs on any system): only "no socket file"
    and "connection refused" mean her window is not there; a listener of another user is not hers."""

    def knock(self, error=None, uid=1000, private=True):
        class Sock:
            closed = False

            def settimeout(self, value):
                pass

            def connect(self, address):
                if error is not None:
                    raise error

            def getsockopt(self, *args):
                return struct.pack("3i", 4242, uid, uid)

            def sendall(self, data):
                sent.append(data)

            def close(self):
                Sock.closed = True

        sent = []
        fake_socket = SimpleNamespace(socket=lambda *a: Sock(), AF_UNIX=1, SOCK_STREAM=1, SOL_SOCKET=1, SO_PEERCRED=17)
        fake_os = SimpleNamespace(name="posix", environ={"XDG_RUNTIME_DIR": "/run/user/1000"}, path=os.path,
                                  getuid=lambda: 1000, fsencode=os.fsencode)
        patches = (mock.patch.object(pw, "socket", fake_socket), mock.patch.object(pw, "os", fake_os),
                   mock.patch.object(pw.sys, "platform", "linux"),
                   mock.patch.object(pw, "_private", lambda folder: private))
        return patches, sent

    def answers(self, error=None, uid=1000, private=True):
        patches, sent = self.knock(error, uid, private)
        with patches[0], patches[1], patches[2], patches[3]:
            verdict, sock = pw._knock("openamika-pet-test", 0.2)
            return verdict, sock is not None, pw.running("openamika-pet-test")

    def test_what_each_answer_means(self):
        self.assertEqual(self.answers(), ("open", True, True))
        for code in (errno.ENOENT, errno.ECONNREFUSED):
            self.assertEqual(self.answers(OSError(code, os.strerror(code))), ("gone", False, False), code)
        for error in (TimeoutError("timed out"), OSError(errno.EACCES, "denied"), OSError(errno.EAGAIN, "busy")):
            self.assertEqual(self.answers(error), ("unknown", False, True), error)              # something is there
        self.assertEqual(self.answers(uid=0), ("gone", False, False))                         # root's, not hers
        self.assertEqual(self.answers(private=False), ("gone", False, False))                 # pet.py never uses it

    def test_close_asks_only_what_answers_and_reports_what_stays(self):
        patches, sent = self.knock(TimeoutError("timed out"))
        with patches[0], patches[1], patches[2], patches[3]:
            pw._child = None
            answer = pw.close("openamika-pet-test", wait=0.2)                   # no answer: not reported as gone
        self.assertFalse(answer["ok"])
        self.assertIn("did not close", answer["reason"])
        self.assertEqual(sent, [])
        patches, sent = self.knock(OSError(errno.ECONNREFUSED, "refused"))
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertEqual(pw.close("openamika-pet-test"), {"ok": True, "was_running": False})
        self.assertEqual(sent, [])


STUB = r'''
import importlib.util, json, os, signal, subprocess, sys, time

spec = importlib.util.spec_from_file_location("pet_for_stub", os.environ["PET_STUB_PET"])
pet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pet)
mode, name = os.environ["PET_STUB_MODE"], os.environ["PET_STUB_EVENT"]
unsandboxed = os.environ.get("QTWEBENGINE_DISABLE_SANDBOX")
record = {"argv": sys.argv[1:], "pid": os.getpid(), "audio": os.environ.get("AMIKA_PET_AUDIO"),
          "no_sandbox": unsandboxed}
# what Chromium prints when it stops at its start for want of a sandbox it can use (Qt WebEngine's build of it)
FATAL = ("[7:7:1213/083720.818519:FATAL:../../../qtwebengine/src/3rdparty/chromium/content/browser/zygote_host/"
         "zygote_host_impl_linux.cc:128] No usable sandbox! If you are running on Ubuntu 23.10+ or another Linux "
         "distro that has disabled unprivileged user namespaces with AppArmor, see https://chromium.googlesource.com/"
         "chromium/src/+/main/docs/security/apparmor-userns-restrictions.md.")
if mode == "sandbox_always" or (mode == "sandbox" and not unsandboxed):
    print(FATAL, flush=True)
    sys.exit(133)                                # as a shell names a process that SIGTRAP ended
if mode == "sandbox_hang" and not unsandboxed:   # the window exists, and its page never comes
    held, _ = pet.claim_instance(name)
    print(FATAL, flush=True)
    time.sleep(60)
grandchild = None
if mode in ("never_group", "deaf_group"):
    ignore = mode == "deaf_group"
    if ignore and os.name != "nt":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child_code = (
        "import signal, time; "
        + ("signal.signal(signal.SIGTERM, signal.SIG_IGN); " if ignore else "")
        + "time.sleep(60)"
    )
    grandchild = subprocess.Popen([sys.executable, "-c", child_code])
    record["grandchild_pid"] = grandchild.pid
with open(os.environ["PET_STUB_SEEN"], "w", encoding="utf-8") as out:
    json.dump(record, out)
if mode == "missing":
    print("Her desktop pet needs pywebview.")
    sys.exit(2)
if mode == "gone":
    sys.exit(0)
if mode == "crash":
    raise RuntimeError("no window today")
if mode in ("never", "never_group"):
    time.sleep(60)
    sys.exit(0)
held, already = pet.claim_instance(name)
for _ in range(50 if mode == "sandbox_hang" else 0):     # the stopped first start lets go of it a moment later
    if not already:
        break
    time.sleep(0.1)
    held, already = pet.claim_instance(name)
if already:
    print("Her desktop pet window is already open.")
    sys.exit(0)
ready = None if mode == "slow" else pet.page_alive(name)
if mode in ("deaf", "deaf_group"):
    time.sleep(60)                               # does not listen to "close now"
elif os.name == "nt":
    from ctypes import wintypes
    pet._kernel32().WaitForMultipleObjects(1, (wintypes.HANDLE * 1)(held), False, 60000)
else:
    held.settimeout(0.25)
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        try:
            conn, _ = held.accept()
        except TimeoutError:
            continue
        except OSError:
            break
        data = b""
        try:
            conn.settimeout(0.2)
            data = conn.recv(64)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
        if b"close" in data:
            break
pet.release([held, ready])
'''


@unittest.skipUnless(SUPPORTED, "her desktop window is Windows and Linux only")
class StartTests(unittest.TestCase):
    """pet_window.start() and close() against a stub of her window (this Python, no pywebview)."""

    def setUp(self):
        private_runtime(self)
        folder = tempfile.TemporaryDirectory(prefix="pet-button-", ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.stub, self.seen_path, self.log = self.tmp / "stub.py", self.tmp / "seen.json", self.tmp / "pet.log"
        self.stub.write_text(STUB, "utf-8")
        self.name = fresh_name()
        pw.forget_pywebview()
        pw._installed[ME] = (True, time.monotonic())
        pw._child = None
        self.addCleanup(self.clean)

    def clean(self):
        child, pw._child = pw._child, None
        if child is not None and child.poll() is None:
            pw._kill_tree(child.pid, child)
            child.wait(20)
        pw.forget_pywebview()

    def start(self, mode, wait=30.0, **options):
        env = {"PET_STUB_MODE": mode, "PET_STUB_EVENT": self.name, "PET_STUB_SEEN": str(self.seen_path),
               "PET_STUB_PET": str(ROOT / "pet.py"), "PYTHONDONTWRITEBYTECODE": "1"}
        if LINUX:
            env["DISPLAY"] = os.environ.get("DISPLAY") or ":99"
        with mock.patch.dict(os.environ, env):
            return pw.start("http://localhost:53000", python=ME, script=self.stub, name=self.name, wait=wait,
                            log=self.log, **options)

    def seen(self):
        return json.loads(self.seen_path.read_text("utf-8"))

    def test_she_opens_takes_over_and_comes_back(self):
        self.assertEqual(self.start("opens", power=True, mic=True), {"ok": True})
        self.assertEqual(self.seen()["argv"], ["--url", "http://localhost:53000", "--close-with", str(os.getpid()),
                                               "--power", "--mic"])
        self.assertTrue(pw.running(self.name))
        self.assertEqual(self.start("opens"), {"ok": True, "already": True})          # one window, never two
        self.assertEqual(pw.close(self.name, wait=20), {"ok": True, "was_running": True})
        self.assertFalse(pw.running(self.name))
        self.assertIsNone(pw._child)
        self.assertIn("the Use page's Desktop pet button", self.log.read_text("utf-8"))

    def test_nothing_is_handed_over_unless_it_was_on(self):
        self.assertEqual(self.start("opens"), {"ok": True})
        self.assertEqual(self.seen()["argv"], ["--url", "http://localhost:53000", "--close-with", str(os.getpid())])
        self.assertTrue(pw.close(self.name, wait=20)["ok"])

    def test_voice_output_choice_reaches_the_child(self):
        for voice_output, flag in ((False, "--no-voice-output"), (True, "--voice-output")):
            self.assertEqual(self.start("opens", voice_output=voice_output), {"ok": True})
            self.assertIn(flag, self.seen()["argv"])
            self.assertTrue(pw.close(self.name, wait=20)["ok"])

    def test_audio_labels_cross_to_the_child_without_entering_its_address_or_log(self):
        audio = {"mic": "マイク USB", "speaker": "Headphones"}
        self.assertEqual(self.start("opens", audio=audio), {"ok": True})
        self.assertEqual(json.loads(self.seen()["audio"]), audio)
        self.assertNotIn("Headphones", " ".join(self.seen()["argv"]))
        self.assertNotIn("Headphones", self.log.read_text("utf-8"))
        self.assertTrue(pw.close(self.name, wait=20)["ok"])

    def test_unconfirmed_audio_does_not_count_as_success(self):
        result = self.start("slow", audio={"mic": "", "speaker": ""}, wait=1.0)
        self.assertFalse(result["ok"])
        self.assertFalse(pw.running(self.name))

    def test_a_window_that_does_not_listen_is_stopped(self):
        self.assertEqual(self.start("deaf"), {"ok": True})
        child = pw._child
        self.assertEqual(pw.close(self.name, wait=0.5), {"ok": True, "was_running": True})
        self.assertIsNotNone(child.wait(20))                                          # her window's process has gone
        self.assertFalse(pw.running(self.name))

    def test_a_slow_page_still_counts_as_open(self):
        self.assertEqual(self.start("slow", wait=6.0), {"ok": True})                  # the window is there: hers to finish
        self.assertTrue(pw.running(self.name))
        self.assertFalse(pw.running(self.name + pw.READY))
        self.assertTrue(pw.close(self.name, wait=20)["ok"])

    def test_pywebview_missing_after_all(self):
        answer = self.start("missing")
        self.assertEqual((answer["ok"], answer["code"]), (False, "failed"))
        self.assertIn("needs pywebview", answer["reason"])
        self.assertNotIn(ME, pw._installed)                                           # asked again next time

    def test_opened_and_closed_again(self):
        answer = self.start("gone")
        self.assertEqual(answer, {"ok": False, "code": "closed", "reason": "Her desktop window opened and closed again."})

    def test_a_crash_says_its_last_line(self):
        answer = self.start("crash")
        self.assertEqual((answer["ok"], answer["code"]), (False, "failed"))
        self.assertEqual(answer["reason"], "RuntimeError: no window today")

    def test_chromium_stopping_for_want_of_a_sandbox_is_followed_by_one_start_without_it(self):
        # Linux only in the gateway (SANDBOX_RETRY_HERE), played here on any system with the stub
        with mock.patch.object(pw, "SANDBOX_RETRY_HERE", True), \
                mock.patch.dict(os.environ, {"QTWEBENGINE_DISABLE_SANDBOX": "", "QTWEBENGINE_CHROMIUM_FLAGS": ""}):
            self.assertEqual(self.start("sandbox"), {"ok": True})
            self.assertEqual(self.seen()["no_sandbox"], "1")                          # the second start's
            said = self.log.read_text("utf-8")
            self.assertEqual(said.count("the Use page's Desktop pet button"), 2, said)
            self.assertLess(said.index("No usable sandbox!"), said.index(pw.SANDBOX_RETRY))
            self.assertLess(said.index(pw.SANDBOX_RETRY),
                            said.index("the Use page's Desktop pet button, again without Chromium's sandbox"))
            self.assertTrue(pw.close(self.name, wait=20)["ok"])
            # a window that exists but whose page never comes, after Chromium's line: stopped, then started again
            self.assertEqual(self.start("sandbox_hang", wait=3.0), {"ok": True})
            self.assertEqual(self.seen()["no_sandbox"], "1")
            self.assertTrue(pw.close(self.name, wait=20)["ok"])
            # once only: a second failure is the answer, with Chromium's line
            self.log.write_text("", "utf-8")
            answer = self.start("sandbox_always")
            self.assertEqual((answer["ok"], answer["code"]), (False, "failed"))
            self.assertIn("No usable sandbox!", answer["reason"])
            self.assertEqual(self.log.read_text("utf-8").count("the Use page's Desktop pet button"), 2)
        # where the retry is not made (Windows), Chromium's line is the answer of the one start
        self.log.write_text("", "utf-8")
        with mock.patch.object(pw, "SANDBOX_RETRY_HERE", False):
            answer = self.start("sandbox")
        self.assertIn("No usable sandbox!", answer["reason"])
        self.assertEqual(self.log.read_text("utf-8").count("the Use page's Desktop pet button"), 1)

    def test_what_counts_as_chromium_stopping_for_want_of_a_sandbox(self):
        for line in ("[7:7:1213/083720.818519:FATAL:../../../qtwebengine/src/3rdparty/chromium/content/browser/"
                     "zygote_host/zygote_host_impl_linux.cc:128] No usable sandbox! If you are running on Ubuntu",
                     "[1:1:0101/000000.000:FATAL:zygote_main_linux.cc(194)] Check failed: "
                     "sandbox::Credentials::MoveToNewUserNS().",
                     "[5:5:1213/1:FATAL:../../../qtwebengine/src/3rdparty/chromium/sandbox/linux/services/"
                     "credentials.cc:131] Check failed: . : Operation not permitted (1)"):
            self.assertTrue(pw.sandbox_retry_wanted("Failed to create Vulkan instance: -9\n" + line, {}), line)
            for env in ({"QTWEBENGINE_DISABLE_SANDBOX": "1"}, {"QTWEBENGINE_CHROMIUM_FLAGS": "--x --no-sandbox"}):
                self.assertFalse(pw.sandbox_retry_wanted(line, env), env)              # it was off already
        # the lines her window prints on the runner when all is well (pet.log of linux-check's pet job)
        for line in ("[4973:7:1213/083720.818519:ERROR:../../../qtwebengine/src/3rdparty/chromium/gpu/ipc/client/"
                     "command_buffer_proxy_impl.cc:127] ContextResult::kTransientFailure: Failed to send "
                     "GpuControl.CreateCommandBuffer.", "Sandboxing disabled by user.", "GLX: No DRI3 Extension.",
                     " *  no-sandbox ", "Release of profile requested but WebEnginePage still not deleted."):
            self.assertFalse(pw.sandbox_retry_wanted(line, {}), line)
        self.assertEqual(pw.SANDBOX_RETRY_HERE, sys.platform == "linux")

    def test_never_opening_is_stopped_and_reported(self):
        killed = []
        real = pw._kill_tree

        def kill(pid, proc=None):
            killed.append(pid)
            real(pid, proc)

        with mock.patch.object(pw, "_kill_tree", kill):
            answer = self.start("never", wait=1.0)
        self.assertEqual(answer, {"ok": False, "code": "failed",
                                  "reason": "Her desktop window did not open in time. See logs/pet.log."})
        self.assertEqual(len(killed), 1)
        self.assertIsNone(pw._child)

    @unittest.skipUnless(LINUX, "POSIX process-group teardown")
    def test_posix_process_group_teardown_on_timeout_and_close(self):
        def pid_gone(pid, timeout=5.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not pet._pid_alive(pid, None):
                    return True
                time.sleep(0.05)
            return False

        # Timeout path: stub + grandchild in new session terminated via SIGTERM to process group
        answer = self.start("never_group", wait=0.8)
        self.assertFalse(answer["ok"])
        info = self.seen()
        self.assertTrue(pid_gone(info["pid"]))
        self.assertTrue(pid_gone(info["grandchild_pid"]))

        # Close path on deaf SIGTERM-ignoring stub + grandchild: escalates to SIGKILL on process group
        self.assertEqual(self.start("deaf_group"), {"ok": True})
        info = self.seen()
        self.assertEqual(pw.close(self.name, wait=0.4), {"ok": True, "was_running": True})
        self.assertFalse(pw.running(self.name))
        self.assertTrue(pid_gone(info["pid"]))
        self.assertTrue(pid_gone(info["grandchild_pid"]))

    def test_before_anything_starts(self):
        env = {"DISPLAY": os.environ.get("DISPLAY") or ":99"} if LINUX else {}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(pw.subprocess, "Popen", side_effect=AssertionError("nothing may start")):
            missing = pw.start("http://localhost:53000", python=self.tmp / "nope.exe", script=self.stub,
                               name=self.name, log=self.log)
            self.assertEqual(missing["code"], "no_python")
            pw._installed[ME] = (False, time.monotonic())
            answer = self.start("opens")
            self.assertEqual(answer["code"], "not_installed")
            if LINUX:                                   # what Install and open will download
                self.assertIn(f"Qt6 WebEngine first (pywebview and PyQt6-WebEngine): a one-time download of about "
                              f"{pw.LINUX_DOWNLOAD_MB} MB", answer["reason"])
            else:
                self.assertEqual(answer["reason"], "Her desktop window needs one small install first (pywebview).")
            pw._installed[ME] = (True, time.monotonic())
            handle, _ = pet.claim_instance(self.name)                                 # her window is open already
            self.addCleanup(pet.release, [handle])
            self.assertEqual(self.start("opens", power=True), {"ok": True, "already": True})


class Pip:
    """subprocess.run as install() uses it: the "is pywebview there?" question, and pip."""

    def __init__(self, there, code=0, output=b"", error=None):
        self.there, self.code, self.output, self.error, self.commands = list(there), code, output, error, []
        self.timeouts = []

    def __call__(self, command, **kwargs):
        self.commands.append(list(command))
        if command[1] == "-c":
            return SimpleNamespace(returncode=0 if self.there.pop(0) else 3)
        self.timeouts.append(kwargs.get("timeout"))
        if self.error is not None:
            raise self.error
        kwargs["stdout"].write(self.output)
        return SimpleNamespace(returncode=self.code)


class InstallCase(unittest.TestCase):
    """What the install tests share: a log of their own, no verdict kept, no install left running."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="pet-install-", ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / "logs" / "pet-install.log"
        pw.forget_pywebview()
        self.addCleanup(pw.forget_pywebview)
        self.addCleanup(self.no_job)
        if LINUX:                                       # this machine's glibc is not what these tests are about
            patcher = mock.patch.object(pw, "wheels_reason", lambda: "")
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def no_job():
        thread = pw._job["thread"]
        if thread is not None:
            thread.join(10)
        pw._job.update(thread=None, result=None, log=None)

    @staticmethod
    def linux_flags():
        return ["--only-binary", pw.QT_WHEELS_ONLY] if LINUX else []


@unittest.skipUnless(SUPPORTED, "her desktop window is Windows and Linux only")
class InstallTests(InstallCase):
    """The page's "Install and open": pip into the Python that opens her window (pip itself is played)."""

    def install(self, pip, python=ME):
        env = {"DISPLAY": os.environ.get("DISPLAY") or ":99"} if LINUX else {}
        with mock.patch.dict(os.environ, env), mock.patch.object(pw.subprocess, "run", pip):
            return pw.install(python=python, log=self.log)

    def failed(self, pip):
        answer = self.install(pip)
        self.assertEqual((answer["ok"], answer["code"]), (False, "install_failed"))
        return answer["reason"]

    def test_one_small_install(self):
        pip = Pip([False, True], output=b"Successfully installed pywebview-6.2.1\n")
        self.assertEqual(self.install(pip), {"ok": True})
        self.assertEqual(pip.commands[1], [ME, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                                           "-r", str(ROOT / "brain" / "requirements-pet.txt")] + self.linux_flags())
        self.assertIn("Successfully installed", self.log.read_text("utf-8"))
        self.assertEqual(pw._installed[ME][0], True)                     # kept: the button opens her at once

    def test_nothing_to_do(self):
        pip = Pip([True])
        self.assertEqual(self.install(pip), {"ok": True, "already": True})
        self.assertEqual(len(pip.commands), 1)                           # pip did not run

    def test_pip_says_why(self):
        output = b"Collecting pywebview\nERROR: No matching distribution found for pywebview\nnote: see above\n"
        self.assertEqual(self.failed(Pip([False], code=1, output=output)),
                         "ERROR: No matching distribution found for pywebview "
                         "The full output is in logs/pet-install.log.")
        self.assertEqual(self.failed(Pip([False], code=1, output=b"no network\n")),
                         "no network The full output is in logs/pet-install.log.")
        self.assertEqual(self.failed(Pip([False], code=7)),
                         "pip stopped with code 7. The full output is in logs/pet-install.log.")

    def test_installed_is_only_true_when_her_python_can_load_it(self):
        self.assertEqual(self.failed(Pip([False, False], output=b"Successfully installed something\n")),
                         "pip finished, but that Python still cannot load pywebview. See logs/pet-install.log.")

    def test_too_slow_or_not_startable(self):
        self.assertEqual(self.failed(Pip([False], error=subprocess.TimeoutExpired("pip", 600))),
                         "The install took too long and was stopped. See logs/pet-install.log.")
        self.assertIn("The install could not start", self.failed(Pip([False], error=OSError("access is denied"))))

    def test_no_python_no_install(self):
        pip = Pip([])
        answer = self.install(pip, python=self.log.parent / "nope.exe")
        self.assertEqual((answer["ok"], answer["code"]), (False, "no_python"))
        self.assertEqual(pip.commands, [])

    def test_pip_gets_the_time_its_download_needs(self):
        # Windows: pywebview, a few megabytes, 600 s as before; Linux: Qt6 WebEngine, about 220 MB, 30 minutes
        pip = Pip([False, True])
        self.assertEqual(self.install(pip), {"ok": True})
        self.assertEqual(pip.timeouts, [pw.INSTALL_TIMEOUT_LINUX_S if LINUX else 600.0])
        self.assertEqual((pw.INSTALL_TIMEOUT_S, pw.INSTALL_TIMEOUT_LINUX_S), (600.0, 1800.0))
        for platform, timeout, download in (("win32", 600.0, None), ("linux", 1800.0, pw.LINUX_DOWNLOAD_MB)):
            pw.forget_pywebview()
            pip = Pip([False, True])
            with mock.patch.object(pw.sys, "platform", platform), mock.patch.object(pw, "supported", lambda: True), \
                    mock.patch.object(pw, "wheels_reason", lambda: ""):
                self.assertEqual(self.install(pip), {"ok": True})
                self.assertEqual(pw.download_mb(), download)
                self.assertEqual(pw.installs_in_background(), platform == "linux")
            self.assertEqual(pip.timeouts, [timeout], platform)
            # Linux: the Qt packages as wheels only (PyQt6 and PyQt6-WebEngine also have source archives)
            self.assertEqual("--only-binary" in pip.commands[1], platform == "linux", pip.commands[1])

    def test_an_old_glibc_or_another_machine_is_named_before_pip(self):
        # the real wheels_reason: on Linux InstallCase.setUp stands in for it with a lambda that takes no arguments
        reason = WHEELS_REASON
        self.assertEqual(reason("x86_64", (2, 39)), "")
        self.assertEqual(reason("x86_64", (2, 34)), "")
        self.assertEqual(reason("aarch64", (2, 39)), "")
        old = reason("x86_64", (2, 31))                                  # Debian 11, Ubuntu 20.04
        self.assertIn("needs glibc 2.34 or newer", old)
        self.assertIn("this system has 2.31", old)
        self.assertIn("needs glibc 2.39 or newer", reason("aarch64", (2, 36)))
        self.assertIn("another one", reason("x86_64", ()))             # musl, say
        self.assertIn("x86_64 and aarch64 only (this system: riscv64)", reason("riscv64", (2, 40)))
        for said, version in (("glibc 2.39", (2, 39)), ("glibc 2.31", (2, 31)), ("", None), ("musl", None)):
            with mock.patch.object(pw.os, "confstr", lambda name, s=said: s, create=True):
                self.assertEqual(pw.glibc_version(), version, said)
        with mock.patch.object(pw.os, "confstr", mock.Mock(side_effect=ValueError("unrecognized")), create=True):
            self.assertIsNone(pw.glibc_version())
        pip = Pip([False])
        with mock.patch.object(pw.sys, "platform", "linux"), mock.patch.object(pw, "supported", lambda: True), \
                mock.patch.object(pw, "wheels_reason", lambda: old):
            answer = self.install(pip)
        self.assertEqual(answer, {"ok": False, "code": "unsupported", "reason": old})
        self.assertEqual(len(pip.commands), 1)                           # asked whether it is there; no pip

    def test_how_far_pip_is_is_read_from_its_log(self):
        self.log.parent.mkdir(parents=True)
        self.assertEqual(pw.install_progress(self.log.parent / "none.log"), 0.0)
        lines = ["Collecting pywebview<7,>=6.2", "  Downloading pywebview-6.2.1-py3-none-any.whl (481 kB)",
                 "Collecting PyQt6-Qt6", "  Using cached pyqt6_qt6-6.12.1-py3-none-manylinux_2_34_x86_64.whl (88.6 MB)",
                 "Collecting PyQt6-WebEngine-Qt6",
                 "  Downloading pyqt6_webengine_qt6-6.140.0-py3-none-manylinux_2_34_x86_64.whl (116.5 MB)"]
        self.log.write_text("\n".join(lines) + "\n", "utf-8")
        self.assertEqual(pw.install_progress(self.log), 89.1)          # the last one is still on its way
        self.log.write_text("\n".join(lines + ["     ━━━━━━━━━━━━━━━━━━━━ 116.5/116.5 MB 40.1 MB/s eta 0:00:00"]),
                            "utf-8")
        self.assertEqual(pw.install_progress(self.log), 205.6)


class BlockingPip(Pip):
    """pip that runs until the test lets it end."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started, self.release = threading.Event(), threading.Event()

    def __call__(self, command, **kwargs):
        if command[1] != "-c":
            kwargs["stdout"].write(b"  Downloading pyqt6_qt6-6.12.1-py3-none-manylinux_2_34_x86_64.whl (88.6 MB)\n"
                                   b"Collecting PyQt6-WebEngine-Qt6\n")
            kwargs["stdout"].flush()
            self.started.set()
            self.release.wait(10)
        return super().__call__(command, **kwargs)


@unittest.skipUnless(SUPPORTED, "her desktop window is Windows and Linux only")
class BackgroundInstallTests(InstallCase):
    """Linux's "Install and open": install_start() answers at once while pip runs on, and GET /api/pet follows it
    (install_state). Runs anywhere: which platform uses it is the route's business (installs_in_background)."""

    def start(self, pip):
        env = {"DISPLAY": os.environ.get("DISPLAY") or ":99"} if LINUX else {}
        self.patches = [mock.patch.dict(os.environ, env), mock.patch.object(pw.subprocess, "run", pip)]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return pw.install_start(python=ME, log=self.log)

    def test_the_page_gets_its_answer_while_pip_runs_and_then_follows_it(self):
        pip = BlockingPip([False, True], output=b"Successfully installed PyQt6-WebEngine\n")
        self.assertEqual(self.start(pip), {"ok": True, "installing": True})
        self.assertTrue(pip.started.wait(10))
        self.assertTrue(pw.installing())
        self.assertEqual(pw.install_state(), {"installing": True, "install_mb": 88.6})
        self.assertEqual(pw.install_start(python=ME, log=self.log), {"ok": True, "installing": True})   # joins it
        opened = pw.start("http://localhost:53000", python=ME)
        self.assertEqual((opened["ok"], opened["code"]), (False, "installing"))   # not while pip changes her Python
        pip.release.set()
        pw._job["thread"].join(10)
        self.assertFalse(pw.installing())
        self.assertIsNone(pw.install_state())                            # done: GET /api/pet says installed
        self.assertEqual(pw._installed[ME][0], True)
        self.assertEqual(sum(1 for command in pip.commands if command[1] == "-m"), 1)   # pip ran once

    def test_a_failed_install_is_reported_until_the_next_one(self):
        pip = Pip([False], code=1, output=b"ERROR: No matching distribution found for PyQt6-WebEngine-Qt6\n")
        self.assertEqual(self.start(pip), {"ok": True, "installing": True})
        pw._job["thread"].join(10)
        self.assertEqual(pw.install_state(), {"install_error": "ERROR: No matching distribution found for "
                                              "PyQt6-WebEngine-Qt6 The full output is in logs/pet-install.log."})
        pip.there.append(True)                                           # installed by hand meanwhile
        self.assertEqual(pw.install_start(python=ME, log=self.log), {"ok": True, "already": True})

    def test_nothing_for_pip_to_do_answers_at_once(self):
        self.assertEqual(self.start(Pip([True])), {"ok": True, "already": True})
        self.assertIsNone(pw._job["thread"])
        self.assertIsNone(pw.install_state())
        answer = pw.install_start(python=self.log.parent / "nope.exe", log=self.log)
        self.assertEqual((answer["ok"], answer["code"]), (False, "no_python"))
        self.assertFalse(pw.installing())


# ── speech/api.py: the routes and the socket, lifted out of the source (the server itself needs a GPU stack) ─────
SOURCE = ROOT / "speech" / "api.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
ROUTES = {"_pet_guard", "_pet_json", "_pet_session_gone", "pet_state", "pet_open", "pet_close", "pet_install",
          "ws_dialog"}
STATE = {"_pet_busy", "_PET_BUSY"}


class HTTPException(Exception):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail


class Ask:
    """A request as the Use page sends it (ui/common.js postAction), from this PC unless told otherwise."""

    def __init__(self, action=None, body=b"{}", client="127.0.0.1", host="localhost:53000", **headers):
        self.client = SimpleNamespace(host=client)
        self.url = SimpleNamespace(scheme="http", netloc=host)
        self.headers = {"host": host}
        if action:
            self.headers.update({"origin": "http://" + host, "content-type": "application/json",
                                 "x-build-f-action": action})
        self.headers.update({key.replace("_", "-"): value for key, value in headers.items()})
        self.data = body if isinstance(body, bytes) else json.dumps(body).encode()

    async def body(self):
        return self.data


class Window:
    """speech/pet_window.py as the routes use it. Who may ask is the real rule; nothing opens."""

    is_local = staticmethod(pw.is_local)

    def __init__(self, ns):
        self.ns, self.calls, self.open, self.installed, self.is_supported = ns, [], False, True, True
        self.start_answer, self.close_answer, self.download = {"ok": True}, None, None
        self.background, self.job = False, None             # Linux: the install runs on, and how far it is

    def supported(self):
        return self.is_supported

    def download_mb(self):
        return self.download

    def installs_in_background(self):
        return self.background

    def install_state(self):
        return self.job

    def install_start(self):
        self.calls.append(("install_start",))
        self.job = {"installing": True, "install_mb": 0.0}
        return {"ok": True, "installing": True}

    def pet_python(self):
        return Path("python.exe")

    def has_pywebview(self, python):
        return self.installed

    def running(self):
        return self.open

    def start(self, base, power=False, mic=False, audio=None, voice_output=None):
        self.audio = audio
        self.voice_output = voice_output
        self.calls.append(("start", base, power, mic, self.ns["_dialog_active"]))
        self.open = bool(self.start_answer.get("ok"))
        return dict(self.start_answer)

    def close(self):
        self.calls.append(("close",))
        if self.close_answer is not None:
            return dict(self.close_answer)
        was, self.open = self.open, False
        return {"ok": True, "was_running": was}

    def install(self):
        self.calls.append(("install",))
        self.installed = True
        return {"ok": True}


class Link:
    _connected = True

    async def connect(self):
        pass

    async def disconnect(self):
        pass


class Dialog:
    SAMPLE_RATE, FRAME_SAMPLES = 16000, 512

    def __init__(self, ws):
        self.ws, self.hane, self.tts, self._pending_partial = ws, Link(), Link(), None


class Socket:
    """A dialog socket that connects, looks who holds her session, and leaves."""

    def __init__(self, ns=None, **query):
        self.ns, self.query_params, self.closed, self.messages, self.held_by = ns, query, None, [], None

    async def accept(self):
        pass

    async def close(self, code=1000):
        self.closed = code

    async def send_json(self, data):
        self.messages.append(data)

    async def receive(self):
        self.held_by = self.ns["_dialog_owner"] if self.ns["_dialog_active"] else None
        return {"type": "websocket.disconnect"}


class RouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = {"AMIKA_CHAT_URL": "http://localhost:53010"}
        self.ns = {"asyncio": asyncio, "json": json, "HTTPException": HTTPException, "Request": Ask,
                   "WebSocket": Socket, "DialogSession": Dialog, "_dialog_sessions": set(),
                   "os": SimpleNamespace(name="nt", getenv=lambda key, default=None: self.env.get(key, default)),
                   "_wipe_in_progress": False, "_dialog_active": False, "_dialog_owner": None,
                   "WebSocketDisconnect": type("WebSocketDisconnect", (Exception,), {}),
                   "logger": SimpleNamespace(exception=lambda *a: None)}
        self.window = self.ns["pet_window"] = Window(self.ns)
        nodes = [copy.deepcopy(n) for n in TREE.body
                 if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ROUTES)
                 or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in STATE)]
        for node in nodes:
            node.decorator_list = []
        exec(compile(ast.Module(nodes, type_ignores=[]), "<pet routes>", "exec"), self.ns)
        self.assertTrue(ROUTES | STATE <= set(self.ns))

    def session(self, owner):
        self.ns["_dialog_active"], self.ns["_dialog_owner"] = owner is not None, owner

    def ends_soon(self):
        async def end():
            await asyncio.sleep(0.25)
            self.session(None)
        return asyncio.create_task(end())

    async def refused(self, route, request, status, words):
        with self.assertRaises(HTTPException) as caught:
            await self.ns[route](request)
        self.assertEqual(caught.exception.status_code, status)
        self.assertIn(words, caught.exception.detail)
        self.assertEqual(self.window.calls, [])

    async def test_what_the_button_needs(self):
        state = await self.ns["pet_state"](Ask())
        self.assertEqual(state, {"supported": True, "local": True, "running": False, "installed": True,
                                 "session": None})
        self.window.open, self.window.installed = True, False
        self.session("pet")
        state = await self.ns["pet_state"](Ask(host="127.0.0.1:53000"))
        self.assertEqual(state, {"supported": True, "local": True, "running": True, "installed": False,
                                 "session": "pet"})
        self.window.download = 220                       # Linux: the install prompt names Qt6 WebEngine's download
        state = await self.ns["pet_state"](Ask())
        self.assertEqual(state, {"supported": True, "local": True, "running": True, "installed": False,
                                 "session": "pet", "download_mb": 220})

    async def test_no_button_on_another_device(self):
        self.window.open = True
        for ask in (Ask(client="192.168.1.20", host="192.168.1.5:53000"), Ask(x_forwarded_for="100.64.0.2"),
                    Ask(tailscale_user_login="someone@example.com"), Ask(host="other.example:53000")):
            self.assertEqual(await self.ns["pet_state"](ask), {"supported": True, "local": False})
        self.window.is_supported = False
        self.assertEqual(await self.ns["pet_state"](Ask()), {"supported": False, "local": True})

    async def test_only_her_own_page_on_this_pc_may_ask(self):
        for route, action in (("pet_open", "open-pet"), ("pet_close", "close-pet"), ("pet_install", "install-pet")):
            await self.refused(route, Ask(action, client="192.168.1.20"), 403, "this PC itself")
            await self.refused(route, Ask(action, x_forwarded_for="100.64.0.2"), 403, "this PC itself")
            await self.refused(route, Ask(action, host="other.example:53000"), 403, "this PC itself")
            await self.refused(route, Ask("wipe-memory"), 403, "Use the OpenAmika page")
            await self.refused(route, Ask(action, origin="http://pages.example"), 403, "Use the OpenAmika page")
            await self.refused(route, Ask(action, origin="http://127.0.0.1:53000"), 403, "Use the OpenAmika page")
            await self.refused(route, Ask(action, content_type="text/plain"), 415, "JSON")
            await self.refused(route, Ask(action, body=b"x" * 4097), 400, "too large")
            await self.refused(route, Ask(action, body=b"{"), 400, "Invalid JSON")
            await self.refused(route, Ask(action, body=b"[]"), 400, "JSON object")
        self.assertFalse(self.ns["_pet_busy"])

    async def test_open_hands_over_what_was_on(self):
        self.assertEqual(await self.ns["pet_open"](Ask("open-pet", {"power": True, "mic": True})), {"ok": True})
        self.assertEqual(self.window.calls, [("start", "http://localhost:53010", True, True, False)])
        self.assertFalse(self.ns["_pet_busy"])

    async def test_open_transfers_audio_labels_and_replaces_an_idle_window(self):
        self.window.open = True
        audio = {"mic": "マイク " * 60, "speaker": "Speaker " * 30}
        self.assertEqual(await self.ns["pet_open"](Ask("open-pet", {"audio": audio})), {"ok": True})
        self.assertEqual(self.window.audio, audio)
        self.assertEqual(self.window.calls[0], ("close",))

    async def test_invalid_audio_selections_never_start_a_window(self):
        for audio in ([], "speaker", {}, {"mic": 1, "speaker": ""}, {"mic": "", "speaker": "x" * 257},
                      {"mic": "", "speaker": "", "camera": "camera"}):
            await self.refused("pet_open", Ask("open-pet", {"audio": audio}), 400, "Audio selections")

    async def test_voice_output_transfers_even_when_power_is_off(self):
        for voice_output in (False, True):
            self.window.open = True
            self.window.calls.clear()
            self.assertEqual(await self.ns["pet_open"](Ask("open-pet", {"voice_output": voice_output})), {"ok": True})
            self.assertIs(self.window.voice_output, voice_output)
            self.assertEqual([call[0] for call in self.window.calls], ["close", "start"])

    async def test_voice_output_requires_a_boolean(self):
        for voice_output in (None, 0, 1, "false", "true", [], {}):
            await self.refused("pet_open", Ask("open-pet", {"voice_output": voice_output}), 400, "Voice output")
        self.assertEqual(self.window.calls, [])

    async def test_only_a_plain_true_switches_anything_on(self):
        for body in ({"power": 1, "mic": "yes"}, {"power": "true"}, {}, b""):
            self.window.open = False
            await self.ns["pet_open"](Ask("open-pet", body))
            self.assertEqual(self.window.calls.pop()[2:4], (False, False), body)

    async def test_her_address_comes_from_the_launcher_never_from_the_request(self):
        for env, base in (({"AMIKA_CHAT_URL": "http://localhost:53010"}, "http://localhost:53010"),
                          ({"YUMEHA_PORT": "53020"}, "http://localhost:53020"), ({}, "http://localhost:53000")):
            self.env.clear()
            self.env.update(env)
            self.window.open = False
            await self.ns["pet_open"](Ask("open-pet", host="127.0.0.1:53999"))
            self.assertEqual(self.window.calls.pop()[1], base)

    async def test_the_tab_lets_her_go_first(self):
        self.session("page")                                             # the tab's socket is on its way out
        task = self.ends_soon()
        self.assertEqual(await self.ns["pet_open"](Ask("open-pet", {"power": True})), {"ok": True})
        await task
        # her session was free when the window opened: her page there can take it at once
        self.assertEqual(self.window.calls, [("start", "http://localhost:53010", True, False, False)])

    async def test_an_open_window_is_not_opened_twice(self):
        self.window.open = True
        self.assertEqual(await self.ns["pet_open"](Ask("open-pet")), {"ok": True, "already": True})
        self.assertEqual(self.window.calls, [])

    async def test_an_idle_window_is_replaced_when_she_was_talking_in_the_tab(self):
        self.window.open = True
        self.assertEqual(await self.ns["pet_open"](Ask("open-pet", {"power": True})), {"ok": True})
        self.assertEqual([call[0] for call in self.window.calls], ["close", "start"])
        del self.window.calls[:]
        self.window.open, self.window.close_answer = True, {"ok": False, "reason": "Her window did not close."}
        self.assertEqual(await self.ns["pet_open"](Ask("open-pet", {"power": True})),
                         {"ok": False, "code": "failed", "reason": "Her window did not close."})
        self.assertEqual(self.window.calls, [("close",)])

    async def test_not_during_a_service_control_or_another_pet_action(self):
        self.ns["_wipe_in_progress"] = True
        for route, action in (("pet_open", "open-pet"), ("pet_close", "close-pet")):
            answer = await self.ns[route](Ask(action))
            self.assertEqual((answer["ok"], answer["code"], bool(answer["reason"])), (False, "busy", True))
        self.ns["_wipe_in_progress"], self.ns["_pet_busy"] = False, True
        for route, action in (("pet_open", "open-pet"), ("pet_close", "close-pet"), ("pet_install", "install-pet")):
            self.assertEqual((await self.ns[route](Ask(action)))["code"], "busy")
        self.assertEqual(self.window.calls, [])
        self.assertTrue(self.ns["_pet_busy"])                            # the action that runs still holds it

    async def test_a_failure_lets_the_next_action_through(self):
        def broken(base, power=False, mic=False):
            raise OSError("no window today")

        self.window.start = broken
        with self.assertRaises(OSError):
            await self.ns["pet_open"](Ask("open-pet"))
        self.assertFalse(self.ns["_pet_busy"])

    async def test_bring_her_back(self):
        self.window.open = True
        self.session("pet")                                              # she is talking in her window
        task = self.ends_soon()
        answer = await self.ns["pet_close"](Ask("close-pet"))
        self.assertEqual(answer, {"ok": True, "was_running": True, "had_session": True})
        self.assertFalse(self.ns["_dialog_active"])                      # the answer waited: the tab can connect at once
        await task

    async def test_bring_her_back_when_she_was_not_talking_there(self):
        self.window.open = True
        self.session("page")                                             # another tab talks with her: not the window's
        self.assertEqual(await self.ns["pet_close"](Ask("close-pet")),
                         {"ok": True, "was_running": True, "had_session": False})
        self.window.close_answer = {"ok": False, "reason": "Her window did not close."}
        self.assertEqual(await self.ns["pet_close"](Ask("close-pet")),
                         {"ok": False, "reason": "Her window did not close.", "had_session": False})
        self.assertFalse(self.ns["_pet_busy"])

    async def test_the_one_small_install(self):
        self.window.installed = False
        self.ns["_wipe_in_progress"] = True                              # not her session's business: it may run
        self.assertEqual(await self.ns["pet_install"](Ask("install-pet")), {"ok": True})
        self.assertEqual(self.window.calls, [("install",)])
        self.assertFalse(self.ns["_pet_busy"])

    async def test_linux_installs_while_the_page_asks_how_far_it_is(self):
        self.window.installed, self.window.background, self.window.download = False, True, 220
        self.assertEqual(await self.ns["pet_install"](Ask("install-pet")), {"ok": True, "installing": True})
        self.assertEqual(self.window.calls, [("install_start",)])
        self.assertFalse(self.ns["_pet_busy"])                           # the other buttons are not held meanwhile
        self.window.job = {"installing": True, "install_mb": 88.6}
        self.assertEqual(await self.ns["pet_state"](Ask()), {
            "supported": True, "local": True, "running": False, "installed": False, "session": None,
            "download_mb": 220, "installing": True, "install_mb": 88.6})
        self.window.job = {"install_error": "ERROR: No matching distribution found for PyQt6-WebEngine-Qt6"}
        state = await self.ns["pet_state"](Ask())
        self.assertEqual((state["installed"], state["install_error"]),
                         (False, "ERROR: No matching distribution found for PyQt6-WebEngine-Qt6"))
        self.assertNotIn("installing", state)

    async def test_the_session_knows_who_holds_it(self):
        for query, owner in (({"pet": "1"}, "pet"), ({}, "page")):
            socket = Socket(self.ns, **query)
            await self.ns["ws_dialog"](socket)
            self.assertEqual(socket.held_by, owner)
            self.assertEqual(socket.messages[0]["type"], "ready")
            self.assertEqual((self.ns["_dialog_active"], self.ns["_dialog_owner"]), (False, None))

    async def test_a_tab_is_told_that_she_is_in_her_window(self):
        self.session("pet")
        tab = Socket(self.ns)
        await self.ns["ws_dialog"](tab)
        self.assertEqual(tab.closed, 1008)
        self.assertEqual(tab.messages[0]["code"], "pet_session")         # ui/use.js: "Amika is on your desktop"
        self.assertIn("Bring her back here", tab.messages[0]["message"])
        self.assertEqual((self.ns["_dialog_active"], self.ns["_dialog_owner"]), (True, "pet"))   # hers to keep

    async def test_everyone_else_gets_the_old_answer(self):
        for owner, query in (("page", {}), ("page", {"pet": "1"}), ("pet", {"pet": "1"})):
            self.session(owner)
            socket = Socket(self.ns, **query)
            await self.ns["ws_dialog"](socket)
            self.assertEqual(socket.closed, 1008)
            self.assertNotIn("code", socket.messages[0])
            self.assertIn("another tab", socket.messages[0]["message"])
            self.assertEqual(self.ns["_dialog_owner"], owner)


class ShippedTests(unittest.TestCase):
    """The page, the server and her window name the same things (a renamed id or action breaks the button)."""

    @staticmethod
    def text(*parts):
        return ROOT.joinpath(*parts).read_text(encoding="utf-8")

    def test_the_use_page_has_the_button_and_the_way_back(self):
        html = self.text("ui", "use.html")
        for needle in ('id="petBtn"', 'aria-label="Desktop pet"', "<span>Desktop pet</span>", 'id="petAway"',
                       'id="petBackBtn"', "Bring her back here", 'id="petSetup"', 'id="petInstallBtn"',
                       "Install and open", 'id="petInstallNo"'):
            self.assertIn(needle, html)

    def test_the_page_and_the_server_use_the_same_actions(self):
        script, server = self.text("ui", "use.js"), self.text("speech", "api.py")
        for path, action in (("/api/pet/open", "open-pet"), ("/api/pet/close", "close-pet"),
                             ("/api/pet/install", "install-pet")):
            self.assertIn(f'postAction("{path}", "{action}"', script)
            self.assertIn(f'@app.post("{path}")', server)
            self.assertIn(f'_pet_guard(request, "{action}")', server)
        self.assertIn('getJSON("/api/pet")', script)
        self.assertIn('@app.get("/api/pet")', server)

    def test_the_session_goes_with_her_and_not_in_the_address(self):
        script, server, window = self.text("ui", "use.js"), self.text("speech", "api.py"), self.text("pet.py")
        self.assertIn('"/ws/dialog" + (PET ? "?pet=1" : "")', script)     # her window says who it is
        self.assertIn("window.pywebview.api.handover()", script)          # and asks what to switch on
        self.assertIn('msg.code === "pet_session" && !PET', script)       # a tab learns where she went
        self.assertIn('"code": "pet_session"', server)
        for flag in ("'--close-with'", "'--power'", "'--mic'"):
            self.assertIn(flag, window)
        for name in ("power", "mic"):                                     # never in the page address
            self.assertNotIn(f"&{name}=", script)
            self.assertNotIn(f"?{name}=", script)

    def test_the_tab_rests_while_she_is_out(self):
        script, engine, css = self.text("ui", "use.js"), self.text("ui", "live2d-engine.js"), \
            self.text("ui", "openamika.css")
        self.assertIn("avatar.setPaused(out)", script)
        self.assertIn("function setPaused(on) {", engine)
        self.assertIn("setPaused,", engine)
        self.assertIn(".pet-away-note {", css)
        self.assertIn(".stage-area.pet-away canvas", css)
        self.assertIn("html.pet .pet-away-note", css)                     # her own window never shows the note

    def test_the_helper_is_plain_python(self):
        """pet_window.py runs inside the speech server: no new package for the server just for the button."""
        tree = ast.parse(self.text("speech", "pet_window.py"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertLessEqual(names, set(sys.stdlib_module_names), names - set(sys.stdlib_module_names))


if __name__ == "__main__":
    unittest.main()
