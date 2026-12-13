"""Her desktop pet window: pet.py's plain helpers (address, geometry, zoom), launch.py --pet (the pre-flight line, the
pet window row, who stops it) and what ships with it.

Offline; imports pet.py and launch.py without running them, and never opens a window (pywebview is not needed).
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _shipped import shipped_bytes  # noqa: E402  (what ships: git's index, see tests/_shipped.py)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pet = _load("openamika_pet", ROOT / "pet.py")
launch = _load("openamika_launch_for_pet", ROOT / "launch.py")


class AddressTests(unittest.TestCase):
    def test_chat_url_from_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("﻿" + json.dumps({"chat_port": 53010}), "utf-8")      # a BOM, as Notepad saves it
            self.assertEqual(pet.chat_url(path), "http://localhost:53010")
            path.write_text("{not json", "utf-8")
            self.assertEqual(pet.chat_url(path), "http://localhost:53000")
            self.assertEqual(pet.chat_url(Path(tmp) / "missing.json"), "http://localhost:53000")

    def test_pet_url(self):
        self.assertEqual(pet.pet_url("http://localhost:53000/"), "http://localhost:53000/use?pet=1")

    def test_the_microphone_goes_to_her_own_page_only(self):
        base = "http://localhost:53000"
        self.assertTrue(pet.same_origin("http://localhost:53000/use?pet=1", base))
        self.assertFalse(pet.same_origin("http://localhost:53001/use", base))
        self.assertFalse(pet.same_origin("https://localhost:53000/use", base))
        self.assertFalse(pet.same_origin("http://127.0.0.1:53000/use", base))
        self.assertFalse(pet.same_origin("http://pages.example/use", base))
        self.assertFalse(pet.same_origin("not a url", base))


class ServerCheckTests(unittest.TestCase):
    """Is her page up? "localhost" costs a Python client two seconds per request on Windows when she listens on IPv4
    only (it tries ::1 first), so the window asks the number first."""

    def ask(self, base, up):
        asked = []

        class Answer:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def urlopen(url, timeout=None):
            asked.append(url)
            if url not in up:
                raise OSError("refused")
            return Answer()

        with mock.patch.object(pet, "urlopen", urlopen):
            return pet.reachable(base), asked

    def test_localhost_is_asked_by_number_first(self):
        self.assertEqual(self.ask("http://localhost:53000", {"http://127.0.0.1:53000/health"}),
                         (True, ["http://127.0.0.1:53000/health"]))
        self.assertEqual(self.ask("http://localhost/", {"http://127.0.0.1/health"}), (True, ["http://127.0.0.1/health"]))

    def test_the_name_is_still_asked_when_the_number_does_not_answer(self):
        self.assertEqual(self.ask("http://localhost:53000", {"http://localhost:53000/health"}),
                         (True, ["http://127.0.0.1:53000/health", "http://localhost:53000/health"]))

    def test_another_address_is_asked_as_given(self):
        self.assertEqual(self.ask("http://127.0.0.1:53010/", {"http://127.0.0.1:53010/health"}),
                         (True, ["http://127.0.0.1:53010/health"]))
        self.assertEqual(self.ask("http://my-pc.tail1234.ts.net", set()), (False, ["http://my-pc.tail1234.ts.net/health"]))

    def test_nobody_answers(self):
        self.assertEqual(self.ask("http://localhost:53000", set()),
                         (False, ["http://127.0.0.1:53000/health", "http://localhost:53000/health"]))
        self.assertFalse(pet.reachable("http://[half"))


class GeometryTests(unittest.TestCase):
    def test_round_trip_and_rejects(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pet-window" / "window.json"
            self.assertIsNone(pet.load_geometry(path))
            pet.save_geometry(path, {"x": -1200, "y": 40, "width": 320, "height": 560})
            self.assertEqual(pet.load_geometry(path), {"x": -1200, "y": 40, "width": 320, "height": 560})
            for bad in ({"x": 1, "y": 2, "width": 20, "height": 560}, {"x": 1, "y": 2, "width": 320},
                        {"x": "a", "y": 2, "width": 320, "height": 560}):
                path.write_text(json.dumps(bad), "utf-8")
                self.assertIsNone(pet.load_geometry(path), bad)

    def test_saver_writes_after_moves_and_on_flush(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "window.json"
            saver = pet.GeometrySaver(path, {"x": None, "y": None, "width": 320, "height": 560}, delay=60)
            saver.resized(330, 570)
            saver.flush()
            self.assertFalse(path.exists())              # no position yet (the window was centred by pywebview)
            saver.moved(100, 200)
            saver.flush()
            saver.timer.cancel()
            self.assertEqual(json.loads(path.read_text("utf-8")), {"x": 100, "y": 200, "width": 330, "height": 570})

    def test_zoom_keeps_her_feet_where_they_are(self):
        left, top, width, height = pet.zoomed((1000, 400, 320, 560), 1.25, (160, 240), 1400)
        self.assertEqual((width, height), (400, 700))
        self.assertEqual(top + height, 400 + 560)                    # same bottom edge
        self.assertEqual(left + width // 2, 1000 + 320 // 2)         # same centre line

    def test_zoom_limits(self):
        self.assertEqual(pet.zoomed((0, 0, 320, 560), 10, (160, 240), 1120)[3], 1120)    # the screen's height
        small = pet.zoomed((0, 0, 320, 560), 0.01, (160, 240), 1120)
        self.assertEqual(small[2:], (160, 280))                    # the narrower limit wins, the aspect stays


class LaunchPetTests(unittest.TestCase):
    def test_pet_check_names_the_install_command(self):
        with mock.patch.object(launch.importlib.util, "find_spec", return_value=None), \
                mock.patch.object(launch, "os", SimpleNamespace(name="nt")):
            level, detail = launch.pet_check()
        self.assertEqual(level, "err")
        self.assertIn("-m pip install -r " + os.path.join("brain", "requirements-pet.txt"), detail)
        self.assertIn("browser", detail)
        with mock.patch.object(launch.importlib.util, "find_spec", return_value=object()), \
                mock.patch.object(launch, "os", SimpleNamespace(name="nt")):
            self.assertEqual(launch.pet_check()[0], "ok")

    def test_pet_check_on_linux_checks_display_and_qt_webengine(self):
        # path: shown() names the Python by os.path.abspath on Linux when it is outside this folder (a venv's link)
        linux_os = lambda env: SimpleNamespace(name="posix", environ=env, path=os.path)

        # Headless Linux (no DISPLAY or WAYLAND_DISPLAY)
        with mock.patch.object(launch, "os", linux_os({})), \
                mock.patch.object(launch, "sys", SimpleNamespace(platform="linux", executable=sys.executable)):
            level, detail = launch.pet_check()
        self.assertEqual(level, "err")
        self.assertIn("DISPLAY", detail)
        self.assertIn("WAYLAND_DISPLAY", detail)
        self.assertIn("browser", detail)

        # Missing pywebview or Qt6 WebEngine
        for available in (
            set(),
            {"webview"},
            {"webview", "qtpy"},
            {"webview", "qtpy", "PyQt6"},
            {"qtpy", "PyQt6", "PyQt6.QtWebEngineWidgets"},
        ):
            with mock.patch.object(launch, "os", linux_os({"DISPLAY": ":0"})), \
                    mock.patch.object(launch, "sys", SimpleNamespace(platform="linux", executable=sys.executable)), \
                    mock.patch.object(launch.importlib.util, "find_spec",
                                      side_effect=lambda name, a=available: object() if name in a else None):
                level, detail = launch.pet_check()
            self.assertEqual(level, "err", available)
            self.assertIn("-m pip install -r " + os.path.join("brain", "requirements-pet.txt"), detail)
            self.assertIn("browser", detail)

        # Installed on Wayland (PyQt6) and X11 (PySide6)
        for env, available in (
            ({"WAYLAND_DISPLAY": "wayland-1"}, {"webview", "qtpy", "PyQt6", "PyQt6.QtWebEngineWidgets"}),
            ({"DISPLAY": ":0"}, {"webview", "qtpy", "PySide6", "PySide6.QtWebEngineWidgets"}),
        ):
            with mock.patch.object(launch, "os", linux_os(env)), \
                    mock.patch.object(launch, "sys", SimpleNamespace(platform="linux", executable=sys.executable)), \
                    mock.patch.object(launch.importlib.util, "find_spec",
                                      side_effect=lambda name, a=available: object() if name in a else None):
                level, detail = launch.pet_check()
            self.assertEqual(level, "ok", (env, available))
            self.assertIn("Qt6 WebEngine", detail)

        # Unsupported platform (e.g., macOS)
        with mock.patch.object(launch, "os", linux_os({"DISPLAY": ":0"})), \
                mock.patch.object(launch, "sys", SimpleNamespace(platform="darwin", executable=sys.executable)):
            level, detail = launch.pet_check()
        self.assertEqual(level, "err")
        self.assertIn("Windows and Linux only", detail)

    def test_the_row_follows_the_window(self):
        window = launch.PetWindow("http://localhost:53000")
        self.assertEqual(window.cmd[-3:], [str(ROOT / "pet.py"), "--url", "http://localhost:53000"])
        self.assertEqual(window.cmd[0], sys.executable)
        self.assertEqual(window.light(0)[1], "off")                 # before speech is up: waiting, not a failure
        window.proc, window.state, window.started_by_me = SimpleNamespace(poll=lambda: None), "starting", True
        window.poll()
        self.assertEqual(window.state, "up")
        window.proc = SimpleNamespace(poll=lambda: 0, returncode=0)        # closed with its button
        window.poll()
        self.assertEqual(window.state, "off")
        self.assertIn("pet.py", window.detail)
        window.proc, window.state = SimpleNamespace(poll=lambda: 3, returncode=3), "up"
        window.poll()
        self.assertEqual(window.state, "failed")

    def test_the_row_starts_her_window_once_more_without_the_sandbox_when_chromium_stopped_it_for_want_of_one(self):
        # Linux only in the launcher (PET_SANDBOX_RETRY_HERE); played here with a stand-in for pet.py that says what
        # Chromium says and ends, unless QTWEBENGINE_DISABLE_SANDBOX is set ("always": it ends either way)
        pw = _load("openamika_pet_window_for_launch", ROOT / "speech" / "pet_window.py")
        self.assertEqual(launch.PET_SANDBOX_FAILED.pattern, pw.SANDBOX_FAILED.pattern)     # the two stay the same
        self.assertEqual(launch.PET_SANDBOX_RETRY, pw.SANDBOX_RETRY)
        self.assertFalse(launch.PET_SANDBOX_RETRY_HERE and sys.platform != "linux")
        fatal = ("[7:7:1213/083720.818519:FATAL:../../../qtwebengine/src/3rdparty/chromium/content/browser/zygote_host/"
                 "zygote_host_impl_linux.cc:128] No usable sandbox! If you are running on Ubuntu 23.10+ ...")
        clean = {key: value for key, value in os.environ.items()
                 if key not in ("QTWEBENGINE_DISABLE_SANDBOX", "QTWEBENGINE_CHROMIUM_FLAGS")}
        for always in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                stub = Path(tmp) / "stub.py"
                stub.write_text("import os, sys, time\n"
                                f"if {always} or not os.environ.get('QTWEBENGINE_DISABLE_SANDBOX'):\n"
                                f"    print({fatal!r}, flush=True)\n"
                                "    sys.exit(133)\n"
                                "time.sleep(60)\n", "utf-8")
                window = launch.PetWindow("http://localhost:53999")
                window.cmd, window.log = [sys.executable, str(stub)], Path(tmp) / "pet.log"
                window.log.write_text("--- an earlier window\nNo usable sandbox! (an older start's line)\n", "utf-8")
                with mock.patch.object(launch, "PET_SANDBOX_RETRY_HERE", True), \
                        mock.patch.object(launch, "LOGS", Path(tmp)), mock.patch.dict(os.environ, clean, clear=True):
                    window.start()
                    first = window.proc
                    try:
                        first.wait(30)
                        window.poll()
                        self.assertTrue(window.sandbox_retried)
                        self.assertEqual(window.env, {"QTWEBENGINE_DISABLE_SANDBOX": "1"})
                        self.assertIsNot(window.proc, first)
                        if always:
                            window.proc.wait(30)
                            window.poll()                                         # once only: then it is a failure
                            self.assertEqual(window.state, "failed")
                        else:
                            window.poll()
                            self.assertEqual(window.state, "up")
                    finally:
                        window.stop()
                said = window.log.read_text("utf-8")
                self.assertEqual(said.count("starting pet window"), 2, said)
                self.assertLess(said.index(fatal), said.index(launch.PET_SANDBOX_RETRY))
                self.assertLess(said.index(launch.PET_SANDBOX_RETRY), said.rindex("starting pet window"))
        # without that line, or with the sandbox off already, an ended window is not started again
        window = launch.PetWindow("http://localhost:53999")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(launch, "PET_SANDBOX_RETRY_HERE", True):
            window.log = Path(tmp) / "pet.log"
            window.log.write_text(fatal + "\n", "utf-8")
            window.log_from = len(fatal) + 1
            self.assertFalse(window.start_without_sandbox(133))                    # an older start's line only
            window.log_from, window.env = 0, {"QTWEBENGINE_DISABLE_SANDBOX": "1"}
            self.assertFalse(window.start_without_sandbox(133))
            window.env = {}
            self.assertFalse(window.start_without_sandbox(0))                      # closed with its button
        with mock.patch.object(launch, "PET_SANDBOX_RETRY_HERE", False):
            self.assertFalse(window.start_without_sandbox(133))                    # Windows: started once

    def test_page_opener_opens_the_pet_instead_of_the_browser(self):
        opened = []
        page = launch.PageOpener("http://localhost:53000", SimpleNamespace(state="up"), opener=opened.append)
        self.assertTrue(page.check())
        self.assertEqual(opened, ["http://localhost:53000"])

    def test_stopped_with_the_rest(self):
        self.assertIn("pet.py", launch.CORE_SCRIPTS)                # grace cleanup of an earlier instance
        stop = (ROOT / "Stop_OpenAmika.ps1").read_text("utf-8-sig")
        self.assertIn("(Join-Path $root 'pet.py')", stop)


class LinuxQtBehaviorTests(unittest.TestCase):
    """Linux Qt6 WebEngine helpers (PetApi.zoom, placed_linux, prepare_linux) with fake qtpy modules."""

    @staticmethod
    def _fake_qt(screens, primary=None):
        class FakeRect:
            def __init__(self, x, y, w, h):
                self._r = (x, y, w, h)

            def x(self):
                return self._r[0]

            def y(self):
                return self._r[1]

            def width(self):
                return self._r[2]

            def height(self):
                return self._r[3]

            def contains(self, px, py):
                x, y, w, h = self._r
                return x <= px < x + w and y <= py < y + h

        class FakeScreen:
            def __init__(self, geom, avail=None):
                self._geom = FakeRect(*geom)
                self._avail = FakeRect(*(avail or geom))

            def geometry(self):
                return self._geom

            def availableGeometry(self):
                return self._avail

        built_screens = [FakeScreen(*s) for s in screens]
        built_primary = built_screens[primary] if primary is not None else None

        class FakeSignalInstance:
            def __init__(self):
                self.connections = []

            def connect(self, slot, conn_type=None):
                self.connections.append((slot, conn_type))

            def disconnect(self, slot=None):             # PyQt: without a slot, every one; none connected: TypeError
                if not self.connections:
                    raise TypeError("disconnect() failed between 'signal' and all its connections")
                self.connections = [c for c in self.connections if slot is not None and c[0] is not slot]

            def emit(self, *args):
                for slot, _ in list(self.connections):
                    slot(*args)

        class FakeSignalDescriptor:
            def __init__(self, *_types):
                self._attr = None

            def __set_name__(self, _owner, name):
                self._attr = f"_sig_{name}"

            def __get__(self, obj, _owner=None):
                if obj is None:
                    return self
                sig = obj.__dict__.get(self._attr)
                if sig is None:
                    sig = FakeSignalInstance()
                    obj.__dict__[self._attr] = sig
                return sig

        class FakeQObject:
            def __init__(self, parent=None):
                self.parent = parent

        class FakeQApplication:
            @staticmethod
            def instance():
                return SimpleNamespace(screens=lambda: built_screens, primaryScreen=lambda: built_primary) \
                    if built_screens or built_primary is not None else None

            @staticmethod
            def primaryScreen():
                return built_primary

        class FakeQWidget:
            @staticmethod
            def screen(widget):
                return getattr(widget, "_qt_screen", None)

        qt_core = SimpleNamespace(
            QObject=FakeQObject,
            Signal=FakeSignalDescriptor,
            QUrl=lambda value: SimpleNamespace(toString=lambda: value, raw=value),
            Qt=SimpleNamespace(
                WindowType=SimpleNamespace(FramelessWindowHint=0x1, WindowStaysOnTopHint=0x2),
                WidgetAttribute=SimpleNamespace(WA_TranslucentBackground=10, WA_OpaquePaintEvent=11),
                ConnectionType=SimpleNamespace(QueuedConnection="queued"),
            ),
        )
        qt_gui = SimpleNamespace(QColor=lambda r, g, b, a=255: (r, g, b, a))
        qt_webengine_widgets = SimpleNamespace(
            QWebEnginePage=SimpleNamespace(
                Feature=SimpleNamespace(MediaAudioCapture="audio", MediaVideoCapture="video"),
                PermissionPolicy=SimpleNamespace(PermissionGrantedByUser="grant", PermissionDeniedByUser="deny"),
            )
        )
        qt_webengine_core = SimpleNamespace(
            QWebEnginePermission=SimpleNamespace(PermissionType=SimpleNamespace(MediaAudioCapture="perm_audio",
                                                                                MediaVideoCapture="perm_video"))
        )
        qt_widgets = SimpleNamespace(QApplication=FakeQApplication, QWidget=FakeQWidget)
        qtpy_pkg = SimpleNamespace(
            QtCore=qt_core,
            QtGui=qt_gui,
            QtWebEngineWidgets=qt_webengine_widgets,
            QtWebEngineCore=qt_webengine_core,
            QtWidgets=qt_widgets,
        )
        modules = {
            "qtpy": qtpy_pkg,
            "qtpy.QtCore": qt_core,
            "qtpy.QtGui": qt_gui,
            "qtpy.QtWebEngineWidgets": qt_webengine_widgets,
            "qtpy.QtWebEngineCore": qt_webengine_core,
            "qtpy.QtWidgets": qt_widgets,
        }
        return modules, built_screens, FakeSignalInstance

    def test_pet_api_zoom_dispatches_to_qt_callback_and_validates_factor(self):
        seen = []
        api = pet.PetApi("http://localhost:53000")
        api._zoom_qt = seen.append
        api._hwnd = 12345
        with mock.patch.object(pet, "_user32", side_effect=AssertionError("Win32 zoom must not run on Qt")):
            api.zoom(1.25)
            api.zoom("0.85")
            api.zoom("not-a-number")
            api.zoom(None)
        self.assertEqual(seen, [1.25, 0.85])

        # Without _zoom_qt or _hwnd, zoom is a quiet no-op
        idle = pet.PetApi("http://localhost:53000")
        with mock.patch.object(pet, "_user32", side_effect=AssertionError("should not touch Win32 without hwnd")):
            idle.zoom(1.1)

    def test_placed_linux_keeps_on_screen_geometry_and_falls_back_to_primary(self):
        modules, _, _ = self._fake_qt(
            screens=[((0, 0, 1920, 1080), (0, 30, 1920, 1050)), ((1920, 0, 1280, 720),)],
            primary=0,
        )
        with mock.patch.dict(sys.modules, modules):
            saved = {"x": 2100, "y": 100, "width": 320, "height": 560}
            self.assertEqual(pet.placed_linux(saved), saved)
            off_screen = {"x": 5000, "y": 5000, "width": 320, "height": 560}
            expected_default = {
                "x": 0 + 1920 - pet.DEFAULT_SIZE[0] - pet.MARGIN,
                "y": 30 + 1050 - pet.DEFAULT_SIZE[1] - pet.MARGIN,
                "width": pet.DEFAULT_SIZE[0],
                "height": pet.DEFAULT_SIZE[1],
            }
            self.assertEqual(pet.placed_linux(off_screen), expected_default)
            self.assertEqual(pet.placed_linux(None), expected_default)

        empty_modules, _, _ = self._fake_qt(screens=[], primary=None)
        with mock.patch.dict(sys.modules, empty_modules):
            self.assertEqual(pet.placed_linux(None), {"x": None, "y": None, "width": 320, "height": 560})

    def test_prepare_linux_transparency_permissions_and_queued_zoom(self):
        modules, screens, FakeSignalInstance = self._fake_qt(
            screens=[((0, 0, 1920, 1080), (0, 40, 1920, 1000))],
            primary=0,
        )
        decisions = []
        granted_perms = []

        class FakePerm:
            def __init__(self, url, ptype):
                self.url, self.ptype = url, ptype

            def isValid(self):
                return True

            def grant(self):
                granted_perms.append((self.url.toString(), self.ptype))

        class FakeProfile:
            PersistentPermissionsPolicy = SimpleNamespace(AskEveryTime="ask every time", StoreOnDisk="store on disk")

            def __init__(self):
                self.cache, self.query_error = "/home/me/.cache/pet/QtWebEngine/pywebview", None
                self.policy = self.PersistentPermissionsPolicy.StoreOnDisk

            def setPersistentPermissionsPolicy(self, policy):
                self.policy = policy

            def cachePath(self):
                return self.cache

            def setCachePath(self, path):
                self.cache = path

            def queryPermission(self, url, ptype):
                if self.query_error:
                    raise self.query_error
                return FakePerm(url, ptype)

        class FakePage:
            def __init__(self, modern=False):
                self.bg = None
                self._profile = FakeProfile()
                self.featurePermissionRequested = FakeSignalInstance()
                self.onFeaturePermissionRequested = mock.Mock()
                self.featurePermissionRequested.connect(self.onFeaturePermissionRequested)
                if modern:                                   # Qt 6.8+: QWebEnginePage.permissionRequested
                    self.permissionRequested = FakeSignalInstance()

            def setBackgroundColor(self, color):
                self.bg = color

            def setFeaturePermission(self, origin, feature, policy):
                decisions.append((origin.toString(), feature, policy))

            def profile(self):
                return self._profile

        class FakeView:
            def __init__(self, modern=False):
                self.attrs = {}
                self.stylesheet = None
                self._page = FakePage(modern)
                self.urls = []

            def setAttribute(self, attr, value):
                self.attrs[attr] = value

            def setStyleSheet(self, css):
                self.stylesheet = css

            def setUrl(self, url):
                self.urls.append(url.toString())

            def page(self):
                return self._page

        class FakeForm:
            def __init__(self, modern=False):
                self._flags = 0
                self.attrs = {}
                self.geom = [0, 0, 320, 560]
                self.webview = FakeView(modern)
                self._qt_screen = screens[0]
                self.screen = "shadowed-qrect-attribute"   # mirrors pywebview BrowserView.screen shadow
                self.moves, self.move_ok = [], True

            def windowHandle(self):                          # QWindow: the desktop moves her while the button is held
                return SimpleNamespace(startSystemMove=lambda: self.moves.append("system move") or self.move_ok)

            def windowFlags(self):
                return self._flags

            def setWindowFlags(self, flags):
                self._flags = flags

            def setAttribute(self, attr, value):
                self.attrs[attr] = value

            def resize(self, w, h):
                self.geom[2], self.geom[3] = w, h

            def move(self, x, y):
                self.geom[0], self.geom[1] = x, y

            def setGeometry(self, x, y, w, h):
                self.geom = [x, y, w, h]

            def x(self):
                return self.geom[0]

            def y(self):
                return self.geom[1]

            def width(self):
                return self.geom[2]

            def height(self):
                return self.geom[3]

        base = "http://localhost:53000"
        form = FakeForm()
        window = SimpleNamespace(native=form)
        api = pet.PetApiLinux(base, audio={"mic": "USB Mic", "speaker": ""})
        with tempfile.TemporaryDirectory() as tmp:
            saver = pet.GeometrySaver(Path(tmp) / "window.json", {"x": None, "y": None, "width": 320, "height": 560})
            with mock.patch.dict(sys.modules, modules):
                pet.prepare_linux(window, api, base, None, saver)
                # Window flags, transparency attributes, and page background
                self.assertEqual(form._flags, 0x1 | 0x2)
                self.assertTrue(form.attrs[10])
                self.assertTrue(form.webview.attrs[10])
                self.assertFalse(form.webview.attrs[11])
                self.assertEqual(form.webview.stylesheet, "background: transparent;")
                self.assertEqual(form.webview.page().bg, (0, 0, 0, 0))

                # Default pywebview handler was disconnected; strict same-origin mic only remains
                page = form.webview.page()
                handlers = [slot for slot, _ in page.featurePermissionRequested.connections]
                self.assertNotIn(page.onFeaturePermissionRequested, handlers)
                self.assertEqual(handlers, [form._pet_on_permission])

                url, said = modules["qtpy.QtCore"].QUrl, io.StringIO()
                with contextlib.redirect_stderr(said):
                    page.featurePermissionRequested.emit(url("http://localhost:53000/use?pet=1"), "audio")
                    page.featurePermissionRequested.emit(url("http://localhost:53000/use?pet=1"), "video")
                    page.featurePermissionRequested.emit(url("http://localhost:53001/use?pet=1"), "audio")
                    page.featurePermissionRequested.emit(url("https://localhost:53000/use?pet=1"), "audio")
                    page.featurePermissionRequested.emit(url("http://127.0.0.1:53000/use?pet=1"), "audio")
                    page.featurePermissionRequested.emit(url("http://pages.example/use?pet=1"), "audio")
                # pet.log names each request and her rule's answer (linux-check's pet job reads these lines)
                refused = "refused (her window gives the microphone to her own page only)"
                self.assertEqual(said.getvalue().splitlines(), [
                    "pet: http://localhost:53000/use?pet=1 asked for audio: allowed",
                    f"pet: http://localhost:53000/use?pet=1 asked for video: {refused}",
                    f"pet: http://localhost:53001/use?pet=1 asked for audio: {refused}",
                    f"pet: https://localhost:53000/use?pet=1 asked for audio: {refused}",
                    f"pet: http://127.0.0.1:53000/use?pet=1 asked for audio: {refused}",
                    f"pet: http://pages.example/use?pet=1 asked for audio: {refused}",
                ])
                self.assertEqual(decisions, [
                    ("http://localhost:53000/use?pet=1", "audio", "grant"),
                    ("http://localhost:53000/use?pet=1", "video", "deny"),
                    ("http://localhost:53001/use?pet=1", "audio", "deny"),
                    ("https://localhost:53000/use?pet=1", "audio", "deny"),
                    ("http://127.0.0.1:53000/use?pet=1", "audio", "deny"),
                    ("http://pages.example/use?pet=1", "audio", "deny"),
                ])
                page.onFeaturePermissionRequested.assert_not_called()

                # Audio handover pre-granted same-origin MediaAudioCapture
                self.assertEqual(granted_perms, [(base, "perm_audio")])

                # QueuedConnection zoomer uses QWidget.screen(form) and updates geometry around bottom centre
                self.assertEqual(api._zoomer.trigger.connections[0][1], "queued")
                before = tuple(form.geom)
                api.zoom(1.25)
                expected = list(pet.zoomed(before, 1.25, pet.MIN_SIZE, 1000))
                self.assertEqual(form.geom, expected)

                # dragging her: start_move asks the Qt thread (queued) to let the desktop move the window
                self.assertEqual(api._mover.trigger.connections[0][1], "queued")
                self.assertTrue(api.start_move())
                self.assertEqual(form.moves, ["system move"])
                form.move_ok = False                         # a desktop that cannot (no _NET_WM_MOVERESIZE, say)
                self.assertFalse(api.start_move())

                # her HTTP cache in her own folder, and her page asked for again after the change
                self.assertEqual(page.profile().cachePath(), str(pet.PROFILE / "http-cache"))
                self.assertEqual(form.webview.urls, ["http://localhost:53000/use?pet=1"])

                # Qt keeps no permission answer for later: her rule is asked every time
                self.assertEqual(page.profile().policy, "ask every time")
                self.assertFalse(pet.ask_every_time(SimpleNamespace(setCachePath=None)))   # a Qt before 6.8

        # Chromium was started with its automatic media grant after all (the person's own variable, or a pywebview
        # that adds it another way): her log says that the microphone rule does not hold in this window
        for flags, warned in (("--use-fake-device-for-media-stream", False), (pet.FAKE_MEDIA_UI + " --x", True)):
            said, start = io.StringIO(), {"x": None, "y": None, "width": 320, "height": 560}
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, modules), \
                    mock.patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": flags}), \
                    contextlib.redirect_stderr(said):
                saver = pet.GeometrySaver(Path(tmp) / "window.json", start)
                plain = pet.PetApi(base)
                pet.prepare_linux(SimpleNamespace(native=FakeForm()), plain, base, None, saver)
            self.assertEqual(pet.FAKE_MEDIA_UI in said.getvalue(), warned, said.getvalue())
            self.assertFalse(hasattr(plain, "_move_qt"))     # Windows' PetApi gains nothing

        # Qt 6.8 and later: the rule answers QWebEnginePermission requests, and nothing is left on the old signal
        class FakePermission:
            def __init__(self, origin, ptype):
                self.origin_url, self.ptype = modules["qtpy.QtCore"].QUrl(origin), ptype

            def origin(self):
                return self.origin_url

            def permissionType(self):
                return self.ptype

            def grant(self):
                answers.append((self.origin_url.toString(), self.ptype, "grant"))

            def deny(self):
                answers.append((self.origin_url.toString(), self.ptype, "deny"))

        answers, decisions[:] = [], []
        form = FakeForm(modern=True)
        form.webview.page().profile().cache = str(pet.PROFILE / "http-cache")    # set already: not asked again
        api = pet.PetApiLinux(base, audio={"mic": "USB Mic", "speaker": ""})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, modules):
            saver = pet.GeometrySaver(Path(tmp) / "window.json", {"x": None, "y": None, "width": 320, "height": 560})
            pet.prepare_linux(SimpleNamespace(native=form), api, base, None, saver)
        page = form.webview.page()
        self.assertEqual(page.featurePermissionRequested.connections, [])
        self.assertEqual([slot for slot, _ in page.permissionRequested.connections], [form._pet_on_permission])
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            for origin, ptype in (("http://localhost:53000", "perm_audio"), ("http://localhost:53000", "perm_video"),
                                  ("http://127.0.0.1:53000", "perm_audio"), ("http://pages.example", "perm_audio")):
                page.permissionRequested.emit(FakePermission(origin, ptype))
        self.assertEqual(answers, [("http://localhost:53000", "perm_audio", "grant"),
                                   ("http://localhost:53000", "perm_video", "deny"),
                                   ("http://127.0.0.1:53000", "perm_audio", "deny"),
                                   ("http://pages.example", "perm_audio", "deny")])
        refused = "refused (her window gives the microphone to her own page only)"
        self.assertEqual(said.getvalue().splitlines(), [
            "pet: http://localhost:53000 asked for perm_audio: allowed",
            f"pet: http://localhost:53000 asked for perm_video: {refused}",
            f"pet: http://127.0.0.1:53000 asked for perm_audio: {refused}",
            f"pet: http://pages.example asked for perm_audio: {refused}"])
        # Qt's enum members carry their name (PyQt6: QWebEnginePermission.PermissionType.MediaVideoCapture.name)
        self.assertEqual(pet.permission_line("http://localhost:53000", SimpleNamespace(name="MediaVideoCapture"), False),
                         f"pet: http://localhost:53000 asked for MediaVideoCapture: {refused}")
        self.assertEqual(pet.permission_line("", "audio", True), "pet: a page asked for audio: allowed")
        # a log that cannot be written does not reach Qt (an exception in a slot ends PyQt's process)
        with mock.patch.object(pet, "permission_line", side_effect=ValueError("I/O operation on closed file")):
            page.permissionRequested.emit(FakePermission("http://localhost:53000", "perm_audio"))
        self.assertEqual(answers[-1], ("http://localhost:53000", "perm_audio", "grant"))
        self.assertEqual(decisions, [])
        page.onFeaturePermissionRequested.assert_not_called()
        self.assertEqual(form.webview.urls, [])

        # the audio hand-over cannot allow her microphone ahead: her page is told, and the log says why
        form, said = FakeForm(modern=True), io.StringIO()
        form.webview.page().profile().query_error = RuntimeError("no permission store")
        api = pet.PetApiLinux(base, audio={"mic": "USB Mic", "speaker": ""})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, modules), \
                contextlib.redirect_stderr(said):
            saver = pet.GeometrySaver(Path(tmp) / "window.json", {"x": None, "y": None, "width": 320, "height": 560})
            pet.prepare_linux(SimpleNamespace(native=form), api, base, None, saver)
        self.assertIn("could not be allowed ahead of the audio hand-over (RuntimeError: no permission store)",
                      said.getvalue())
        self.assertEqual(api.handover()["audio_error"], "The desktop window could not access your audio device list.")

    def test_start_move_says_no_when_the_qt_thread_does_not_answer_or_fails(self):
        api = pet.PetApiLinux("http://localhost:53000")
        self.assertFalse(api.start_move())                   # before her window exists
        api._MOVE_WAIT_S, api._move_qt = 0.05, lambda answer: None
        self.assertFalse(api.start_move())

        def fails(answer):
            answer["error"] = "RuntimeError: wrapped C/C++ object has been deleted"
            answer["done"].set()
        api._move_qt, said = fails, io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertFalse(api.start_move())
        self.assertIn("could not move her window (RuntimeError", said.getvalue())


class QtPlatformTests(unittest.TestCase):
    """Linux: on GNOME's and KDE Plasma's Wayland session her window runs through XWayland, where it may stay on top
    and say where it opens; everywhere else Qt chooses as it would."""

    def test_gnome_and_kde_on_wayland_run_her_window_through_xwayland(self):
        for desktop, name in (("ubuntu:GNOME", "GNOME"), ("GNOME", "GNOME"), ("pop:GNOME", "GNOME"),
                              ("KDE", "KDE Plasma")):
            env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": desktop}
            said = pet.qt_platform(env)
            self.assertEqual(env["QT_QPA_PLATFORM"], "xcb;wayland", desktop)
            self.assertIn(f"{name} on Wayland", said)
            self.assertIn("QT_QPA_PLATFORM=wayland keeps it native", said)

    def test_everything_else_stays_as_qt_would_choose(self):
        for env in ({"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "Hyprland"},
                    {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "sway"},
                    {"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"},          # no XWayland
                    {"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "GNOME"},                          # an X11 session
                    {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "GNOME",
                     "QT_QPA_PLATFORM": "wayland"}):                                           # the person's own
            before = dict(env)
            self.assertIsNone(pet.qt_platform(env), env)
            self.assertEqual(env, before)

    def test_an_x11_desktop_without_a_compositor_is_named_in_her_log(self):
        x11 = {"DISPLAY": ":0"}
        said = pet.compositor_warning(x11, compositor=lambda: False)
        self.assertIn("no compositor runs on this X11 desktop", said)
        for env, compositor in ((x11, lambda: True), (x11, lambda: None),                  # one runs; cannot ask
                                ({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, lambda: False),   # XWayland
                                ({"DISPLAY": ":0", "QT_QPA_PLATFORM": "wayland"}, lambda: False), ({}, lambda: False)):
            self.assertIsNone(pet.compositor_warning(env, compositor=compositor), env)
        self.assertIsNotNone(pet.compositor_warning({"DISPLAY": ":0", "QT_QPA_PLATFORM": "xcb"}, lambda: False))
        self.assertIsNone(pet.x11_compositor("libOpenAmika-no-such-library.so.0"))          # nothing to ask


class MediaRequestTests(unittest.TestCase):
    """Linux: pywebview's Qt backend appends Chromium's automatic media grant to QTWEBENGINE_CHROMIUM_FLAGS before it
    starts the engine; pet.keep_media_requests_asked() keeps that one switch out, so prepare_linux()'s rule is asked."""

    @staticmethod
    def fake_pywebview(env, qt_loaded=False):
        def environ_append(key, *values, sep=" "):          # pywebview 6.2.1's webview/util.py, on `env`
            values = list(values)
            existing = env.get(key, "")
            if existing:
                values = [existing] + values
            env[key] = sep.join(values)

        util = types.ModuleType("webview.util")
        util.environ_append = environ_append
        package = types.ModuleType("webview")
        package.util = util
        modules = {"webview": package, "webview.util": util}
        if qt_loaded:
            qt = types.ModuleType("webview.platforms.qt")
            qt.environ_append = environ_append
            modules["webview.platforms.qt"] = qt
        return modules

    def test_the_switch_is_kept_out_of_what_qt_py_appends(self):
        env = {"QTWEBENGINE_CHROMIUM_FLAGS": "--use-fake-device-for-media-stream"}     # the person's own: kept
        with mock.patch.dict(sys.modules, self.fake_pywebview(env)):
            pet.keep_media_requests_asked()
            pet.keep_media_requests_asked()                                           # twice: still one filter
            qt = {}
            exec("from webview.util import environ_append", qt)    # what webview/platforms/qt.py does on import
            qt["environ_append"]("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox", "--no-sandbox")   # Arch, at import
            qt["environ_append"]("QTWEBENGINE_CHROMIUM_FLAGS", pet.FAKE_MEDIA_UI,                # BrowserView
                                 "--enable-features=AutoplayIgnoreWebAudio")
            qt["environ_append"]("QTWEBENGINE_CHROMIUM_FLAGS", pet.FAKE_MEDIA_UI)
            qt["environ_append"]("SOMETHING_ELSE", pet.FAKE_MEDIA_UI)
        self.assertEqual(env["QTWEBENGINE_CHROMIUM_FLAGS"], "--use-fake-device-for-media-stream --no-sandbox "
                                                            "--no-sandbox --enable-features=AutoplayIgnoreWebAudio")
        self.assertEqual(env["SOMETHING_ELSE"], pet.FAKE_MEDIA_UI)

    def test_a_qt_backend_imported_already_is_filtered_too(self):
        env = {}
        modules = self.fake_pywebview(env, qt_loaded=True)
        with mock.patch.dict(sys.modules, modules):
            pet.keep_media_requests_asked()
            modules["webview.platforms.qt"].environ_append("QTWEBENGINE_CHROMIUM_FLAGS", pet.FAKE_MEDIA_UI, "--x")
        self.assertEqual(env, {"QTWEBENGINE_CHROMIUM_FLAGS": "--x"})

    @unittest.skipUnless(importlib.util.find_spec("webview"), "pywebview is not installed in this Python")
    def test_the_installed_pywebview_adds_the_switch_the_way_the_filter_expects(self):
        # read, not imported: its Qt backend takes environ_append by name from webview.util and appends the switch
        # with it; a pywebview that adds it another way needs a new filter (prepare_linux would then say so)
        folder = Path(importlib.util.find_spec("webview").origin).parent
        source = (folder / "platforms" / "qt.py").read_text("utf-8")
        self.assertRegex(source, r"from webview\.util import \([^)]*\benviron_append\b")
        call = source[source.index(pet.FAKE_MEDIA_UI) - 200:source.index(pet.FAKE_MEDIA_UI)]
        self.assertIn("environ_append(", call)
        self.assertEqual(source.count(pet.FAKE_MEDIA_UI), 1)


class SandboxTests(unittest.TestCase):
    """Linux: Chromium's sandbox where the kernel keeps user namespaces from a program without a profile of its own
    (Ubuntu 23.10 and later) or from every unprivileged program. pet.py never switches it off; with her AppArmor
    profiles installed her window's Python goes under hers: pet.py executes scripts/pet_apparmor.sh with its own
    command line, so that the kernel puts it under the profile that names that file's path and the Python the script
    runs keeps it, or where it cannot, asks AppArmor for it. linux-check's pet job measures each case on Ubuntu 24.04
    and 26.04 (the seccomp filter and the namespace layer in /proc, the labels in attr/current, AppArmor's kernel
    log)."""

    PROCESS = PurePosixPath("/home/me/Amika/envs/brain/lib/python3.12/site-packages/PyQt6/Qt6/libexec/"
                            "QtWebEngineProcess")
    RESTRICTED = {"apparmor_restrict_unprivileged_userns": "1"}
    STRICTER = {**RESTRICTED, "apparmor_restrict_unprivileged_unconfined": "1"}
    CLOSED = ("scripts/pet_apparmor.sh may not be executed: it has no executable bit (chmod +x "
              "scripts/pet_apparmor.sh), or her folder is mounted noexec")

    def enter(self, knobs=RESTRICTED, env=None, label="unconfined", installed=True, process=PROCESS, refuse=None,
              restart_fails=None, closed=None, script_fails=None):
        """enter_apparmor_profile() with stand-ins; returns (its line, the env after it, what it asked for), and keeps
        the lines it said before an exec in self.said. closed: what script_closed() answers (None: the way is open)."""
        env = {} if env is None else env
        asked, self.said = [], []

        def change(name):
            asked.append(("exec", name))
            if refuse:
                raise refuse

        def restart():
            asked.append(("start again", dict(env)))
            if restart_fails:
                raise restart_fails

        def through():
            asked.append(("through the script", dict(env)))
            if script_fails:
                raise script_fails
        said = pet.enter_apparmor_profile(env, knob=lambda path: knobs.get(Path(path).name), label=lambda: label,
                                          process=lambda e: process,
                                          installed=lambda found: asked.append(("installed?", found)) or installed,
                                          change=change, restart=restart, closed=lambda: closed, through=through,
                                          say=self.said.append)
        return said, env, asked

    def test_with_her_profiles_installed_pet_py_goes_through_its_script(self):
        name = pet.instance_name()
        env = {"PWD": "/home/me/Amika", "KEEP": "1"}
        said, env, asked = self.enter(env=env)
        self.assertEqual((said, self.said), (None, []))
        shell = json.dumps({"PWD": "/home/me/Amika", "OLDPWD": None, "SHLVL": None, "_": None})
        self.assertEqual(asked, [("installed?", self.PROCESS),
                                 ("through the script", {"PWD": "/home/me/Amika", "KEEP": "1",
                                                         pet.APPARMOR_ONCE: "path", pet.APPARMOR_SHELL: shell})])
        # after the exec the kernel's label says so, and the markers are gone (her QtWebEngineProcess gets neither)
        for knobs in (self.RESTRICTED, self.STRICTER):                  # nothing asks AppArmor: no stack either way
            said, after, asked = self.enter(knobs=knobs, env=dict(env), label=f"{name} (unconfined)")
            self.assertEqual((after, asked), ({"PWD": "/home/me/Amika", "KEEP": "1"}, []))
            self.assertIn(f"her window runs under her AppArmor profile {name} (the kernel put it under it by the path "
                          "of scripts/pet_apparmor.sh, which pet.py executed with its own command line), which lets "
                          "it make", said)
        said, _, asked = self.enter(label=f"{name} (unconfined)")                   # started under it: nothing to do
        self.assertIn("(it was started under it)", said)
        self.assertEqual(asked, [])

    def test_what_sh_sets_on_the_way_goes_back_as_it_was(self):
        # dash sets PWD to the folder it runs in, bash also OLDPWD, SHLVL and _: her window's programs get the
        # environment pet.py was started with, a variable that was not there included
        name = pet.instance_name()
        _, env, _ = self.enter(env={"PWD": "/somewhere/stale", "SHLVL": "2", "KEEP": "1"})
        env.update(PWD="/home/me/Amika", OLDPWD="/home/me", SHLVL="3", _="/home/me/Amika/envs/brain/bin/python")
        said, after, asked = self.enter(env=env, label=f"{name} (unconfined)")
        self.assertEqual((after, asked), ({"PWD": "/somewhere/stale", "SHLVL": "2", "KEEP": "1"}, []))
        # also before the request that follows a script that gave no profile: its exec gets them as they were
        _, env, _ = self.enter(env={"KEEP": "1"})
        env.update(PWD="/home/me/Amika")
        said, after, asked = self.enter(env=env)
        self.assertEqual(asked, [("exec", name), ("start again", {"KEEP": "1", pet.APPARMOR_ONCE: "path request"})])
        # a marker that cannot be read changes nothing
        said, after, _ = self.enter(env={"PWD": "/x", pet.APPARMOR_SHELL: "{not json", pet.APPARMOR_ONCE: "path"},
                                    label=f"{name} (unconfined)")
        self.assertEqual(after, {"PWD": "/x"})

    def test_an_exec_of_the_script_the_kernel_refused_goes_to_the_request(self):
        name = pet.instance_name()
        said, env, asked = self.enter(env={"KEEP": "1"}, script_fails=OSError(13, "Permission denied"))
        self.assertEqual(env, {"KEEP": "1", pet.APPARMOR_ONCE: "request"})              # the script's markers went
        self.assertEqual(asked[-1], ("start again", {"KEEP": "1", pet.APPARMOR_ONCE: "request"}))
        self.assertEqual(self.said, ["pet: pet.py cannot execute scripts/pet_apparmor.sh here (executing it failed: "
                                     f"Permission denied), so it asks AppArmor for her profile {name} by its name "
                                     "instead."])

    def test_where_the_script_way_is_closed_it_asks_apparmor_for_the_profile(self):
        name = pet.instance_name()
        said, env, asked = self.enter(closed=self.CLOSED)
        self.assertIsNone(said)
        self.assertEqual(asked, [("installed?", self.PROCESS), ("exec", name),
                                 ("start again", {pet.APPARMOR_ONCE: "request"})])
        self.assertEqual(self.said, [f"pet: pet.py cannot execute scripts/pet_apparmor.sh here ({self.CLOSED}), so it "
                                     f"asks AppArmor for her profile {name} by its name instead."])
        said, after, asked = self.enter(env=dict(env), label=f"{name} (unconfined)")      # the setting at 0
        self.assertEqual((after, asked), ({}, []))
        self.assertIn(f"profile {name} (pet.py asked AppArmor for it and started itself again under it)", said)
        stack = f"{name}//&unconfined (unconfined)"                                # the setting at 1, as measured
        said, after, asked = self.enter(knobs=self.STRICTER, env=dict(env), label=stack)
        self.assertEqual((after, asked), ({}, []))
        self.assertIn(f'started itself again, but it runs as "{stack}"; kernel.apparmor_restrict_unprivileged_unconfined'
                      " = 1 here, so AppArmor stacked the profile on the unconfined program that asked for it instead "
                      "of moving it under it: her window goes on as it is.", said)

    def test_when_the_script_gives_no_profile_it_asks_once_then_stops(self):
        name = pet.instance_name()
        said, env, asked = self.enter(env={pet.APPARMOR_ONCE: "path"})
        self.assertIsNone(said)
        self.assertEqual(asked, [("exec", name), ("start again", {pet.APPARMOR_ONCE: "path request"})])
        self.assertEqual(self.said, ["pet: pet.py executed scripts/pet_apparmor.sh so that the kernel would put her "
                                     f"window under her AppArmor profile {name} by that file's path, but it runs as "
                                     '"unconfined" (the profiles AppArmor has loaded may not name this file), so it '
                                     "asks AppArmor for that profile by its name."])
        said, env, asked = self.enter(env=env)
        self.assertEqual((env, asked), ({}, []))                                    # never a third exec
        self.assertIn('started itself again, but it runs as "unconfined"', said)
        said, env, asked = self.enter(env={pet.APPARMOR_ONCE: "path"}, label="snap.firefox.firefox (enforce)")
        self.assertEqual((env, asked), ({}, []))
        self.assertIn('by that file\'s path, but it runs as "snap.firefox.firefox (enforce)": her window goes on', said)

    def test_one_attempt_only(self):
        said, env, asked = self.enter(env={pet.APPARMOR_ONCE: "request"}, label="unconfined")
        self.assertEqual((env, asked), ({}, []))                                    # never a second exec
        self.assertIn('started itself again, but it runs as "unconfined"', said)
        self.assertIn("her window goes on as it is", said)
        said, _, _ = self.enter(env={pet.APPARMOR_ONCE: "request"}, label="unconfined", knobs=self.STRICTER)
        self.assertIn("kernel.apparmor_restrict_unprivileged_unconfined = 1 here", said)

    def test_a_refused_request_costs_nothing(self):
        said, env, asked = self.enter(refuse=FileNotFoundError(2, "No such file or directory"), closed=self.CLOSED)
        self.assertEqual((env, [a[0] for a in asked]), ({}, ["installed?", "exec"]))       # no exec of pet.py
        self.assertIn("AppArmor has not loaded them, so her window runs without them", said)
        self.assertIn('"sudo apparmor_parser -r /etc/apparmor.d/openamika-pet"', said)
        said, env, asked = self.enter(refuse=PermissionError(1, "Operation not permitted"), knobs=self.STRICTER,
                                      closed=self.CLOSED)
        self.assertEqual(env, {})
        self.assertIn("AppArmor refused to run her window under hers (Operation not permitted; "
                      "kernel.apparmor_restrict_unprivileged_unconfined = 1 here", said)
        said, env, asked = self.enter(restart_fails=OSError(8, "Exec format error"), closed=self.CLOSED)
        self.assertEqual(env, {})
        self.assertIn("could not start itself again under her AppArmor profile", said)

    def test_nothing_to_do_without_the_restriction_a_profile_or_an_unconfined_process(self):
        for knobs, label, installed, process in (
                ({}, "unconfined", True, self.PROCESS),                                # no restriction
                ({"apparmor_restrict_unprivileged_userns": "0"}, "unconfined", True, self.PROCESS),
                (self.RESTRICTED, "unconfined", False, self.PROCESS),                  # no profiles installed
                (self.RESTRICTED, "unconfined", True, None),                           # no Qt WebEngine to name
                (self.RESTRICTED, "snap.firefox.firefox (enforce)", True, self.PROCESS),   # someone else's
                (self.RESTRICTED, None, True, self.PROCESS)):                          # AppArmor cannot be read
            said, env, asked = self.enter(knobs=knobs, label=label, installed=installed, process=process)
            self.assertEqual((said, env, self.said), (None, {}, []), (knobs, label, installed, process))
            self.assertFalse({"exec", "through the script"} & {a[0] for a in asked})

    def test_the_script_way_is_open_where_the_script_and_this_python_may_be_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Open Amika"
            script = root / "scripts" / "pet_apparmor.sh"
            script.parent.mkdir(parents=True)
            script.write_bytes((ROOT / "scripts" / "pet_apparmor.sh").read_bytes().replace(b"\r\n", b"\n"))
            python = "/home/me/Open Amika/envs/brain/bin/python"

            def closed(python=python, executable=lambda path: True):
                return pet.script_closed(root, python=python, executable=executable)
            self.assertIsNone(closed())
            self.assertIsNone(closed(python="/opt/elsewhere/bin/python3.11"))       # a brain Python from anywhere
            for kwargs, why in (
                    ({"executable": lambda path: Path(path) != script}, self.CLOSED),
                    ({"executable": lambda path: str(path) != python},
                     f"its Python {python} may not be executed (a noexec mount, or a link to a Python that is gone)"),
                    ({"python": ""}, "Python does not know its own program file (sys.executable is empty)")):
                self.assertEqual(closed(**kwargs), why, kwargs)
            script.write_bytes(b'#!/bin/sh\r\nexec "$@"\r\n')                          # a Windows copy's line ends
            self.assertIn('the first line of scripts/pet_apparmor.sh is not "#!/bin/sh" alone', closed())
            script.unlink()
            self.assertIn("scripts/pet_apparmor.sh cannot be read (", closed())

    def test_the_script_gets_this_pythons_own_command_line_and_the_streams_are_flushed_first(self):
        calls = []
        streams = [SimpleNamespace(flush=lambda name=name: calls.append(("flush", name))) for name in ("out", "err")]
        root, python = PurePosixPath("/home/me/Open Amika"), "/home/me/Open Amika/envs/brain/bin/python"
        started = ["envs/brain/bin/python", "-X", "utf8", "pet.py", "--url", "http://localhost:53000", "--close-with",
                   "4242"]
        with mock.patch.object(pet.sys, "stdout", streams[0]), mock.patch.object(pet.sys, "stderr", streams[1]), \
                mock.patch.object(pet.sys, "executable", python), \
                mock.patch.object(pet.os, "execv", lambda path, args: calls.append(("execv", path, args))):
            pet.through_script(root, started)
        script = str(pet.apparmor_script(root))
        self.assertTrue(script.replace("\\", "/").endswith("/Open Amika/scripts/pet_apparmor.sh"), script)
        self.assertEqual(calls, [("flush", "out"), ("flush", "err"), ("execv", script, [script, python, *started[1:]])])

    @unittest.skipUnless(sys.platform == "linux", "the kernel's own exec of a shell script")
    def test_the_kernel_runs_her_script_which_runs_the_command_it_was_given(self):
        # the real scripts/pet_apparmor.sh in a stand-in folder with a space, executed by through_script() as her
        # window's process does it, from another folder: the Python it runs has that Python's own command line (its
        # options too) in the same folder, with the same environment but what /bin/sh sets itself (PWD)
        report = ("import json, os, sys; print(json.dumps({'argv': sys.orig_argv, 'cwd': os.getcwd(), "
                  "'utf8': sys.flags.utf8_mode, 'kept': os.environ.get('OPENAMIKA_TEST_KEPT'), "
                  "'pwd': os.environ.get('PWD')}))")
        with tempfile.TemporaryDirectory() as tmp:
            root, elsewhere = Path(tmp) / "Open Amika", Path(tmp) / "elsewhere"
            script = root / "scripts" / "pet_apparmor.sh"
            script.parent.mkdir(parents=True)
            elsewhere.mkdir()
            shutil.copyfile(ROOT / "scripts" / "pet_apparmor.sh", script)
            script.chmod(0o755)
            if not os.access(script, os.X_OK):
                self.skipTest(f"{tmp} is mounted noexec: nothing may be executed there")
            self.assertIsNone(pet.script_closed(root))
            command = [sys.executable, "-X", "utf8", "-c", report, "--url", "http://localhost:53000"]
            code = ("import importlib.util, json, sys; spec = importlib.util.spec_from_file_location('pet', "
                    "sys.argv[1]); pet = importlib.util.module_from_spec(spec); spec.loader.exec_module(pet); "
                    "pet.through_script(sys.argv[2], json.loads(sys.argv[3]))")
            env = {name: value for name, value in os.environ.items() if name != "PWD"}
            done = subprocess.run([sys.executable, "-c", code, str(ROOT / "pet.py"), str(root), json.dumps(command)],
                                  cwd=elsewhere, env={**env, "OPENAMIKA_TEST_KEPT": "1"}, capture_output=True,
                                  text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            seen = json.loads(done.stdout)
            self.assertEqual(seen["argv"], command)
            self.assertEqual((seen["cwd"], seen["utf8"], seen["kept"]), (os.path.realpath(elsewhere), 1, "1"))
            self.assertTrue(seen["pwd"] and os.path.samefile(seen["pwd"], elsewhere), seen["pwd"])   # sh's own
            stray = subprocess.run([str(script)], capture_output=True, text=True, timeout=30)
            self.assertEqual(stray.returncode, 2)                                  # by hand, without a command
            self.assertIn("pet.py executes this file itself", stray.stderr)

    def test_the_request_and_the_label_as_the_kernel_reads_and_writes_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            attr = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                pet.change_onexec("openamika-pet-0123456789abcdef", attr)
            self.assertIsNone(pet.apparmor_label(attr))
            (attr / "exec").write_text("", "utf-8")                                 # a kernel before 5.8
            (attr / "current").write_text("unconfined\n", "utf-8")
            pet.change_onexec("openamika-pet-0123456789abcdef", attr)
            self.assertEqual((attr / "exec").read_bytes(), b"exec openamika-pet-0123456789abcdef")
            self.assertEqual(pet.apparmor_label(attr), "unconfined")
            (attr / "apparmor").mkdir()                                             # 5.8 and later: AppArmor's own
            (attr / "apparmor" / "exec").write_text("", "utf-8")
            (attr / "apparmor" / "current").write_text("openamika-pet-0123456789abcdef (unconfined)\n", "utf-8")
            pet.change_onexec("openamika-pet-0123456789abcdef", attr)
            self.assertEqual((attr / "apparmor" / "exec").read_bytes(), b"exec openamika-pet-0123456789abcdef")
            self.assertEqual(pet.apparmor_label(attr), "openamika-pet-0123456789abcdef (unconfined)")
        self.assertEqual(pet.label_profile("openamika-pet-0123456789abcdef (unconfined)"),
                         "openamika-pet-0123456789abcdef")
        self.assertEqual(pet.label_profile("unconfined"), "unconfined")
        self.assertEqual(pet.label_profile("a//&b (enforce)"), "a//&b")              # a stack is not her profile

    def test_starting_again_keeps_the_command_line_and_flushes_first(self):
        calls = []
        streams = [SimpleNamespace(flush=lambda name=name: calls.append(("flush", name))) for name in ("out", "err")]
        argv = ["/home/me/Amika/envs/brain/bin/python", "-X", "utf8", "/home/me/Amika/pet.py", "--url",
                "http://localhost:53000", "--close-with", "4242"]
        with mock.patch.object(pet.sys, "orig_argv", argv, create=True), \
                mock.patch.object(pet.sys, "stdout", streams[0]), mock.patch.object(pet.sys, "stderr", streams[1]), \
                mock.patch.object(pet.os, "execv", lambda path, args: calls.append(("execv", path, args))):
            pet._start_again()
        self.assertEqual(calls, [("flush", "out"), ("flush", "err"), ("execv", sys.executable, argv)])

    def test_main_enters_the_profile_only_as_a_program_and_before_anything_else(self):
        source = (ROOT / "pet.py").read_text("utf-8")
        main = source[source.index("def main(argv=None)"):]
        self.assertIn("if is_linux and argv is None:\n", main)                   # tests call main([...]): no exec
        self.assertLess(main.index("enter_apparmor_profile()"), main.index("import webview"))
        self.assertLess(main.index("enter_apparmor_profile()"), main.index("claim_instance(name)"))
        self.assertNotIn("QTWEBENGINE_DISABLE_SANDBOX'] =", source)              # pet.py never switches it off

    def test_what_proc_shows_of_her_windows_chromium(self):
        # pet.py 100: its zygotes 101 (unsandboxed, --no-zygote-sandbox) and 102, a renderer 103 that 102 forked into
        # a pid namespace of its own and that wrote its title over its command line; 200 is another program's
        def status(name, ppid, seccomp, nspid):
            return f"Name:\t{name}\nState:\tS (sleeping)\nPPid:\t{ppid}\nNSpid:\t{nspid}\nSeccomp:\t{seccomp}\n"
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            for pid, (name, ppid, seccomp, nspid, cmd) in {
                    100: ("python", 1, "0", "100", b"python\0pet.py\0"),
                    101: ("QtWebEngineProc", 100, "0", "101",
                          b"QtWebEngineProcess\0--type=zygote\0--no-zygote-sandbox\0"),
                    102: ("QtWebEngineProc", 100, "0", "102\t1", b"QtWebEngineProcess\0--type=zygote\0"),
                    103: ("QtWebEngineProc", 102, "2", "103\t4\t1", b"QtWebEngineProcess --type=zygote --lang=en"),
                    104: ("xdg-open", 100, "0", "104", b"xdg-open\0"),
                    200: ("QtWebEngineProc", 199, "0", "200", b"QtWebEngineProcess\0--no-sandbox\0")}.items():
                (proc / str(pid)).mkdir()
                (proc / str(pid) / "status").write_text(status(name, ppid, seccomp, nspid), "utf-8")
                (proc / str(pid) / "cmdline").write_bytes(cmd)
            (proc / "self").mkdir()
            found = pet.chromium_processes(100, proc)
        self.assertEqual([info["pid"] for info in found], [101, 102, 103])
        self.assertEqual(found[2], {"pid": 103, "seccomp": "2", "nspid": "103\t4\t1", "no_sandbox": False})
        self.assertEqual(pet.sandbox_state(found), "namespaces")
        self.assertEqual(pet.chromium_processes(100, Path(tmp) / "gone"), [])

    def test_the_sandbox_as_her_log_says_it(self):
        renderer = {"pid": 9, "seccomp": "2", "nspid": "9\t4\t1", "no_sandbox": False}
        zygote = {"pid": 8, "seccomp": "0", "nspid": "8", "no_sandbox": False}
        self.assertIsNone(pet.sandbox_state([zygote]))                            # no renderer yet: not told
        self.assertEqual(pet.sandbox_state([zygote, renderer]), "namespaces")
        self.assertEqual(pet.sandbox_state([zygote, {**renderer, "nspid": "9"}]), "seccomp")
        self.assertEqual(pet.sandbox_state([{**zygote, "no_sandbox": True}]), "off")
        name = pet.instance_name()

        def line(state, knobs=None, label="unconfined", env=None):
            return pet.sandbox_line(state, env or {}, knob=lambda path: (knobs or {}).get(Path(path).name),
                                    label=lambda: label)
        self.assertIn("with both of its layers", line("namespaces"))
        said = line("seccomp", self.RESTRICTED)
        self.assertIn("with its seccomp filter, but without its namespace layer", said)
        self.assertIn("kernel.apparmor_restrict_unprivileged_userns = 1", said)
        self.assertIn('"pet.py --apparmor-profile"', said)
        said = line("seccomp", self.RESTRICTED, label=f"{name} (unconfined)")
        self.assertIn(f"runs under her AppArmor profile {name}, and Chromium still made no namespaces", said)
        self.assertNotIn("--apparmor-profile", said)
        said = line("seccomp", self.RESTRICTED, label=f"unconfined//&{name} (unconfined)")    # a stack, say
        self.assertIn(f'and her window runs as "unconfined//&{name} (unconfined)"', said)
        for knob, named in (("max_user_namespaces", "user.max_user_namespaces = 0"),
                            ("unprivileged_userns_clone", "kernel.unprivileged_userns_clone = 0")):
            said = line("seccomp", {**self.RESTRICTED, knob: "0"})
            self.assertIn(f"this kernel lets no unprivileged program make user namespaces ({named})", said)
            self.assertNotIn("--apparmor-profile", said)                         # a profile cannot help there
        self.assertIn("could not make them here", line("seccomp"))
        self.assertIn("QTWEBENGINE_DISABLE_SANDBOX is set", line("off", env={"QTWEBENGINE_DISABLE_SANDBOX": "1"}))
        self.assertIn("pywebview adds it itself on Arch Linux",
                      line("off", env={"QTWEBENGINE_CHROMIUM_FLAGS": "--no-sandbox --no-sandbox"}))
        self.assertIsNone(line(None))

    def test_her_log_gets_one_line_once_a_renderer_tells(self):
        seen = [[], [{"pid": 9, "seccomp": "2", "nspid": "9", "no_sandbox": False}]]
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            pet.say_sandbox(wait=5.0, step=0.01, procs=lambda: seen.pop(0) if len(seen) > 1 else seen[0],
                            line=lambda state: f"state {state}")
        self.assertEqual(said.getvalue(), "state seccomp\n")
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            pet.say_sandbox(wait=0.05, step=0.01, procs=lambda: [], line=lambda state: state and f"state {state}")
            pet.say_sandbox(procs=lambda: 1 / 0)                                   # it only reports: never raises
        self.assertEqual(said.getvalue().count("\n"), 1)
        self.assertIn("could not be read (ZeroDivisionError", said.getvalue())

    def test_the_profiles_name_this_install_and_are_found_again(self):
        odd = PurePosixPath("/home/me/My [Amika] {2}/envs/brain/lib/python3.12/site-packages/PyQt6/Qt6/libexec/"
                            "QtWebEngineProcess")
        script = PurePosixPath("/home/me/My [Amika] {2}/scripts/pet_apparmor.sh")
        name = pet.instance_name(ROOT)
        with mock.patch.object(pet, "apparmor_script", lambda root=ROOT: script):
            text = pet.apparmor_profile(odd, root=ROOT)
            # two profiles, each as Ubuntu writes its own for a program that needs user namespaces, each attached to
            # its file's path: this folder's scripts/pet_apparmor.sh and its QtWebEngineProcess
            self.assertEqual(text.count("flags=(unconfined) {\n  userns,\n}\n"), 2, text)
            self.assertIn("abi <abi/4.0>,\ninclude <tunables/global>\n", text)
            own = (f'profile {name} "/home/me/My \\[Amika\\] \\{{2\\}}/scripts/pet_apparmor.sh" flags=(unconfined) '
                   '{\n  userns,\n}\n\n')
            self.assertIn(own, text)
            self.assertIn(f'profile {name}{pet.QT_PROFILE} "/home/me/My \\[Amika\\] \\{{2\\}}/envs/brain/', text)
            # its comment says how her window goes under its profile; no comment line reads as an #include
            self.assertIn("this folder's scripts/pet_apparmor.sh, which pet.py executes when it\n# starts", text)
            self.assertFalse([ln for ln in text.splitlines() if ln.replace(" ", "").startswith("#include")])
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                self.assertFalse(pet.apparmor_profile_installed(odd, folder / "missing"))
                # Ubuntu's own profile for the system's Qt WebEngine does not cover the one pip installed
                (folder / "QtWebEngineProcess").write_text(
                    "abi <abi/4.0>,\nprofile QtWebEngineProcess /usr/lib/@{multiarch}/qt{5,6}/libexec/"
                    "QtWebEngineProcess flags=(unconfined) {\n  userns,\n}\n", "utf-8")
                (folder / "local").mkdir()
                self.assertFalse(pet.apparmor_profile_installed(odd, folder))
                (folder / "openamika-pet").write_text(text, "utf-8")
                self.assertTrue(pet.apparmor_profile_installed(odd, folder))
                self.assertFalse(pet.apparmor_profile_installed(self.PROCESS, folder))      # another folder's Qt
                # a profile for her QtWebEngineProcess alone (as pet.py printed it before) is not enough
                (folder / "openamika-pet").write_text(text.replace(own, ""), "utf-8")
                self.assertFalse(pet.apparmor_profile_installed(odd, folder))
                (folder / "openamika-pet").write_text(text.replace("  userns,\n", ""), "utf-8")
                self.assertFalse(pet.apparmor_profile_installed(odd, folder))
                (folder / "openamika-pet").write_text(text.replace(own, ""), "utf-8")      # the two in two files
                (folder / "openamika-pet-script").write_text("abi <abi/4.0>,\n" + own, "utf-8")
                self.assertTrue(pet.apparmor_profile_installed(odd, folder))

    def test_her_qt_webengine_process_is_found_without_loading_qt(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "PyQt6"
            spec = SimpleNamespace(submodule_search_locations=[str(package)])
            with mock.patch.object(pet.importlib.util, "find_spec", lambda name: spec if name == "PyQt6" else None):
                self.assertIsNone(pet.qt_webengine_process({}))                        # PyQt6 without Qt WebEngine
                process = package / "Qt6" / "libexec" / "QtWebEngineProcess"
                process.parent.mkdir(parents=True)
                process.write_bytes(b"")
                self.assertEqual(pet.qt_webengine_process({}), Path(os.path.realpath(process)))
                other = Path(tmp) / "own" / "QtWebEngineProcess"
                other.parent.mkdir()
                other.write_bytes(b"")
                self.assertEqual(pet.qt_webengine_process({"QTWEBENGINEPROCESS_PATH": str(other)}),
                                 Path(os.path.realpath(other)))
            with mock.patch.object(pet.importlib.util, "find_spec", lambda name: None):
                self.assertIsNone(pet.qt_webengine_process({}))

    def test_apparmor_profile_option_on_linux_only(self):
        out, err = io.StringIO(), io.StringIO()
        process = PurePosixPath("/opt/amika/envs/brain/lib/python3.12/site-packages/PyQt6/Qt6/libexec/"
                                "QtWebEngineProcess")
        with mock.patch.object(pet.sys, "platform", "linux"), contextlib.redirect_stdout(out), \
                mock.patch.object(pet, "qt_webengine_process", lambda env=None: process):
            self.assertEqual(pet.main(["--apparmor-profile"]), 0)
        self.assertEqual(out.getvalue(), pet.apparmor_profile(process))
        with mock.patch.object(pet.sys, "platform", "linux"), contextlib.redirect_stderr(err), \
                mock.patch.object(pet, "qt_webengine_process", lambda env=None: None):
            self.assertEqual(pet.main(["--apparmor-profile"]), 2)
        self.assertIn("-m pip install -r " + os.path.join("brain", "requirements-pet.txt"), err.getvalue())
        with mock.patch.object(pet.sys, "platform", "win32"), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            pet.main(["--apparmor-profile"])                  # Windows: pet.py takes the arguments it always took


class LinuxMainTests(unittest.TestCase):
    """pet.main() down its Linux branch with stand-ins (no Qt, no window, no socket): what it says when Qt6 WebEngine
    cannot load, that the media switch is filtered before webview.start(), and what it sets for Qt before then."""

    def run_main(self, qt_modules, installed=True, knobs=None, environ=None, compositor=True, on_start=None):
        """pet.main() with stand-ins; knobs: the /proc/sys settings it reads (by file name; none by default, so the
        machine that runs the test does not decide), environ: the environment it starts with, on_start: called with
        what create_window() was given while webview.start() runs. self.started_env is the environment as
        webview.start() found it."""
        trace, said = [], io.StringIO()
        knobs = knobs or {}
        self.started_env = None

        class Event(list):
            def __iadd__(self, handler):
                self.append(handler)
                return self

        webview = types.ModuleType("webview")
        util = types.ModuleType("webview.util")
        util.environ_append = lambda key, *values, sep=" ": None
        webview.util = util
        self.created = {}
        webview.create_window = lambda *a, **k: self.created.update(k) or SimpleNamespace(events=SimpleNamespace(
            before_show=Event(), moved=Event(), resized=Event(), closing=Event()))
        fake_os = SimpleNamespace(name="posix", environ=dict(environ or {"DISPLAY": ":0"}), path=os.path,
                                  replace=os.replace, chmod=lambda path, mode: trace.append(("chmod", mode)))

        def start(**kwargs):
            self.started_env = dict(fake_os.environ)
            trace.append(("start", kwargs.get("gui"),
                          getattr(sys.modules["webview.util"].environ_append, "pet_filtered", False)))
            if on_start is not None:
                on_start(self.created)
        webview.start = start
        state = Path(tempfile.mkdtemp(prefix="pet-main-"))
        self.addCleanup(shutil.rmtree, state, ignore_errors=True)
        with mock.patch.object(pet, "os", fake_os), mock.patch.object(pet.sys, "platform", "linux"), \
                mock.patch.object(pet, "_knob", lambda path: knobs.get(Path(path).name)), \
                mock.patch.object(pet, "qt_webengine_process", lambda env=None: None), \
                mock.patch.object(pet, "x11_compositor", lambda: compositor), \
                mock.patch.dict(sys.modules, {"webview": webview, "webview.util": util, **qt_modules}), \
                mock.patch.object(pet, "STATE_DIR", state), mock.patch.object(pet, "GEOMETRY", state / "window.json"), \
                mock.patch.object(pet, "PROFILE", state / "webview"), \
                mock.patch.object(pet, "reachable", lambda base, timeout=3.0: True), \
                mock.patch.object(pet, "qt_packages_installed", lambda: installed), \
                mock.patch.object(pet, "claim_instance", lambda name: ("HELD", False)), \
                mock.patch.object(pet, "close_when", lambda *a: None), \
                mock.patch.object(pet, "release", lambda handles: None), contextlib.redirect_stderr(said):
            code = pet.main(["--url", "http://localhost:53999"])
        return code, said.getvalue(), trace

    @staticmethod
    def qt_that_fails(error):
        qtpy = types.ModuleType("qtpy")

        def missing(name):
            raise error
        qtpy.__getattr__ = missing                       # `from qtpy import QtWebEngineWidgets` raises `error`
        return {"qtpy": qtpy}

    def test_installed_but_not_loadable_says_why_and_no_pip(self):
        code, said, trace = self.run_main(self.qt_that_fails(
            ImportError("libnss3.so: cannot open shared object file: No such file or directory")))
        self.assertEqual((code, trace), (2, []))
        self.assertIn("ImportError: libnss3.so: cannot open shared object file", said)
        self.assertIn("pip will not help", said)
        self.assertNotIn("pip install", said)

    def test_one_of_qts_own_files_missing_names_the_reinstall(self):
        # a pip that was stopped half-way: find_spec still finds the packages, but one of Qt's own libraries is gone
        for error in (ImportError("libQt6WebEngineCore.so.6: cannot open shared object file: No such file or "
                                  "directory"),
                      ImportError("/home/me/Amika/envs/brain/lib/python3.12/site-packages/PyQt6/QtWebEngineCore.abi3.so:"
                                  " undefined symbol: _ZN7QWebEngine...")):
            code, said, trace = self.run_main(self.qt_that_fails(error))
            self.assertEqual((code, trace), (2, []))
            self.assertIn("-m pip install --force-reinstall -r " + os.path.join("brain", "requirements-pet.txt"), said)
            self.assertNotIn("pip will not help", said)
        for name in ("libxcb-cursor.so.0", "libnss3.so", "libxkbcommon-x11.so.0"):
            self.assertFalse(pet.qt_own_file(ImportError(f"{name}: cannot open shared object file")), name)

    def test_not_installed_names_the_install(self):
        code, said, trace = self.run_main(self.qt_that_fails(ModuleNotFoundError("No module named 'PyQt6'")),
                                          installed=False)
        self.assertEqual((code, trace), (2, []))
        self.assertIn("ModuleNotFoundError: No module named 'PyQt6'", said)
        self.assertIn("-m pip install -r " + os.path.join("brain", "requirements-pet.txt"), said)

    def test_the_switch_is_filtered_before_the_window_starts(self):
        qtpy = types.ModuleType("qtpy")
        qtpy.QtWebEngineWidgets = types.ModuleType("qtpy.QtWebEngineWidgets")
        code, said, trace = self.run_main({"qtpy": qtpy})
        self.assertEqual((code, [t for t in trace if t[0] == "start"]), (0, [("start", "qt", True)]), said)

    @staticmethod
    def qt_that_loads():
        qtpy = types.ModuleType("qtpy")
        qtpy.QtWebEngineWidgets = types.ModuleType("qtpy.QtWebEngineWidgets")
        return {"qtpy": qtpy}

    def test_qt_starts_with_chromiums_sandbox_left_on_whatever_the_kernel_allows(self):
        # what Chromium then holds her page with is pet.log's line once her page is alive (sandbox_line)
        for knobs in ({"apparmor_restrict_unprivileged_userns": "1"}, {"apparmor_restrict_unprivileged_userns": "0"},
                      {"max_user_namespaces": "0"}, {"unprivileged_userns_clone": "0"}):
            code, said, _ = self.run_main(self.qt_that_loads(), knobs=knobs)
            self.assertEqual(code, 0, said)
            self.assertNotIn("QTWEBENGINE_DISABLE_SANDBOX", self.started_env, knobs)
            self.assertNotIn("sandbox", said, knobs)

    def test_once_her_page_answers_her_log_says_what_chromiums_sandbox_holds_it_with(self):
        started = []

        def page_comes_alive(created):
            api = created["js_api"]
            with mock.patch.object(pet.threading, "Thread", lambda target, name, daemon: SimpleNamespace(
                    start=lambda: started.append((target, name, daemon)))), \
                    mock.patch.object(pet, "page_alive", lambda name: "READY"):
                api.handover()
        code, said, _ = self.run_main(self.qt_that_loads(), on_start=page_comes_alive)
        self.assertEqual(code, 0, said)
        self.assertEqual(started, [(pet.say_sandbox, "pet-sandbox", True)])

    def test_her_folder_is_her_users_alone_and_a_missing_compositor_is_named(self):
        code, said, trace = self.run_main(self.qt_that_loads(), compositor=False)
        self.assertEqual(code, 0, said)
        self.assertIn(("chmod", 0o700), trace)
        self.assertLess(trace.index(("chmod", 0o700)), trace.index(("start", "qt", True)))
        self.assertIn("no compositor runs on this X11 desktop", said)
        self.assertEqual(self.run_main(self.qt_that_loads())[1], "")                 # one runs: nothing to say

    def test_on_gnome_wayland_qt_starts_on_xwayland_and_her_page_can_ask_the_desktop_to_move_her(self):
        code, said, _ = self.run_main(self.qt_that_loads(), environ={
            "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"})
        self.assertEqual(code, 0, said)
        self.assertEqual(self.started_env["QT_QPA_PLATFORM"], "xcb;wayland")
        self.assertIn("GNOME on Wayland", said)
        self.assertIsInstance(self.created["js_api"], pet.PetApiLinux)
        code, said, _ = self.run_main(self.qt_that_loads(), environ={"WAYLAND_DISPLAY": "wayland-1",
                                                                     "XDG_CURRENT_DESKTOP": "Hyprland"})
        self.assertNotIn("QT_QPA_PLATFORM", self.started_env)
        self.assertEqual(said, "")


class ShippedTests(unittest.TestCase):
    def test_requirements_are_optional_and_platform_scoped(self):
        lines = [ln for ln in (ROOT / "brain" / "requirements-pet.txt").read_text("utf-8").splitlines()
                 if ln and not ln.startswith("#")]
        win_lines = [ln for ln in lines if 'sys_platform == "win32"' in ln]
        linux_lines = [ln for ln in lines if 'sys_platform == "linux"' in ln]
        self.assertEqual(len(win_lines) + len(linux_lines), len(lines))
        self.assertEqual(len(win_lines), 1)
        self.assertTrue(win_lines[0].startswith("pywebview"))
        linux_pkgs = {ln.split(";")[0].split(">=")[0].strip() for ln in linux_lines}
        self.assertTrue({"pywebview", "PyQt6", "PyQt6-WebEngine", "qtpy"} <= linux_pkgs)
        # Qt 6.8 at least: QWebEnginePermission, for her microphone rule and the audio hand-over's device names
        for name in ("PyQt6", "PyQt6-WebEngine"):
            self.assertIn(f'{name}>=6.8,<7; sys_platform == "linux"', lines)
        base_reqs = (ROOT / "brain" / "requirements.txt").read_text("utf-8")
        self.assertNotIn("pywebview", base_reqs)
        self.assertNotIn("PyQt6-WebEngine", base_reqs)

    def test_start_script_passes_pet(self):
        bat = (ROOT / "Start_OpenAmika_Pet.bat").read_text("utf-8")
        self.assertIn('call "%~dp0Start_OpenAmika.bat" --pet', bat)
        sh = (ROOT / "start_openamika_pet.sh").read_text("utf-8")
        self.assertIn('start_openamika.sh" --pet "$@"', sh)

    def test_pet_py_keeps_a_first_line_the_windows_launcher_knows(self):
        # Windows' Python launcher (py.exe, and a double-click on a .py file) reads a script's first line too:
        # "/usr/bin/env python3" is one of its own commands, any other line a program it looks for next to pet.py.
        # Her AppArmor profile on Linux names scripts/pet_apparmor.sh, not pet.py, so pet.py's first line stays this.
        self.assertTrue(shipped_bytes("pet.py").startswith(b"#!/usr/bin/env python3\n"),
                        shipped_bytes("pet.py")[:60])
        self.assertTrue(pet.__doc__.startswith("OpenAmika's desktop pet: her Live2D stage alone"))

    def test_her_apparmor_script_ships_executable_with_lf_line_ends(self):
        # the kernel executes it by its first line (a CR after "#!/bin/sh" would be read as part of the shell's
        # name); .gitattributes keeps *.sh LF in every checkout, and git gives it its executable bit
        shipped = shipped_bytes(pet.APPARMOR_SCRIPT)
        self.assertTrue(shipped.startswith(b"#!/bin/sh\n"), shipped[:60])
        self.assertNotIn(b"\r", shipped)
        self.assertTrue(shipped.endswith(b'\nexec "$@"\n'), shipped[-60:])
        self.assertIsNone(pet.script_closed(ROOT, python=sys.executable, executable=lambda path: True))
        workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text("utf-8")
        self.assertIn(pet.APPARMOR_SCRIPT, workflow[workflow.index("shellcheck --severity=error"):][:400])
        if shutil.which("git") is None or not (ROOT / ".git").exists():
            self.skipTest("not a git checkout: the mode and attributes in git's index cannot be asked")
        mode = subprocess.run(["git", "ls-files", "-s", "--", pet.APPARMOR_SCRIPT], cwd=ROOT, capture_output=True,
                              text=True, timeout=60).stdout.split()
        self.assertEqual(mode[:1], ["100755"], f"{pet.APPARMOR_SCRIPT} must keep its executable bit in git (git "
                                               f"update-index --chmod=+x {pet.APPARMOR_SCRIPT})")
        attributes = subprocess.run(["git", "check-attr", "eol", "--", pet.APPARMOR_SCRIPT], cwd=ROOT,
                                    capture_output=True, text=True, timeout=60).stdout
        self.assertIn("eol: lf", attributes)

    def test_the_page_turns_into_the_pet_before_its_first_paint(self):
        html = (ROOT / "ui" / "use.html").read_text("utf-8")
        head = html[:html.index("</head>")]
        self.assertIn('classList.add("pet")', head)
        use = (ROOT / "ui" / "use.js").read_text("utf-8")
        for needle in ('const PET = document.documentElement.classList.contains("pet")', "fixed: PET",
                       "if (!PET) firstRun()", 'host("zoom"', "pywebview-drag-region"):
            self.assertIn(needle, use)
        js = pet.PetApi("http://localhost:53000")
        for name in ("zoom", "full_page", "close", "handover"):      # what use.js calls on window.pywebview.api
            self.assertTrue(callable(getattr(js, name)))
        self.assertFalse([n for n in vars(js) if not n.startswith("_")])   # nothing else is exposed to the page
        linux = pet.PetApiLinux("http://localhost:53000")                 # Linux: and start_move, for dragging her
        self.assertEqual({n for n in dir(linux) if not n.startswith("_")} - {n for n in dir(js) if not n.startswith("_")},
                         {"start_move"})
        self.assertIn("api.start_move()", use)
        self.assertIn('bridge.platform !== "qtwebengine"', use)


if __name__ == "__main__":
    unittest.main()
