#!/usr/bin/env python3
# Copyright (c) 2026 MekaHime Inc.
# SPDX-License-Identifier: MIT
"""OpenAmika's desktop pet: her Live2D stage alone, in a transparent, always-on-top window on your desktop (Windows and Linux).

    envs\\brain\\Scripts\\python.exe pet.py           her window on Windows, for the OpenAmika that runs from this folder
    envs/brain/bin/python pet.py                    her window on Linux
    ... --url http://localhost:53000                another address (default: settings.json "chat_port")
    python launch.py --pet, Start_OpenAmika_Pet.bat, ./start_openamika_pet.sh
                                                    start everything, then this window instead of the browser page
    the Use page's "Desktop pet" button             the same window, opened from the web UI (she moves there and back)
    envs/brain/bin/python pet.py --apparmor-profile Linux: the AppArmor profiles that let her window make the user
                                                    namespaces of Chromium's sandbox on Ubuntu 23.10 and later, one for
                                                    this folder's scripts/pet_apparmor.sh (her window's way under it)
                                                    and one for its QtWebEngineProcess (README "On Linux";
                                                    enter_apparmor_profile())

The window is the Use page with ?pet=1 (her stage alone, on a transparent page: ui/use.js "desktop pet") in Microsoft
Edge WebView2 on Windows or Qt6 WebEngine (Chromium) on Linux, through pywebview, which is optional:

    envs\\brain\\Scripts\\python.exe -m pip install -r brain\\requirements-pet.txt   (Windows)
    envs/brain/bin/python -m pip install -r brain/requirements-pet.txt              (Linux)

Drag her to move the window; the mouse wheel over her makes it bigger or smaller; hover over her for the bar (power,
microphone, full page, close). Her voice and your microphone use the page's dialog socket, one session at a time: the
"full page" button closes this window before it opens the page in your browser. The window may use the microphone for
its own page only. Its position and size are kept in logs/pet-window/window.json, next to its own webview profile
(logs/pet-window/webview). Exit code 0 when the window was closed; 1 when OpenAmika does not answer at the address (or
the window failed); 2 without pywebview, WebView2/Qt6 WebEngine, or a graphical session.

The web UI opens and closes this window too: the Use page's "Desktop pet" button and its "Bring her back here"
(speech/pet_window.py). While the window lives it holds a named Windows event on Windows, or on Linux a Unix socket in
a folder that only her user can open (instance_name(), ipc_folder()). That handle existing says "her window is open":
a second start finds it and leaves at once, with exit code 0. Setting the event (Windows) or sending b"close" (Linux,
from a process of her own user) closes the window. A second handle, "<name>-ready", appears when her page in the
window has asked for its hand-over: --power and --mic are what the page that sent her here had on, and her page in the
window switches the same on, once (nothing of it travels in the address). --close-with PID closes the window when that
process ends: the server that opened it.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import hashlib
import importlib
import importlib.util
import json
import os
import re
import socket
import stat
import struct
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / 'logs' / 'pet-window'
GEOMETRY = STATE_DIR / 'window.json'
PROFILE = STATE_DIR / 'webview'
REQUIREMENTS = os.path.join('brain', 'requirements-pet.txt')
TITLE = 'OpenAmika'
DEFAULT_SIZE = (320, 560)        # logical px: she stands at 85 % of the window's height (her banks.json "scale")
MIN_SIZE = (160, 240)
MARGIN = 24                      # first start: this far from the bottom-right corner of the primary screen's work area
DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE = 38, 1
SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS = 5, 183
READY = '-ready'                 # the second event's name: instance_name() + READY (speech/pet_window.py READY)
SUN_PATH_MAX = 107               # Linux: the longest path a Unix socket address holds (108 bytes with its NUL)
# Linux: Chromium answers every microphone and camera request itself, yes, without asking Qt (keep_media_requests_asked)
FAKE_MEDIA_UI = '--use-fake-ui-for-media-stream'
# Linux: what keeps a program from the user namespaces of Chromium's sandbox (sandbox_line), where AppArmor keeps the
# profiles that let her window have them anyway (enter_apparmor_profile), Ubuntu's setting that keeps an unconfined
# program from moving itself under a profile, and this thread's AppArmor attributes
USERNS_APPARMOR = Path('/proc/sys/kernel/apparmor_restrict_unprivileged_userns')
USERNS_KERNEL = (Path('/proc/sys/kernel/unprivileged_userns_clone'), Path('/proc/sys/user/max_user_namespaces'))
UNCONFINED_APPARMOR = Path('/proc/sys/kernel/apparmor_restrict_unprivileged_unconfined')
APPARMOR_DIR = Path('/etc/apparmor.d')
APPARMOR_ATTR = Path('/proc/thread-self/attr')
# Linux: her window's way under her AppArmor profile (through_script: the profile names this file of her folder by its
# path), and her QtWebEngineProcess's profile (instance_name() + QT_PROFILE)
APPARMOR_SCRIPT = 'scripts/pet_apparmor.sh'
QT_PROFILE = '-qtwebengine'
# Linux: what pet.py sets across its exec for her profile: the ways it took ('path': it executed APPARMOR_SCRIPT,
# 'request': it asked AppArmor), and what the environment had of the variables that /bin/sh may set on the way
# (dash: PWD; bash: OLDPWD, SHLVL and _ too), which pet.py puts back afterwards
APPARMOR_ONCE = 'OPENAMIKA_PET_APPARMOR'
APPARMOR_SHELL = 'OPENAMIKA_PET_SHELL'
SHELL_VARIABLES = ('PWD', 'OLDPWD', 'SHLVL', '_')
QT_PROCESS = 'QtWebEngineProc'   # the kernel's name for QtWebEngineProcess (15 characters), in /proc/<pid>/status


# ── plain helpers (no pywebview, no Windows; tests/test_pet.py) ─────────────────────────────────────────────────
def chat_url(settings_path: Path) -> str:
    """The web UI's address, as launch.py opens it: http://localhost:<settings.json chat_port> (default 53000)."""
    port = 53000
    try:
        port = int(json.loads(Path(settings_path).read_text(encoding='utf-8-sig')).get('chat_port') or port)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return f'http://localhost:{port}'


def pet_url(base: str) -> str:
    return base.rstrip('/') + '/use?pet=1'


def instance_name(root=ROOT) -> str:
    """The name of the Windows event, or of the Linux socket in ipc_folder(), this window holds while it is open
    (speech/pet_window.py event_name(): keep the two the same). The web UI asks "is her window open?" by looking for
    it, and closes the window through it. One per OpenAmika folder, so two installs on one PC do not see each other's
    window."""
    key = os.path.normcase(str(Path(root).resolve()))
    digest = hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]
    if os.name == 'nt':
        return r'Local\OpenAmika-pet-' + digest
    return 'openamika-pet-' + digest


def same_origin(url: str, base: str) -> bool:
    """True when url is on base's scheme, host and port (the only page this window grants the microphone to)."""
    try:
        a, b = urlsplit(url), urlsplit(base)
        return (a.scheme, a.hostname, a.port or 0) == (b.scheme, b.hostname, b.port or 0) and bool(a.hostname)
    except ValueError:
        return False


def permission_line(origin, kind, granted: bool) -> str:
    """Linux: pet.log's line for one request of a page in her window that prepare_linux()'s rule answered, e.g.
    "pet: http://localhost:53000 asked for MediaAudioCapture: allowed". kind is Qt's permission type or feature (its
    name), so the log says which device a page wanted, whose page it was, and what her window answered."""
    name = getattr(kind, 'name', None) or str(kind)
    return (f'pet: {origin or "a page"} asked for {name}: '
            + ('allowed' if granted else 'refused (her window gives the microphone to her own page only)'))


def qt_packages_installed() -> bool:
    """Linux: whether qtpy and PyQt6 (or PySide6) with QtWebEngineWidgets are installed in this Python. Found, not
    loaded, as speech/pet_window.py CHECK_LINUX and launch.py pet_check() ask: a package that is there but cannot load
    (a missing system library) is "installed", and main() then shows the error itself."""
    def found(name):
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    return found('qtpy') and ((found('PyQt6') and found('PyQt6.QtWebEngineWidgets'))
                              or (found('PySide6') and found('PySide6.QtWebEngineWidgets')))


def qt_own_file(error) -> bool:
    """Linux: whether a Qt that cannot load names one of its own files (a libQt6… library, or a file in PyQt6's own
    folder, as an undefined symbol does): pip stopped half-way, say, which a reinstall mends. A system library it
    misses (libxcb-cursor.so.0, libnss3.so) is not one of them."""
    return bool(re.search(r'\blibQt6\w*\.so|PyQt6[/\\]', str(error)))


def reachable(base: str, timeout: float = 3.0) -> bool:
    """True when the speech gateway (the web UI) answers its /health at base.

    "localhost" is asked as 127.0.0.1 first: Windows tries ::1 before it, and she listens on IPv4 only, so the name
    costs two seconds of every start. The name itself is still asked when the number does not answer."""
    urls = [base]
    try:
        parts = urlsplit(base)
        if parts.hostname == 'localhost':
            urls.insert(0, parts._replace(netloc='127.0.0.1' + (f':{parts.port}' if parts.port else '')).geturl())
    except ValueError:
        pass
    for url in urls:
        try:
            with urlopen(url.rstrip('/') + '/health', timeout=timeout) as response:
                if response.status == 200:
                    return True
        except (OSError, ValueError):
            continue
    return False


def load_geometry(path: Path) -> dict | None:
    """The saved {x, y, width, height} (pywebview's logical px), or None when there is none or it is unusable."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        geo = {key: int(data[key]) for key in ('x', 'y', 'width', 'height')}
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if geo['width'] < MIN_SIZE[0] or geo['height'] < MIN_SIZE[1] or geo['width'] > 20000 or geo['height'] > 20000:
        return None
    return geo


def save_geometry(path: Path, geo: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({key: int(geo[key]) for key in ('x', 'y', 'width', 'height')}), encoding='utf-8')
    os.replace(tmp, path)


def zoomed(rect: tuple, factor: float, min_size: tuple, max_height: int) -> tuple:
    """rect (left, top, width, height) scaled by factor around its bottom centre (she keeps standing on the same
    spot), the aspect kept, no smaller than min_size and no taller than max_height."""
    left, top, width, height = rect
    factor = max(min_size[0] / width, min_size[1] / height, min(float(factor), max_height / height))
    new_w, new_h = round(width * factor), round(height * factor)
    return left + (width - new_w) // 2, top + height - new_h, new_w, new_h


class GeometrySaver:
    """Keeps the window's last position and size and writes them a moment after it stops moving (and when it closes)."""

    def __init__(self, path: Path, geo: dict, delay: float = 0.6):
        self.path, self.geo, self.delay = Path(path), dict(geo), delay
        self.lock = threading.Lock()
        self.timer = None
        self.dirty = False

    def moved(self, x, y):
        self._update(x=x, y=y)

    def resized(self, width, height):
        self._update(width=width, height=height)

    def _update(self, **values):
        with self.lock:
            self.geo.update({key: int(value) for key, value in values.items()})
            self.dirty = True
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(self.delay, self.flush)
            self.timer.daemon = True
            self.timer.start()

    def flush(self):
        with self.lock:
            if not self.dirty or None in (self.geo.get('x'), self.geo.get('y')):
                return
            try:
                save_geometry(self.path, self.geo)
                self.dirty = False
            except OSError as error:
                print(f'pet: could not save the window position ({error})', file=sys.stderr)


# ── Windows ──────────────────────────────────────────────────────────────────────────────────────────────────────
_DLLS = {}


def _dll(name):
    """A private handle on a Windows DLL: the argtypes set on it never reach pywebview's own calls, which go through
    the shared ctypes.windll (its window move passes None for a size, which a c_int prototype refuses)."""
    if name not in _DLLS:
        _DLLS[name] = ctypes.WinDLL(name)
    return _DLLS[name]


def _user32():
    from ctypes import wintypes
    user32 = _dll('user32')
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    wintypes.UINT]
    return user32


def _kernel32():
    """kernel32 with its own error slot (ctypes.get_last_error) and prototypes: a handle is a pointer."""
    if 'kernel32' not in _DLLS:
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateEventW.restype = wintypes.HANDLE
        k32.SetEvent.argtypes = [wintypes.HANDLE]
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL,
                                               wintypes.DWORD]
        k32.WaitForMultipleObjects.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        _DLLS['kernel32'] = k32
    return _DLLS['kernel32']


def _proc_stat(pid: int) -> tuple[bytes, int] | None:
    """(state, starttime_jiffies) from /proc/<pid>/stat on Linux, or None when the process is gone."""
    try:
        raw = Path(f'/proc/{int(pid)}/stat').read_bytes()
        after = raw[raw.rfind(b')') + 2:].split()
        return after[0], int(after[19])
    except (OSError, ValueError, IndexError):
        return None


def _pid_alive(pid: int, start: int | None) -> bool:
    """True while Linux process `pid` with its original start jiffies is alive and not a zombie."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    stat = _proc_stat(pid)
    if stat is None or stat[0] == b'Z':
        return False
    return start is None or stat[1] == start


# ── Linux: her window's sockets, in a folder only her user can open ─────────────────────────────────────────────────
# Abstract socket names would need no file, but any local user (and any sandboxed app in the same network namespace)
# could reach or take them. A socket file in a 0700 folder of her own user is reachable by her user only; an instance
# lock (flock, dropped by the kernel with the process) says who owns the name, so a socket file that a crashed window
# left behind is replaced by the next window and never mistaken for a live one.
def ipc_folder(root=ROOT, env=None) -> Path:
    """Linux: the folder of her window's sockets (speech/pet_window.py ipc_folder(): keep the two the same).
    $XDG_RUNTIME_DIR/openamika when the session has a runtime folder (her user's own, 0700, emptied at logout), else
    logs/pet-window/ipc in this OpenAmika folder. pet.py makes it 0700, and a folder that is not her user's alone is
    not used (_private)."""
    env = os.environ if env is None else env
    runtime = str(env.get('XDG_RUNTIME_DIR') or '')
    if os.path.isabs(runtime):
        return Path(runtime) / 'openamika'
    return Path(root) / 'logs' / 'pet-window' / 'ipc'


def _private(folder) -> bool:
    """True when `folder` is a directory (not a link to one) of this user that nobody else may enter."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


def _make_private(folder: Path) -> None:
    """ipc_folder(), made (0700) or closed to everyone else when it is this user's; OSError when it is not hers."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    if not _private(folder):
        info = os.lstat(folder)
        if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
            os.chmod(folder, 0o700)
    if not _private(folder):
        raise PermissionError(errno.EACCES, 'not a folder of this user alone', str(folder))


@contextlib.contextmanager
def _unix_address(path: Path):
    """The address to bind or connect the socket file `path` by: the path itself, or for a path longer than a Unix
    socket address holds, /proc/self/fd/<n>/<name> through an O_PATH descriptor of its folder (as systemd does)."""
    if len(os.fsencode(str(path))) <= SUN_PATH_MAX:
        yield str(path)
        return
    folder = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        yield f'/proc/self/fd/{folder}/{path.name}'
    finally:
        os.close(folder)


def _peer_uid(conn) -> int | None:
    """The user id of the process at the other end of a Unix socket (SO_PEERCRED), or None."""
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
        return struct.unpack('3i', raw)[1]
    except (OSError, AttributeError, struct.error):
        return None


_HELD = {}                       # Linux: instance name -> its Listener, while this process holds that instance


class Listener:
    """Linux: a listening Unix socket at `path` in ipc_folder(), with the instance lock for her window's own socket.
    close() removes the socket file (only while it is still this one), then lets go of the lock."""

    def __init__(self, sock: socket.socket, path: Path, lock: int | None = None):
        self.sock, self.path, self.lock = sock, Path(path), lock
        info = os.lstat(self.path)
        self.inode = (info.st_dev, info.st_ino)
        if lock is not None:
            _HELD[self.path.name[:-len('.sock')]] = self

    def settimeout(self, value):
        self.sock.settimeout(value)

    def accept(self):
        return self.sock.accept()

    def shutdown(self, how):
        self.sock.shutdown(how)

    def close(self):
        try:
            info = os.lstat(self.path)
            if (info.st_dev, info.st_ino) == self.inode:
                os.unlink(self.path)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        lock, self.lock = self.lock, None
        if lock is not None:
            name = self.path.name[:-len('.sock')]
            if _HELD.get(name) is self:
                del _HELD[name]
            os.close(lock)


def _listen(path: Path, lock: int | None = None) -> Listener:
    """A listening Unix socket at `path`. The caller owns the name (it holds the instance lock), so a socket file
    there is a leftover of a window that crashed and is replaced."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        with _unix_address(path) as address:
            sock.bind(address)
        sock.listen(16)
        return Listener(sock, path, lock)
    except OSError:
        sock.close()
        raise


def _drain_socket(sock) -> None:
    """Accept and immediately close liveness probes on a Linux socket until it is closed."""
    sock.settimeout(0.5)
    while True:
        try:
            conn, _ = sock.accept()
        except TimeoutError:
            continue
        except OSError:
            return
        try:
            conn.close()
        except OSError:
            pass


def claim_instance(name: str) -> tuple:
    """(handle, already). The handle is the named event (Windows) or the Unix socket in ipc_folder() (Linux) that says
    "her window is open" for as long as this process holds it. already is True when another window of this OpenAmika
    holds it (the handle is None: leave). When the OS refuses the handle for any other reason the window opens all the
    same."""
    if os.name == 'nt':
        k32 = _kernel32()
        ctypes.set_last_error(0)
        handle = k32.CreateEventW(None, True, False, name)              # manual reset, not set
        error = ctypes.get_last_error()
        if handle and error == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(handle)
            return None, True
        if not handle:
            return None, error == ERROR_ACCESS_DENIED                   # held by a window started as administrator
        return handle, False
    if sys.platform == 'linux':
        import fcntl
        folder = ipc_folder()
        try:
            _make_private(folder)
            lock = os.open(folder / (name + '.lock'), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError as error:
            print(f'pet: no socket for her window in {folder} ({error}): the Use page cannot see or close it',
                  file=sys.stderr)
            return None, False
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            os.close(lock)
            return None, error.errno in (errno.EAGAIN, errno.EWOULDBLOCK)   # another window of hers holds it
        with contextlib.suppress(OSError):
            os.unlink(folder / (name + READY + '.sock'))                    # a crashed window's "ready"
        try:
            return _listen(folder / (name + '.sock'), lock), False
        except OSError as error:
            os.close(lock)
            print(f'pet: no socket for her window in {folder} ({error}): the Use page cannot see or close it',
                  file=sys.stderr)
            return None, False
    return None, False


def page_alive(name: str):
    """The second handle, "<name>-ready": her page in this window is alive. Returns its handle (None: refused)."""
    if os.name == 'nt':
        return _kernel32().CreateEventW(None, True, True, name + READY) or None
    if sys.platform == 'linux':
        if name not in _HELD:                    # only the process that holds her window's socket says "ready"
            return None
        try:
            listener = _listen(_HELD[name].path.with_name(name + READY + '.sock'))
        except OSError:
            return None
        threading.Thread(target=_drain_socket, args=(listener,), name='pet-ready', daemon=True).start()
        return listener
    return None


def close_when(window, event, pid=None, closing=None) -> None:
    """Close the window when `event` fires (the web UI's "Bring her back here") or when the process `pid` ends (the
    server that opened this window has stopped: she goes with it). A daemon thread does the waiting; `closing`
    (a threading.Event) tells it that the window is on its way out by itself."""
    if os.name == 'nt':
        from ctypes import wintypes
        k32 = _kernel32()
        handles = [event] if event else []
        process = k32.OpenProcess(SYNCHRONIZE, False, int(pid)) if pid else None
        if process:
            handles.append(process)
        if not handles:
            return

        def watch():
            array = (wintypes.HANDLE * len(handles))(*handles)
            result = k32.WaitForMultipleObjects(len(handles), array, False, INFINITE)
            if result >= len(handles) or (closing is not None and closing.is_set()):
                return                               # the wait failed, or the window is closing already
            try:
                window.destroy()
            except Exception as error:
                print(f'pet: could not close the window ({type(error).__name__}: {error})', file=sys.stderr)

        threading.Thread(target=watch, name='pet-close', daemon=True).start()
        return
    if sys.platform != 'linux' or (not event and not pid):
        return
    watch_pid = int(pid) if pid else None
    stat = _proc_stat(watch_pid) if watch_pid else None
    watch_start = stat[1] if stat else None

    def destroy_once():
        if closing is not None and closing.is_set():
            return
        try:
            window.destroy()
        except Exception as error:
            print(f'pet: could not close the window ({type(error).__name__}: {error})', file=sys.stderr)

    def watch_linux():
        if event is not None:
            event.settimeout(0.25)
        while closing is None or not closing.is_set():
            if watch_pid is not None and not _pid_alive(watch_pid, watch_start):
                destroy_once()
                return
            if event is None:
                time.sleep(0.25)
                continue
            try:
                conn, _ = event.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            data = b''
            try:
                if _peer_uid(conn) == os.getuid():   # only her own user's processes may close her window
                    conn.settimeout(0.2)
                    data = conn.recv(64)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
            if b'close' in data:
                destroy_once()
                return

    threading.Thread(target=watch_linux, name='pet-close', daemon=True).start()


def release(handles) -> None:
    """The window has gone: drop its handles at once, so "her window is open" is false before anyone looks again (the
    browser page that "full page" opens asks right away). On Windows, setting each first wakes close_when's thread."""
    if os.name == 'nt':
        k32 = _kernel32()
        for handle in handles:
            if handle:
                k32.SetEvent(handle)
                k32.CloseHandle(handle)
        return
    for handle in reversed(handles):             # "ready" first, her window's own socket and its lock last
        if handle:
            try:
                handle.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                handle.close()
            except OSError:
                pass


def _system_scale() -> float:
    try:
        return _dll('user32').GetDpiForSystem() / 96
    except (AttributeError, OSError):
        return 1.0


def placed(geo: dict | None) -> dict:
    """The geometry to open with: the saved one while its centre is on a screen, else the default size at the bottom
    right of the primary screen's work area (pywebview's logical px, as it reports and takes them; the process is
    DPI-aware like pywebview makes it, so logical = physical / system scale)."""
    from ctypes import wintypes
    user32 = _user32()
    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass
    scale = _system_scale()
    if geo:
        centre = wintypes.POINT(int((geo['x'] + geo['width'] / 2) * scale), int((geo['y'] + geo['height'] / 2) * scale))
        if user32.MonitorFromPoint(centre, 0):           # MONITOR_DEFAULTTONULL: None off every screen
            return geo
    width, height = DEFAULT_SIZE
    work = wintypes.RECT()
    if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):   # SPI_GETWORKAREA, physical px
        return {'x': int(work.right / scale) - width - MARGIN, 'y': int(work.bottom / scale) - height - MARGIN,
                'width': width, 'height': height}
    return {'x': None, 'y': None, 'width': width, 'height': height}


def see_through(form) -> None:
    """Make pywebview's 'transparent' window really transparent. pywebview gives the WebView2 a transparent background,
    but on Windows the WinForms window behind it stays opaque (grey). A black client area extended into DWM's frame
    (the 'sheet of glass') is drawn with per-pixel alpha, so the desktop shows wherever the page is transparent and
    her soft edges blend with it; Windows 11 must also be told not to draw a backdrop material there (Windows 10 has
    none). Always runs on the window's thread, including after Windows session/display changes."""
    from ctypes import wintypes
    from System.Drawing import Color

    class Margins(ctypes.Structure):
        _fields_ = [('left', ctypes.c_int), ('right', ctypes.c_int), ('top', ctypes.c_int), ('bottom', ctypes.c_int)]

    form.BackColor = Color.Black
    hwnd = wintypes.HWND(form.Handle.ToInt64())
    dwm = _dll('dwmapi')
    dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.c_void_p]
    backdrop = ctypes.c_int(DWMSBT_NONE)
    dwm.DwmSetWindowAttribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
    dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(Margins(-1, -1, -1, -1)))


class PetTransparency:
    """Own this frameless form's backdrop for its lifetime (created by before_show on the UI thread).

    pywebview 6.2.1's preference handler enables Mica even for transparent windows in dark mode. Remove that
    handler on this form only; a second subscriber that merely undoes it would depend on callback ordering.
    Windows can also reset the frame on resume/reconnect or handle recreation. SystemEvents may arrive on a
    worker thread: queue one repair on the form's thread, never touch its Handle from the event thread.
    """

    def __init__(self, form):
        from Microsoft.Win32 import PowerModes, SessionSwitchReason, SystemEvents
        from System import Action, InvalidOperationException

        self.form = form
        self._action = Action
        self._invoke_error = InvalidOperationException
        self._resume = PowerModes.Resume
        self._sessions = (SessionSwitchReason.SessionUnlock, SessionSwitchReason.ConsoleConnect,
                          SessionSwitchReason.RemoteConnect)
        self._lock = threading.Lock()
        self._stopped = False
        self._pending = None
        self._subscriptions = []
        see_through(form)                    # preserve startup transparency even if event registration fails
        theme_handler = getattr(form, 'on_system_theme_changed', None)
        try:
            self._subscribe(form, 'Disposed', self.dispose)
            self._subscribe(form, 'HandleDestroyed', self._handle_destroyed)
            self._subscribe(form, 'HandleCreated', self._handle_created)
            self._subscribe(SystemEvents, 'UserPreferenceChanged', self.request)
            self._subscribe(SystemEvents, 'DisplaySettingsChanged', self.request)
            self._subscribe(SystemEvents, 'PowerModeChanged', self._power_changed)
            self._subscribe(SystemEvents, 'SessionSwitch', self._session_changed)
            if theme_handler is not None:
                try:
                    SystemEvents.UserPreferenceChanged -= theme_handler
                except ValueError:
                    pass                     # a pywebview that never subscribed it: there is nothing to take off
        except Exception:
            self.dispose()
            raise

    def _subscribe(self, owner, name, handler):
        event = getattr(owner, name)
        event += handler
        self._subscriptions.append((owner, name, handler))

    def _usable(self):
        return not (self._stopped or self.form.IsDisposed or self.form.Disposing) and self.form.IsHandleCreated

    def request(self, *_):
        with self._lock:
            if not self._usable() or self._pending is not None:
                return
            token = self._pending = object()
        try:
            # Even UI-thread notifications are deferred until the current Windows message has finished.
            self.form.BeginInvoke(self._action(lambda: self._repair(token)))
        except self._invoke_error:
            # The handle can disappear between the check and BeginInvoke. A new HandleCreated will repair it.
            with self._lock:
                if self._pending is token:
                    self._pending = None

    def _repair(self, token):
        with self._lock:
            if self._pending is not token:
                return
            self._pending = None
            if not self._usable():
                return
        try:
            see_through(self.form)
            self.form.Invalidate()
        except Exception as error:
            # Do not let an asynchronous callback escape into WinForms' unhandled-exception dialog.
            print(f'pet: could not restore transparency ({type(error).__name__}: {error})', file=sys.stderr)

    def _power_changed(self, _sender, args):
        if args.Mode == self._resume:
            self.request()

    def _session_changed(self, _sender, args):
        if args.Reason in self._sessions:
            self.request()

    def _handle_destroyed(self, *_):
        with self._lock:
            self._pending = None             # invalidate callbacks queued for the old HWND

    def _handle_created(self, *_):
        self.request()                      # fetch the new HWND only when the UI-thread callback runs

    def dispose(self, *_):
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._pending = None
        for owner, name, handler in reversed(self._subscriptions):
            event = getattr(owner, name)
            event -= handler
        self._subscriptions.clear()          # static SystemEvents must not retain a closed window


class PetApi:
    """What her page may ask of its window (window.pywebview.api in ui/use.js): zoom, full_page, close, handover.
    pywebview exposes the public methods only; the window and its handle are filled in when it exists."""

    def __init__(self, base: str, power: bool = False, mic: bool = False, on_ready=None, audio=None, voice_output=None):
        self._base = base
        self._window = None
        self._hwnd = None
        self._zoom_qt = None
        self._zoomer = None
        self._open_page = False
        self._handover = {'power': bool(power), 'mic': bool(mic)}
        if voice_output is not None:
            self._handover['voice_output'] = voice_output
        if audio is not None:
            self._handover['audio'] = audio
        self._needs_audio = audio is not None
        self._audio_permission = None
        self._audio_error = None
        self._on_ready = on_ready
        self._lock = threading.Lock()

    def handover(self):
        """What the page that sent her here had on: {'power': bool, 'mic': bool}. Her page in this window asks when
        it is ready and switches the same on. Only the first call gets it: a reload of the page gets both False, so
        she does not come on by herself a second time. The first call also tells main() that her page is alive
        (on_ready). An audio-device transfer waits for handover_done() instead."""
        with self._lock:
            state, self._handover = self._handover, {'power': False, 'mic': False}
            if 'voice_output' in state:          # a reload must not silently unmute her when power is enabled later
                self._handover['voice_output'] = state['voice_output']
        if 'audio' in state:
            try:
                if self._audio_permission is not None:
                    self._audio_permission.GetAwaiter().GetResult()
            except Exception:
                self._audio_error = 'The desktop window could not access your audio device list.'
            if self._audio_error:
                state['audio_error'] = self._audio_error
        if not self._needs_audio:
            self._signal_ready()
        return state

    def _signal_ready(self):
        with self._lock:
            on_ready, self._on_ready = self._on_ready, None
        if on_ready is not None:
            try:
                on_ready()
            except Exception as error:
                print(f'pet: {type(error).__name__}: {error}', file=sys.stderr)

    def handover_done(self, error=None):
        """A device handoff is ready only after the page selects its audio devices; failures return to the browser."""
        if error:
            print('pet: ' + str(error)[:500], file=sys.stderr, flush=True)
            self.close()
            return
        self._needs_audio = False
        self._signal_ready()

    def zoom(self, factor):
        """Make the window bigger or smaller around her feet, within her screen's work area."""
        try:
            factor = float(factor)
        except (TypeError, ValueError):
            return
        if self._zoom_qt is not None:
            self._zoom_qt(factor)
            return
        if not self._hwnd:
            return
        from ctypes import wintypes
        user32 = _user32()
        hwnd = wintypes.HWND(self._hwnd)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))

        class MonitorInfo(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                        ('dwFlags', wintypes.DWORD)]
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        max_height = rect.bottom - rect.top
        if user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):   # MONITOR_DEFAULTTONEAREST
            max_height = info.rcWork.bottom - info.rcWork.top
        scale = (user32.GetDpiForWindow(hwnd) or 96) / 96
        left, top, width, height = zoomed((rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top), factor,
                                          (round(MIN_SIZE[0] * scale), round(MIN_SIZE[1] * scale)), max_height)
        user32.SetWindowPos(hwnd, None, left, top, width, height, SWP_NOZORDER | SWP_NOACTIVATE)

    def full_page(self):
        """Back to the normal page: close this window (that frees the dialog socket); main() opens the page in the
        browser once it is gone."""
        self._open_page = True
        self.close()

    def close(self):
        if self._window is not None:
            self._window.destroy()


class PetApiLinux(PetApi):
    """PetApi on Linux, with start_move: her page calls it when you press on her (ui/use.js "desktop pet")."""

    _MOVE_WAIT_S = 2.0                        # how long start_move waits for the Qt thread's answer

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._move_qt = None                 # prepare_linux(): asks the Qt thread to start a move, with an answer slot

    def start_move(self):
        """Let the desktop move her window while the mouse button is held: QWindow.startSystemMove() on the Qt thread
        (the window manager moves it on X11, the compositor on Wayland, where a window may not move itself). True
        when the desktop took it; False, and her page drags the window with pywebview's own drag region instead."""
        if self._move_qt is None:
            return False
        answer = {'done': threading.Event(), 'ok': False}
        self._move_qt(answer)
        if not answer['done'].wait(self._MOVE_WAIT_S):
            return False
        if answer.get('error'):
            print(f'pet: the desktop could not move her window ({answer["error"]})', file=sys.stderr, flush=True)
        return bool(answer['ok'])


def prepare(window, api: PetApi, base: str, size: tuple) -> None:
    """pywebview's before_show (on the window's thread): the window's real size, the see-through window, and the
    microphone for her own page (granted when the page asks, which it does when you click the microphone; any other
    permission is WebView2's usual prompt)."""
    from ctypes import wintypes
    from System.Drawing import Size
    form = window.native
    api._hwnd = int(form.Handle.ToInt64())
    # pywebview sizes the window with its frame, then drops the frame: it would open smaller than asked (and smaller
    # again on every start, since its saved size is what it opened with)
    scale = (_user32().GetDpiForWindow(wintypes.HWND(api._hwnd)) or 96) / 96
    form.Size = Size(round(size[0] * scale), round(size[1] * scale))
    try:
        api._transparency = PetTransparency(form)
    except Exception as error:
        # Keeping her see-through after system changes is a repair, not a condition: when it cannot be set up, the
        # window is made see-through once, as before, and the rest of this setup (the microphone for her page) goes on.
        api._transparency = None
        print(f'pet: transparency will not be restored after system changes ({type(error).__name__}: {error})',
              file=sys.stderr)
        try:
            see_through(form)
        except Exception as again:
            print(f'pet: the window could not be made see-through ({type(again).__name__}: {again})', file=sys.stderr)
    from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState

    def on_permission(_sender, args):
        if args.PermissionKind == CoreWebView2PermissionKind.Microphone and same_origin(str(args.Uri), base):
            args.State = CoreWebView2PermissionState.Allow

    def on_ready(sender, args):
        if args.IsSuccess:
            sender.CoreWebView2.PermissionRequested += on_permission
            if any(api._handover.get('audio', {}).values()):
                # Grant the same host-only microphone permission without opening a capture stream. Chromium then
                # exposes device labels, including outputs, even when the handed-over microphone is switched off.
                try:
                    api._audio_permission = sender.CoreWebView2.Profile.SetPermissionStateAsync(
                        CoreWebView2PermissionKind.Microphone, base, CoreWebView2PermissionState.Allow)
                except Exception:
                    api._audio_error = 'The desktop window could not access your audio device list.'

    form.webview.CoreWebView2InitializationCompleted += on_ready


def placed_linux(geo: dict | None) -> dict:
    """The geometry to open with on Linux (Qt logical px): the saved one while its centre is on a screen, else the
    default size at the bottom right of the primary screen's available geometry."""
    from qtpy.QtWidgets import QApplication
    app = QApplication.instance()
    screens = app.screens() if app else []
    if geo and screens:
        cx, cy = geo['x'] + geo['width'] // 2, geo['y'] + geo['height'] // 2
        if any(s.geometry().contains(cx, cy) for s in screens):
            return geo
    width, height = DEFAULT_SIZE
    primary = app.primaryScreen() if app else None
    if primary is not None:
        work = primary.availableGeometry()
        return {'x': work.x() + work.width() - width - MARGIN, 'y': work.y() + work.height() - height - MARGIN,
                'width': width, 'height': height}
    return {'x': None, 'y': None, 'width': width, 'height': height}


def keep_media_requests_asked() -> None:
    """Linux, before webview.start(): take FAKE_MEDIA_UI out of what pywebview's Qt backend adds to
    QTWEBENGINE_CHROMIUM_FLAGS, so that prepare_linux()'s rule really decides who gets the microphone.

    pywebview 6.2.1 (webview/platforms/qt.py, BrowserView.__init__) appends that switch with
    webview.util.environ_append right before it makes the web profile, and Chromium reads the variable once, when that
    profile starts it. With the switch, Chromium grants getUserMedia (microphone and camera, to any page) by itself and
    Qt's featurePermissionRequested is never emitted. qt.py takes environ_append by name from webview.util when
    webview.start() imports it, so the filter goes on webview.util first (and on webview.platforms.qt as well when it
    is imported already). Every other switch, and whatever the person set in the variable, stays as it is."""
    util = importlib.import_module('webview.util')
    original = getattr(util, 'environ_append', None)
    if original is None or getattr(original, 'pet_filtered', False):
        return

    def environ_append(key, *values, **options):
        if key == 'QTWEBENGINE_CHROMIUM_FLAGS':
            values = tuple(value for value in values if value != FAKE_MEDIA_UI)
            if not values:
                return None
        return original(key, *values, **options)

    environ_append.pet_filtered = True
    util.environ_append = environ_append
    qt = sys.modules.get('webview.platforms.qt')
    if qt is not None and hasattr(qt, 'environ_append'):
        qt.environ_append = environ_append


# ── Linux: Chromium's sandbox around her page ──────────────────────────────────────────────────────────────────────
# Chromium's sandbox has two layers on Linux: a seccomp filter on each renderer, and namespaces of its own (a user and
# a pid namespace) around them, which an unprivileged program may make only where the kernel lets it. pet.py never
# switches it off: where the namespaces are refused, Chromium keeps the seccomp filter alone (linux-check's pet job
# measures both layers on Ubuntu's restriction), and her window's Python goes under her AppArmor profile when her
# profiles are installed (enter_apparmor_profile). What her page got is pet.log's line once it is alive (sandbox_line).
def _knob(path) -> str | None:
    """A kernel setting from /proc/sys, or None where this kernel has none."""
    try:
        return Path(path).read_text(encoding='ascii').strip()
    except (OSError, ValueError):
        return None


def qt_webengine_process(env=None) -> Path | None:
    """Linux: the QtWebEngineProcess her window's Chromium runs as (PyQt6-WebEngine-Qt6's in this Python, or
    QTWEBENGINEPROCESS_PATH), by its real path and found without loading Qt; None when there is none."""
    env = os.environ if env is None else env
    named = str(env.get('QTWEBENGINEPROCESS_PATH') or '')
    if named:
        path = Path(named)
    else:
        try:
            spec = importlib.util.find_spec('PyQt6')
        except (ImportError, ValueError):
            return None
        locations = list(spec.submodule_search_locations or []) if spec is not None else []
        if not locations:
            return None
        path = Path(locations[0]) / 'Qt6' / 'libexec' / 'QtWebEngineProcess'
    return Path(os.path.realpath(path)) if path.is_file() else None


def _apparmor_quoted(path) -> str:
    """`path` as an AppArmor profile names it: in double quotes, its glob and quote characters escaped."""
    return '"' + re.sub(r'([\\"*?\[\]{}^])', r'\\\1', str(path)) + '"'


def apparmor_script(root=ROOT) -> Path:
    """Linux: this folder's scripts/pet_apparmor.sh by its real path, as the kernel names it when it executes it."""
    return Path(os.path.realpath(Path(root) / APPARMOR_SCRIPT))


def apparmor_profile(process, root=ROOT) -> str:
    """Linux: the AppArmor profiles that let her window make the user namespaces of Chromium's sandbox, written as
    Ubuntu writes its own for the programs that need them (flags=(unconfined), userns). `pet.py --apparmor-profile`
    prints them; README "On Linux" says where they go. Their names are her window's instance name, one per OpenAmika
    folder, and that name + QT_PROFILE.

    Two of her window's processes make user namespaces: pet.py's own Python, which is Chromium's browser process and
    makes the first one (for the zygote it starts), and the zygote, a QtWebEngineProcess, which makes a second one
    inside it. Each profile names a file by its path, and the kernel puts a program under the profile that names the
    file it executes, when it executes it: for a script, by the script's path, before its interpreter is loaded, as for
    Ubuntu's own profiles of shell programs. The first names this folder's scripts/pet_apparmor.sh, which pet.py
    executes with its own command line (through_script); the Python that the script then runs in its place keeps the
    profile, since a profile in unconfined mode passes itself on to a program that no profile names. The second names
    `process`, this install's QtWebEngineProcess. Nothing has to ask AppArmor for them, which Ubuntu's
    apparmor_restrict_unprivileged_unconfined turns into a stack. A path rule for her venv's Python would cover every
    program of it on this system, since that python is a link to it."""
    name = instance_name(root)
    return ("# OpenAmika: the user namespaces of Chromium's sandbox for her desktop pet window\n"
            '# (envs/brain/bin/python pet.py --apparmor-profile). The kernel puts each program below under its\n'
            "# profile when it executes it: this folder's scripts/pet_apparmor.sh, which pet.py executes when it\n"
            "# starts, with its own command line, so that her window's Python runs under that profile and makes\n"
            '# the first of them, and the QtWebEngineProcess, which makes the second. A path for that Python\n'
            '# here would cover every program it runs on this system.\n'
            'abi <abi/4.0>,\n'
            'include <tunables/global>\n\n'
            f'profile {name} {_apparmor_quoted(apparmor_script(root))} flags=(unconfined) {{\n'
            '  userns,\n'
            '}\n\n'
            f'profile {name}{QT_PROFILE} {_apparmor_quoted(process)} flags=(unconfined) {{\n'
            '  userns,\n'
            '}\n')


def apparmor_profile_installed(process, folder=APPARMOR_DIR, root=ROOT) -> bool:
    """Linux: whether the profiles in /etc/apparmor.d give her window the userns rule: this folder's
    scripts/pet_apparmor.sh and this very QtWebEngineProcess each named, quoted as apparmor_profile() writes them, in
    a file there that has `userns,` (README "On Linux" puts both in one)."""
    needles = {_apparmor_quoted(apparmor_script(root)), _apparmor_quoted(process)}
    found = set()
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return False
    for entry in entries:
        try:
            if not entry.is_file() or entry.stat().st_size > 1 << 16:
                continue
            text = Path(entry.path).read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if re.search(r'^\s*userns\s*,', text, re.M):
            found |= {needle for needle in needles if needle in text}
    return found == needles


def apparmor_label(attr=APPARMOR_ATTR) -> str | None:
    """Linux: the AppArmor label this thread runs under ("unconfined", or "<profile> (<mode>)"), from attr/apparmor/
    (attr/ on kernels before 5.8); None where neither can be read."""
    for path in (Path(attr) / 'apparmor' / 'current', Path(attr) / 'current'):
        try:
            label = path.read_text('utf-8', 'replace').strip('\0\n ')
        except OSError:
            continue
        if label:
            return label
    return None


def label_profile(label) -> str:
    """The profile's name in an AppArmor label: "openamika-pet-… (unconfined)" -> "openamika-pet-…"."""
    return re.sub(r' \([a-z_ ]+\)$', '', str(label or ''))


def change_onexec(profile, attr=APPARMOR_ATTR) -> None:
    """Linux: ask AppArmor to run this thread under `profile` from its next exec on, as aa-exec does ("exec
    <profile>" in one write to attr/apparmor/exec, or attr/exec on kernels before 5.8). OSError when AppArmor
    refuses (ENOENT: no profile of that name is loaded)."""
    data = f'exec {profile}'.encode('utf-8')
    missing = None
    for path in (Path(attr) / 'apparmor' / 'exec', Path(attr) / 'exec'):
        try:
            handle = os.open(path, os.O_WRONLY | getattr(os, 'O_CLOEXEC', 0))
        except FileNotFoundError as error:
            missing = missing or error
            continue
        try:
            os.write(handle, data)
            return
        finally:
            os.close(handle)
    raise missing or FileNotFoundError(errno.ENOENT, 'no AppArmor attribute to write', str(attr))


def _start_again() -> None:
    """Execute this program again in this process (same pid, process group, environment and open standard streams),
    with the command line it was started with, the interpreter's own options included (sys.orig_argv)."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.flush()
    os.execv(sys.executable, list(sys.orig_argv))


def script_closed(root=ROOT, python=None, executable=None) -> str | None:
    """Linux: why pet.py cannot execute scripts/pet_apparmor.sh here (through_script), in words for pet.log, or None
    when it can: the script is there with its first line as it ships (a Windows line end after "#!/bin/sh" would be
    read as part of the shell's name), it and this Python may be executed, and Python knows its own program file.
    python and executable stand in for sys.executable and os.access(…, X_OK) in tests."""
    python = sys.executable if python is None else python
    executable = executable or (lambda path: os.access(path, os.X_OK))
    script = Path(root) / APPARMOR_SCRIPT
    if not python:
        return 'Python does not know its own program file (sys.executable is empty)'
    try:
        with open(script, 'rb') as handle:
            first = handle.readline(64)
    except OSError as error:
        return f'{APPARMOR_SCRIPT} cannot be read ({error.strerror or error})'
    if first != b'#!/bin/sh\n':
        return (f'the first line of {APPARMOR_SCRIPT} is not "#!/bin/sh" alone ({first[:40]!r}: a Windows line end '
                'after it, say, which the kernel would read as part of the name)')
    if not executable(script):
        return (f'{APPARMOR_SCRIPT} may not be executed: it has no executable bit (chmod +x {APPARMOR_SCRIPT}), or her '
                'folder is mounted noexec')
    if not executable(python):
        return f'its Python {python} may not be executed (a noexec mount, or a link to a Python that is gone)'
    return None


def through_script(root=ROOT, orig_argv=None) -> None:
    """Linux: execute this folder's scripts/pet_apparmor.sh in this process with this Python's own command line after
    it, its first word as sys.executable names it ("<python> <its options> pet.py <arguments>"), which the script runs
    in its place (exec "$@"). The kernel puts the process under the AppArmor profile that names the script's path when
    it executes the script, and the Python keeps it: nothing has to ask AppArmor. The pid, process group, start time,
    working directory, open standard streams and command line stay (its first word may become the absolute path of
    the same Python); /bin/sh may set the variables of SHELL_VARIABLES on the way, which enter_apparmor_profile() puts
    back. OSError when the kernel will not execute the script."""
    orig_argv = list(sys.orig_argv) if orig_argv is None else list(orig_argv)
    script = str(apparmor_script(root))
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.flush()
    os.execv(script, [script, sys.executable, *orig_argv[1:]])


def _put_back_shell(env) -> None:
    """After through_script: the variables of SHELL_VARIABLES as the environment had them before /bin/sh ran
    (APPARMOR_SHELL), so that her window's programs get the environment it was started with."""
    saved = env.pop(APPARMOR_SHELL, None)
    if saved is None:
        return
    try:
        values = json.loads(saved)
    except ValueError:
        return
    if not isinstance(values, dict):
        return
    for variable in SHELL_VARIABLES:
        value = values.get(variable)
        if isinstance(value, str):
            env[variable] = value
        else:
            env.pop(variable, None)


def enter_apparmor_profile(env=None, knob=None, label=None, process=None, installed=None, change=None,
                           restart=None, closed=None, through=None, say=None):
    """Linux, at the start of the window's own process, before anything else: where only a program under an AppArmor
    profile of its own may make user namespaces (kernel.apparmor_restrict_unprivileged_userns = 1, Ubuntu 23.10 and
    later) and her profiles are installed (apparmor_profile_installed), put this process under hers. Chromium's
    browser process is this Python, so the first user namespace of its sandbox is made here; her QtWebEngineProcess
    gets its own profile by its path.

    First by executing scripts/pet_apparmor.sh with this Python's own command line (script_closed, through_script):
    the kernel puts it under the profile that names the script's path, and the Python the script runs in its place
    keeps that profile; nothing asks AppArmor, which with kernel.apparmor_restrict_unprivileged_unconfined = 1 (Ubuntu
    26.04's default) stacks the profile on the unconfined program instead. Where that way is closed (the script
    missing, changed or not executable, a noexec mount), the kernel refuses it, or it did not put her window under
    the profile, by asking AppArmor for the profile at the next exec (change_onexec, as aa-exec does) and executing
    pet.py again with its own command line (_start_again). Each way once: APPARMOR_ONCE names the ways taken across
    the exec, and afterwards attr/current says what it came to; what /bin/sh set on the way is put back as it was
    (APPARMOR_SHELL).

    Returns the line for pet.log, or None when there is nothing to say (no restriction, no profiles installed, or this
    process is not unconfined: a confinement of someone else's stays); a line before an exec goes to `say`. It does
    not return when it executes again. A closed way or a refused request costs nothing: her window goes on as it was,
    with Chromium's seccomp filter. knob, label, process, installed, change, restart, closed and through stand in for
    _knob, apparmor_label, qt_webengine_process, apparmor_profile_installed, change_onexec, _start_again,
    script_closed and through_script in tests."""
    env = os.environ if env is None else env
    knob, label = knob or _knob, label or apparmor_label
    process, installed = process or qt_webengine_process, installed or apparmor_profile_installed
    change, restart = change or change_onexec, restart or _start_again
    closed, through = closed or script_closed, through or through_script
    say = say or (lambda line: print(line, file=sys.stderr, flush=True))
    name = instance_name()
    taken = str(env.pop(APPARMOR_ONCE, None) or '').split()
    _put_back_shell(env)
    current = label()
    if current is not None and label_profile(current) == name:
        if not taken:
            how = 'it was started under it'
        elif taken[-1] == 'path':
            how = (f'the kernel put it under it by the path of {APPARMOR_SCRIPT}, which pet.py executed with its own '
                   'command line')
        else:
            how = 'pet.py asked AppArmor for it and started itself again under it'
        return (f'pet: her window runs under her AppArmor profile {name} ({how}), which lets it make the user '
                "namespaces of Chromium's sandbox.")
    if taken and taken != ['path']:
        return (f'pet: pet.py asked AppArmor to run her window under her profile {name} and started itself again, but '
                f'it runs as "{current or "unknown"}"{unconfined_note(knob, current)}: her window goes on as it is.')
    if taken:
        if current != 'unconfined':
            return (f'pet: pet.py executed {APPARMOR_SCRIPT} so that the kernel would put her window under her '
                    f'AppArmor profile {name} by that file\'s path, but it runs as "{current or "unknown"}": her '
                    'window goes on as it is.')
        say(f'pet: pet.py executed {APPARMOR_SCRIPT} so that the kernel would put her window under her AppArmor '
            f'profile {name} by that file\'s path, but it runs as "unconfined" (the profiles AppArmor has loaded may '
            'not name this file), so it asks AppArmor for that profile by its name.')
    else:
        if knob(USERNS_APPARMOR) != '1' or current != 'unconfined' or not getattr(sys, 'orig_argv', None):
            return None
        found = process(env)
        if found is None or not installed(found):
            return None
        why = closed()
        if why is None:
            env[APPARMOR_ONCE] = 'path'
            env[APPARMOR_SHELL] = json.dumps({variable: env.get(variable) for variable in SHELL_VARIABLES})
            try:
                through()
            except OSError as error:
                env.pop(APPARMOR_ONCE, None)
                env.pop(APPARMOR_SHELL, None)
                why = f'executing it failed: {error.strerror or error}'
            else:
                return None                          # a stand-in that did not execute anything
        say(f'pet: pet.py cannot execute {APPARMOR_SCRIPT} here ({why}), so it asks AppArmor for her profile {name} '
            'by its name instead.')
    try:
        change(name)
    except OSError as error:
        folder = APPARMOR_DIR.as_posix()
        if error.errno == errno.ENOENT:
            return (f'pet: her AppArmor profiles are in {folder}, but AppArmor has not loaded them, so her window runs '
                    f'without them: load them with "sudo apparmor_parser -r {folder}/openamika-pet" (README "On '
                    'Linux") and open her window again.')
        return (f'pet: her AppArmor profiles are in {folder}, but AppArmor refused to run her window under hers '
                f'({error.strerror or error}{unconfined_note(knob)}), so her window runs without it.')
    env[APPARMOR_ONCE] = ' '.join([*taken, 'request'])
    try:
        restart()
    except OSError as error:
        env.pop(APPARMOR_ONCE, None)
        return (f'pet: pet.py could not start itself again under her AppArmor profile {name} ({error}): her window '
                'goes on without it.')
    return None                                      # a stand-in that did not execute anything


def unconfined_note(knob=None, current=None) -> str:
    """'; kernel.apparmor_restrict_unprivileged_unconfined = 1 here …' where Ubuntu's second setting is on, which turns
    an unconfined program's request for a profile into a stack of that profile on "unconfined" (its kernel log says
    "change_profile unprivileged unconfined converted to stacking"); '' otherwise. `current`: the label it came to."""
    if (knob or _knob)(UNCONFINED_APPARMOR) != '1':
        return ''
    if current and '//&' in current:
        return ('; kernel.apparmor_restrict_unprivileged_unconfined = 1 here, so AppArmor stacked the profile on the '
                'unconfined program that asked for it instead of moving it under it')
    return ('; kernel.apparmor_restrict_unprivileged_unconfined = 1 here, which keeps an unconfined program from moving '
            'itself under a profile')


def chromium_processes(root=None, proc=Path('/proc')) -> list:
    """Linux: her window's Chromium processes, the QtWebEngineProcess ones below process `root` (this one) in /proc,
    each as {'pid', 'seccomp', 'nspid', 'no_sandbox'}: Seccomp and NSpid of its status, and whether its command line
    has --no-sandbox (both can be read even where Chromium made the process non-dumpable)."""
    root = os.getpid() if root is None else int(root)
    found, children = {}, {}
    try:
        entries = [entry for entry in Path(proc).iterdir() if entry.name.isdigit()]
    except OSError:
        return []
    for entry in entries:
        try:
            status = (entry / 'status').read_text('utf-8', 'replace')
            command = (entry / 'cmdline').read_bytes()
        except OSError:
            continue
        fields = dict(re.findall(r'^(\w+):[ \t]*(.*)$', status, re.M))
        try:
            pid, parent = int(entry.name), int(fields.get('PPid', ''))
        except ValueError:
            continue
        children.setdefault(parent, []).append(pid)
        found[pid] = {'pid': pid, 'name': fields.get('Name', '').strip(), 'seccomp': fields.get('Seccomp', '').strip(),
                      'nspid': fields.get('NSpid', '').strip(),
                      'no_sandbox': b'--no-sandbox' in re.split(rb'[\0 ]', command)}
    below, frontier = [], list(children.get(root, ()))
    while frontier:
        pid = frontier.pop()
        below.append(pid)
        frontier += children.get(pid, ())
    return [{key: found[pid][key] for key in ('pid', 'seccomp', 'nspid', 'no_sandbox')}
            for pid in sorted(below) if found[pid]['name'] == QT_PROCESS]


def sandbox_state(procs) -> str | None:
    """What Chromium's sandbox holds her page with, from chromium_processes(): 'namespaces' (a renderer with its
    seccomp filter, mode 2, in a pid namespace of its own: NSpid names it twice or more), 'seccomp' (the filter, in no
    namespace of its own), 'off' (no filter anywhere, and --no-sandbox), or None (no renderer to tell by yet)."""
    filtered = [info for info in procs if info.get('seccomp') == '2']
    if any(len(str(info.get('nspid') or '').split()) > 1 for info in filtered):
        return 'namespaces'
    if filtered:
        return 'seccomp'
    if any(info.get('no_sandbox') for info in procs):
        return 'off'
    return None


def sandbox_line(state, env=None, knob=None, label=None) -> str | None:
    """pet.log's line for sandbox_state(): what Chromium's sandbox holds her page with, and when a layer is missing,
    why (what this system refuses, or who switched it off) and what gives it back. None for None. knob and label stand
    in for _knob and apparmor_label in tests."""
    env = os.environ if env is None else env
    knob, label = knob or _knob, label or apparmor_label
    if state == 'namespaces':
        return ("pet: her page runs in Chromium's sandbox with both of its layers: the seccomp filter, and namespaces "
                'of its own (her renderer has a pid namespace of its own).')
    if state == 'seccomp':
        kernel = next((f'{path.parent.name}.{path.name}' for path in USERNS_KERNEL if knob(path) == '0'), None)
        if kernel:
            why = f'this kernel lets no unprivileged program make user namespaces ({kernel} = 0).'
        elif knob(USERNS_APPARMOR) == '1':
            current, name = label(), instance_name()
            if current is not None and label_profile(current) == name:
                why = (f'her window runs under her AppArmor profile {name}, and Chromium still made no namespaces of '
                       "its own (AppArmor's lines in the kernel log may say why: sudo dmesg | grep apparmor).")
            elif current not in (None, 'unconfined'):
                why = ('this system lets a program make user namespaces only under an AppArmor profile that allows '
                       f'them (kernel.apparmor_restrict_unprivileged_userns = 1), and her window runs as "{current}".')
            else:
                why = ('this system lets a program make user namespaces only under an AppArmor profile of its own '
                       '(kernel.apparmor_restrict_unprivileged_userns = 1, Ubuntu 23.10 and later), and her window '
                       'runs under none. For that layer too, install the profiles that "pet.py --apparmor-profile" '
                       'prints (README "On Linux") and open her window again.')
        else:
            why = 'Chromium could not make them here.'
        return ("pet: her page runs in Chromium's sandbox with its seccomp filter, but without its namespace layer "
                '(her renderer has no pid namespace of its own): ' + why)
    if state == 'off':
        if env.get('QTWEBENGINE_DISABLE_SANDBOX'):
            why = 'QTWEBENGINE_DISABLE_SANDBOX is set for her window.'
        elif '--no-sandbox' in str(env.get('QTWEBENGINE_CHROMIUM_FLAGS') or '').split():
            why = ('QTWEBENGINE_CHROMIUM_FLAGS has --no-sandbox (pywebview adds it itself on Arch Linux, Manjaro, '
                   'NixOS, RHEL and Pop!_OS).')
        else:
            why = 'its processes were started with --no-sandbox.'
        return "pet: her page runs without Chromium's sandbox: " + why
    return None


def say_sandbox(wait=15.0, step=0.5, procs=None, line=None) -> None:
    """Linux, once her page is alive (a thread of its own): pet.log's sandbox_line() for what /proc shows of her
    window's Chromium, as soon as a renderer tells it (within `wait` seconds; nothing said otherwise). Never
    raises: it only reports."""
    procs, line = procs or chromium_processes, line or sandbox_line
    deadline = time.monotonic() + wait
    try:
        while True:
            state = sandbox_state(procs())
            if state is not None or time.monotonic() >= deadline:
                break
            time.sleep(step)
        said = line(state)
        if said:
            print(said, file=sys.stderr, flush=True)
    except Exception as error:
        with contextlib.suppress(Exception):
            print(f"pet: what Chromium's sandbox holds her page with could not be read ({type(error).__name__}: "
                  f'{error})', file=sys.stderr, flush=True)


def qt_platform(env=None) -> str | None:
    """Linux, before Qt starts: on GNOME's or KDE Plasma's Wayland session, where a window may not keep itself above
    the others or say where it opens, QT_QPA_PLATFORM=xcb;wayland for this process. Her window then runs through
    XWayland (the session's DISPLAY), where both work as on X11, and natively on Wayland when Qt's X11 plugin cannot
    load (Qt tries the names in order). Returns the line for pet.log, or None: a platform the person chose stays, and
    so does native Wayland on other compositors (Sway, Hyprland), whose window rules decide."""
    env = os.environ if env is None else env
    if env.get('QT_QPA_PLATFORM') or not env.get('WAYLAND_DISPLAY') or not env.get('DISPLAY'):
        return None
    desktops = {part.strip().upper() for part in str(env.get('XDG_CURRENT_DESKTOP') or '').split(':')}
    desktop = 'GNOME' if 'GNOME' in desktops else 'KDE Plasma' if 'KDE' in desktops else None
    if desktop is None:
        return None
    env['QT_QPA_PLATFORM'] = 'xcb;wayland'
    return (f'pet: {desktop} on Wayland: her window runs through XWayland (QT_QPA_PLATFORM=xcb;wayland, for this '
            'window only), where it stays on top and opens where you left it; QT_QPA_PLATFORM=wayland keeps it native.')


def x11_compositor(library='libX11.so.6'):
    """Linux on X11: whether a compositing manager runs (it owns the _NET_WM_CM_S<screen> selection), asked through
    libX11, which Qt's X11 plugin loads anyway; None when that cannot be asked."""
    try:
        x11 = ctypes.CDLL(library)
        x11.XOpenDisplay.argtypes, x11.XOpenDisplay.restype = [ctypes.c_char_p], ctypes.c_void_p
        x11.XDefaultScreen.argtypes, x11.XDefaultScreen.restype = [ctypes.c_void_p], ctypes.c_int
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XGetSelectionOwner.argtypes, x11.XGetSelectionOwner.restype = [ctypes.c_void_p, ctypes.c_ulong], ctypes.c_ulong
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    except (OSError, AttributeError):
        return None
    display = x11.XOpenDisplay(None)
    if not display:
        return None
    try:
        atom = x11.XInternAtom(display, f'_NET_WM_CM_S{x11.XDefaultScreen(display)}'.encode('ascii'), 0)
        return bool(x11.XGetSelectionOwner(display, atom))
    finally:
        x11.XCloseDisplay(display)


def compositor_warning(env=None, compositor=None):
    """Linux: the line for pet.log when her window will run on an X11 desktop without a compositor, where her
    see-through window shows in a black box; None otherwise (and under Wayland, whose compositor always draws it)."""
    env = os.environ if env is None else env
    platform = str(env.get('QT_QPA_PLATFORM') or '')
    if env.get('WAYLAND_DISPLAY') or not env.get('DISPLAY') or (platform and not platform.startswith('xcb')):
        return None
    if (compositor or x11_compositor)() is not False:
        return None
    return ('pet: no compositor runs on this X11 desktop, so her see-through window shows in a black box: start one '
            "(picom, say, or your desktop's own) and open her window again.")


def ask_every_time(profile) -> bool:
    """Linux: Qt 6.8 and later may keep a profile's permission answers (QWebEngineProfile.persistentPermissionsPolicy:
    by Qt's documentation on disk for a profile with a folder, as pywebview's is) and give a kept answer without
    emitting permissionRequested. AskEveryTime keeps none, so prepare_linux()'s rule decides every request. True when
    it was set; False on a Qt without that policy, where nothing changes."""
    policy = getattr(getattr(type(profile), 'PersistentPermissionsPolicy', None), 'AskEveryTime', None)
    setter = getattr(profile, 'setPersistentPermissionsPolicy', None)
    if policy is None or setter is None:
        return False
    setter(policy)
    return True


def prepare_linux(window, api: PetApi, base: str, saved_geo: dict | None, saver: GeometrySaver) -> None:
    """pywebview's before_show on Linux (Qt6 WebEngine, UI thread): true transparency, frameless + always-on-top,
    logical placement, strict same-origin microphone permission, and thread-safe main-thread zoom."""
    from qtpy import QtCore
    from qtpy.QtGui import QColor
    from qtpy.QtWebEngineWidgets import QWebEnginePage
    from qtpy.QtWidgets import QApplication, QWidget

    form = window.native
    flags = form.windowFlags() | QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.WindowStaysOnTopHint
    form.setWindowFlags(flags)
    form.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
    view = form.webview
    view.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
    view.setAttribute(QtCore.Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
    view.setStyleSheet('background: transparent;')
    page = view.page()
    page.setBackgroundColor(QColor(0, 0, 0, 0))

    # her rule below is the only one that answers a page's request: Qt 6.8 and later would otherwise keep each answer
    # in her profile folder and give it again later without asking (ask_every_time)
    try:
        ask_every_time(page.profile())
    except Exception as error:
        print(f"pet: Qt may keep her window's permission answers in its profile ({type(error).__name__}: {error})",
              file=sys.stderr, flush=True)

    # her page's HTTP cache (her model, about 150 MB) goes into her own folder, next to the profile pywebview gives
    # it, instead of Qt's default ~/.cache/<app name>/QtWebEngine. pywebview has asked for her page already, and the
    # change restarts the profile's network side: her page is asked for again after it.
    try:
        profile, cache = page.profile(), str(PROFILE / 'http-cache')
        if profile.cachePath() != cache:
            profile.setCachePath(cache)
            view.setUrl(QtCore.QUrl(pet_url(base)))
    except Exception as error:
        print(f"pet: her page's cache stays in Qt's own folder ({type(error).__name__}: {error})", file=sys.stderr,
              flush=True)

    geo = placed_linux(saved_geo)
    form.resize(geo['width'], geo['height'])
    if geo['x'] is not None and geo['y'] is not None:
        form.move(geo['x'], geo['y'])
    with saver.lock:
        saver.geo.update(geo)

    # pywebview's default WebPage handler grants mic/camera to every origin; replace with strict same-origin mic only.
    # Chromium asks this handler only without FAKE_MEDIA_UI (keep_media_requests_asked); the variable was read when the
    # profile started Chromium, so what it says now is what this window runs with.
    if FAKE_MEDIA_UI in os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', '').split():
        print(f'pet: QTWEBENGINE_CHROMIUM_FLAGS has {FAKE_MEDIA_UI}: in this window Chromium gives the microphone and '
              'camera to any page without asking, so the rule "her own page, the microphone only" does not hold',
              file=sys.stderr, flush=True)
    for signal in ('featurePermissionRequested', 'permissionRequested'):
        try:
            getattr(page, signal).disconnect()   # every handler: pywebview's grants mic and camera to every origin
        except (AttributeError, TypeError, RuntimeError):
            pass                                 # none connected, or a Qt before 6.8 (no permissionRequested)

    def logged(origin, kind, granted):
        # after the answer, and never raising: an exception in a Qt slot ends PyQt's process
        with contextlib.suppress(Exception):
            print(permission_line(origin, kind, granted), file=sys.stderr, flush=True)

    requested = getattr(page, 'permissionRequested', None)
    if requested is not None:
        # Qt 6.8 and later (brain/requirements-pet.txt): one QWebEnginePermission per request; the older
        # featurePermissionRequested is deprecated there, and nothing answers it now
        from qtpy.QtWebEngineCore import QWebEnginePermission
        microphone = QWebEnginePermission.PermissionType.MediaAudioCapture

        def on_permission(permission):
            kind, origin = permission.permissionType(), permission.origin().toString()
            granted = kind == microphone and same_origin(origin, base)
            if granted:
                permission.grant()
            else:
                permission.deny()
            logged(origin, kind, granted)

        form._pet_on_permission = on_permission
        requested.connect(on_permission)
    else:
        def on_permission(origin, feature):
            granted = feature == QWebEnginePage.Feature.MediaAudioCapture and same_origin(origin.toString(), base)
            policy = (QWebEnginePage.PermissionPolicy.PermissionGrantedByUser if granted
                      else QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)
            page.setFeaturePermission(origin, feature, policy)
            logged(origin.toString(), feature, granted)

        form._pet_on_permission = on_permission
        page.featurePermissionRequested.connect(on_permission)

    if any(api._handover.get('audio', {}).values()):
        try:
            from qtpy.QtWebEngineCore import QWebEnginePermission
            perm = page.profile().queryPermission(
                QtCore.QUrl(base), QWebEnginePermission.PermissionType.MediaAudioCapture)
            if perm.isValid():
                perm.grant()
        except Exception as error:
            # without it her page sees no device names, and the hand-over of named devices cannot work: say so
            api._audio_error = 'The desktop window could not access your audio device list.'
            print(f'pet: her microphone could not be allowed ahead of the audio hand-over ({type(error).__name__}: '
                  f'{error})', file=sys.stderr, flush=True)

    class _QtZoomer(QtCore.QObject):
        trigger = QtCore.Signal(float)

    zoomer = _QtZoomer(form)

    def apply_zoom(factor: float):
        rect = (form.x(), form.y(), form.width(), form.height())
        screen = QWidget.screen(form) or QApplication.primaryScreen()
        max_height = screen.availableGeometry().height() if screen else rect[3]
        left, top, width, height = zoomed(rect, factor, MIN_SIZE, max_height)
        form.setGeometry(left, top, width, height)

    zoomer.trigger.connect(apply_zoom, QtCore.Qt.ConnectionType.QueuedConnection)
    api._zoomer = zoomer
    api._zoom_qt = zoomer.trigger.emit

    # dragging her: the desktop moves the window (PetApiLinux.start_move), on the Qt thread, while the button is held
    class _QtMover(QtCore.QObject):
        trigger = QtCore.Signal(object)

    mover = _QtMover(form)

    def start_move(answer):
        try:
            handle = form.windowHandle()
            answer['ok'] = bool(handle is not None and handle.startSystemMove())
        except Exception as error:
            answer['error'] = f'{type(error).__name__}: {error}'
        finally:
            answer['done'].set()

    mover.trigger.connect(start_move, QtCore.Qt.ConnectionType.QueuedConnection)
    api._mover = mover
    if hasattr(api, '_move_qt'):
        api._move_qt = mover.trigger.emit


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--url', help='the web UI address (default: http://localhost:<settings.json chat_port>)')
    ap.add_argument('--debug', action='store_true', help="pywebview's debug mode: developer tools, context menu")
    ap.add_argument('--power', action='store_true', help='she was on in the page that sent her here: switch her on')
    ap.add_argument('--mic', action='store_true', help='the microphone was on there too: switch it on as well')
    ap.add_argument('--voice-output', action=argparse.BooleanOptionalAction, default=None,
                    help='preserve whether spoken replies were enabled in the page')
    ap.add_argument('--close-with', type=int, metavar='PID', help='close the window when this process ends')
    if sys.platform == 'linux':
        ap.add_argument('--apparmor-profile', action='store_true',
                        help="print the AppArmor profiles that let her window make the user namespaces of Chromium's "
                             "sandbox, its second layer after the seccomp filter: one for this folder's "
                             'scripts/pet_apparmor.sh, which pet.py executes to go under it, and one for its '
                             'QtWebEngineProcess (Ubuntu 23.10 and later; README "On Linux")')
    args = ap.parse_args(argv)
    is_linux = sys.platform == 'linux'
    if is_linux and args.apparmor_profile:
        process = qt_webengine_process()
        if process is None:
            print('Qt6 WebEngine is not installed in this Python, so there is no QtWebEngineProcess to name. Install it '
                  f'once:\n    "{sys.executable}" -m pip install -r {REQUIREMENTS}', file=sys.stderr)
            return 2
        print(apparmor_profile(process), end='')
        return 0
    if os.name != 'nt' and not is_linux:
        print('Her desktop pet window is supported on Windows and Linux only: open the page in your browser instead.',
              file=sys.stderr)
        return 2
    if is_linux and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        print('Her desktop pet window needs a graphical session (DISPLAY or WAYLAND_DISPLAY).', file=sys.stderr)
        return 2
    if is_linux and argv is None:
        # started as a program (sys.orig_argv is its own command line), before Qt, a socket or a thread exists: this
        # may execute pet.py again for her AppArmor profile, in this same process (enter_apparmor_profile)
        said = enter_apparmor_profile()
        if said:
            print(said, file=sys.stderr, flush=True)
    try:
        import webview
    except ImportError:
        launcher = './start_openamika.sh' if is_linux else 'Start_OpenAmika.bat'
        print('Her desktop pet window needs pywebview, which is not installed in this Python. Install it once:\n'
              f'    "{sys.executable}" -m pip install -r {REQUIREMENTS}\n'
              f'(from this folder; {launcher} opens the page in your browser meanwhile)', file=sys.stderr)
        return 2
    if is_linux:
        try:
            import qtpy  # noqa: F401
            from qtpy import QtWebEngineWidgets  # noqa: F401
        except ImportError as error:
            print(f'Her desktop pet window on Linux could not load Qt6 WebEngine: {type(error).__name__}: {error}',
                  file=sys.stderr)
            if qt_packages_installed() and qt_own_file(error):
                print("One of Qt's own files is missing or does not fit the rest (an install that was stopped half-way, "
                      'say). Install its packages again, from this folder:\n'
                      f'    "{sys.executable}" -m pip install --force-reinstall -r {REQUIREMENTS}\n'
                      '(./start_openamika.sh opens the page in your browser meanwhile)', file=sys.stderr)
            elif qt_packages_installed():
                print('Its packages are installed, so pip will not help: the line above names what is missing (often '
                      'a system library; README "Desktop pet mode" lists the ones Qt needs). '
                      './start_openamika.sh opens the page in your browser meanwhile.', file=sys.stderr)
            else:
                print('It needs PyQt6-WebEngine and qtpy. Install them once:\n'
                      f'    "{sys.executable}" -m pip install -r {REQUIREMENTS}\n'
                      '(from this folder; ./start_openamika.sh opens the page in your browser meanwhile)',
                      file=sys.stderr)
            return 2
    base = (args.url or chat_url(ROOT / 'settings.json')).rstrip('/')
    if not reachable(base):
        pet_launcher = './start_openamika_pet.sh' if is_linux else 'Start_OpenAmika_Pet.bat'
        print(f'OpenAmika is not answering at {base}: start her first ({pet_launcher} opens this window '
              'when she is up), or pass --url.', file=sys.stderr)
        return 1
    if os.name == 'nt':
        list(webview.screens)        # a lazy property: this loads pywebview's Windows backend, and webview.renderer
        if webview.renderer != 'edgechromium':      # without WebView2 pywebview falls back to Internet Explorer
            print('Her desktop pet window needs the Microsoft Edge WebView2 Runtime (part of Windows 11; for Windows 10: '
                  'https://developer.microsoft.com/microsoft-edge/webview2/).', file=sys.stderr)
            return 2
    name = instance_name()
    held, already = claim_instance(name)
    if already:
        print('Her desktop pet window is already open.', file=sys.stderr)
        return 0
    handles, closing = [held], threading.Event()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if is_linux:
        with contextlib.suppress(OSError):
            os.chmod(STATE_DIR, 0o700)           # her webview profile (cookies, localStorage) is for her user only
    saved_geo = load_geometry(GEOMETRY)
    geo = placed(saved_geo) if os.name == 'nt' else (
        saved_geo or {'x': None, 'y': None, 'width': DEFAULT_SIZE[0], 'height': DEFAULT_SIZE[1]})
    try:
        audio = json.loads(os.environ.get('AMIKA_PET_AUDIO', 'null'))
    except ValueError:
        print('Invalid desktop audio selections.', file=sys.stderr)
        release(handles)
        return 2

    def page_ready():
        handles.append(page_alive(name))
        if is_linux:                             # her renderer runs now: pet.log says what Chromium's sandbox holds
            threading.Thread(target=say_sandbox, name='pet-sandbox', daemon=True).start()

    api = (PetApiLinux if is_linux else PetApi)(base, power=args.power, mic=args.mic, audio=audio,
                                                voice_output=args.voice_output, on_ready=page_ready)
    window = webview.create_window(TITLE, pet_url(base), js_api=api, x=geo['x'], y=geo['y'], width=geo['width'],
                                   height=geo['height'], frameless=True, transparent=True, on_top=True, easy_drag=False,
                                   shadow=False, min_size=MIN_SIZE, background_color='#000000', text_select=False,
                                   zoomable=False)
    api._window = window
    saver = GeometrySaver(GEOMETRY, geo)
    if os.name == 'nt':
        window.events.before_show += lambda window: prepare(window, api, base, (geo['width'], geo['height']))
    else:
        window.events.before_show += lambda window: prepare_linux(window, api, base, saved_geo, saver)
    window.events.moved += saver.moved
    window.events.resized += saver.resized
    window.events.closing += saver.flush
    close_when(window, held, args.close_with, closing)
    try:
        start_kwargs = {'private_mode': False, 'storage_path': str(PROFILE), 'debug': args.debug}
        if is_linux:
            start_kwargs['gui'] = 'qt'
            keep_media_requests_asked()
            for said in (qt_platform(), compositor_warning()):  # before Qt starts: it reads the variables once
                if said:
                    print(said, file=sys.stderr, flush=True)
        webview.start(**start_kwargs)
    except Exception as error:
        print(f'Her desktop pet window could not open: {type(error).__name__}: {error}', file=sys.stderr)
        return 1
    finally:
        closing.set()
        release(handles)                 # before the browser page below opens: it asks "is her window open?"
    saver.flush()
    if api._open_page:
        webbrowser.open(base + '/use')
    return 0


if __name__ == '__main__':
    sys.exit(main())
