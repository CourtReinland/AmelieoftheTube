# Copyright (c) 2026 MekaHime Inc.
# SPDX-License-Identifier: MIT
"""Her desktop pet window, opened and closed from the web UI: the "Desktop pet" button on the Use page.

The window itself is pet.py (repo root): the Use page with ?pet=1 in a frameless, see-through, always-on-top
pywebview window. pet.py runs in the brain environment's Python, where pywebview is an optional install
(brain/requirements-pet.txt). This module runs inside the speech server (speech/api.py: GET /api/pet and
POST /api/pet/open, /api/pet/close, /api/pet/install), which starts that Python, waits until her page is alive in the
window, and can ask the window to close.

How the two processes find each other: pet.py holds a named Windows event on Windows, or on Linux a Unix socket in a
folder that only her user can open (ipc_folder()), for as long as its window lives (event_name() here,
instance_name() there: the same name, made from the folder OpenAmika is in), and makes a second one, "<name>-ready",
when her page in the window has asked for its hand-over. The first handle existing means "her window is open"; setting
the event (Windows) or sending b"close" (Linux) means "close now". No port. On Windows the OS drops both events with
the process; on Linux a socket file that a crashed window left behind refuses connections, which reads as "not open",
and the next window replaces it.

Standard library only: the speech environment has no pywebview and needs none.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import hashlib
import ipaddress
import json
import os
import platform
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
PET = ROOT / 'pet.py'
REQUIREMENTS = ROOT / 'brain' / 'requirements-pet.txt'
LOG = ROOT / 'logs' / 'pet.log'
INSTALL_LOG = ROOT / 'logs' / 'pet-install.log'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

SYNCHRONIZE, EVENT_MODIFY_STATE = 0x00100000, 0x0002
ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED = 2, 5
READY = '-ready'                 # pet.py makes "<event_name()>-ready" when her page in the window is alive
SUN_PATH_MAX = 107               # Linux: the longest path a Unix socket address holds (pet.py SUN_PATH_MAX)
NOT_THERE = (errno.ENOENT, errno.ECONNREFUSED)   # Linux: no socket file, or one that nobody listens on any more
# Linux: what "Install and open" downloads (brain/requirements-pet.txt from PyPI, manylinux x86_64 wheels, 2026-11:
# PyQt6-Qt6 89 MB, PyQt6-WebEngine-Qt6 117 MB, PyQt6 9 MB, pywebview and the rest under 2 MB), and how long pip may take
# for it (about 1 Mbit/s); Windows keeps its 600 s for pywebview's few megabytes.
LINUX_DOWNLOAD_MB = 220
INSTALL_TIMEOUT_S, INSTALL_TIMEOUT_LINUX_S = 600.0, 1800.0
# Linux: the oldest glibc each machine's Qt6 wheels on PyPI are built for (PyQt6 6.12, PyQt6-WebEngine 6.140:
# manylinux_2_34 on x86_64, manylinux_2_39 on aarch64), and the packages pip may take as wheels only: PyQt6 and
# PyQt6-WebEngine also have source archives, which pip would try to build (without Qt's headers, for a long while)
# where no wheel fits
LINUX_GLIBC = {'x86_64': (2, 34), 'aarch64': (2, 39)}
QT_WHEELS_ONLY = 'PyQt6,PyQt6-Qt6,PyQt6-sip,PyQt6-WebEngine,PyQt6-WebEngine-Qt6'
# pip's line for each file it fetches, or takes from its cache: "Downloading PyQt6_Qt6-…whl (88.6 MB)"
FETCHED = re.compile(r'^\s*(?:Downloading|Using cached) \S+ \(([\d.]+) (kB|MB|GB)\)', re.M)

# Linux: what Chromium prints when it stops at its start for want of a sandbox it can use (its "No usable sandbox!",
# or a fatal check in its zygote or its namespace sandbox), and pet.log's line before her window starts once more
# without that sandbox (launch.py PET_SANDBOX_FAILED and PET_SANDBOX_RETRY: keep the two the same)
SANDBOX_FAILED = re.compile(r'No usable sandbox|FATAL:[^\]\n]*(?:zygote|sandbox|credentials)[^\]\n]*\]'
                            r'|Check failed:[^\n]*(?:Credentials|NamespaceSandbox|MoveToNewUserNS)', re.I)
SANDBOX_RETRY = ('pet: Chromium stopped her window at its start: it found no sandbox it could use (its line above). '
                 'So her window runs without that sandbox this time (QTWEBENGINE_DISABLE_SANDBOX=1, for this window '
                 'only); README "On Linux" says what Chromium needs for it.')
SANDBOX_RETRY_HERE = sys.platform == 'linux'     # Qt WebEngine's Chromium; WebView2 on Windows is started once

LOCAL_NAMES = frozenset({'localhost', '127.0.0.1', '::1'})
# a tunnel, a reverse proxy or Tailscale Serve also arrives from 127.0.0.1; each names the real caller in one of these
FORWARDED = ('x-forwarded-for', 'x-forwarded-host', 'x-forwarded-proto', 'forwarded', 'x-real-ip',
             'tailscale-user-login')
RECHECK_S = 10.0                 # "pywebview is missing" is asked again after this long; "it is there" is kept
CHECK = 'import importlib.util, sys; sys.exit(0 if importlib.util.find_spec("webview") else 3)'
CHECK_LINUX = (
    'import importlib.util, sys; f = importlib.util.find_spec; '
    'ok = bool(importlib.util.find_spec("webview") and f("qtpy") and ('
    '(f("PyQt6") and f("PyQt6.QtWebEngineWidgets")) or (f("PySide6") and f("PySide6.QtWebEngineWidgets")))); '
    'sys.exit(0 if ok else 3)'
)

_installed = {}                  # python path -> (verdict, when it was checked)
_child = None                    # the pet.py process this server started (None: none, or she was opened another way)
_lock = threading.Lock()
_k32 = None
# Linux: the install that runs on after POST /api/pet/install has answered (install_start, install_state)
_job = {'thread': None, 'result': None, 'log': None}
_job_lock = threading.Lock()     # one install_start at a time, from its checks to its thread


# ── who may ask ─────────────────────────────────────────────────────────────────────────────────────────────────
def is_local(client_host, headers) -> bool:
    """True when the request comes from this PC itself, straight to the server: only then may a page open a window on
    this desktop. Three things must hold. The caller's address is loopback. Nothing forwarded the request (FORWARDED).
    And the page was addressed by a local name: a web site that points its own domain at 127.0.0.1 (DNS rebinding)
    still sends its domain in Host."""
    try:
        address = ipaddress.ip_address(str(client_host or '').split('%')[0])
    except ValueError:
        return False
    if not (getattr(address, 'ipv4_mapped', None) or address).is_loopback:
        return False
    if any(headers.get(name) for name in FORWARDED):
        return False
    try:
        name = urlsplit('//' + str(headers.get('host') or '')).hostname
    except ValueError:
        return False
    return (name or '').lower() in LOCAL_NAMES


# ── platform support, which Python, and does it have pywebview ─────────────────────────────────────────────────
def supported(env=None) -> bool:
    """True on Windows, or on Linux when a graphical session (DISPLAY or WAYLAND_DISPLAY) is present."""
    if os.name == 'nt':
        return True
    if sys.platform == 'linux':
        env = getattr(os, 'environ', {}) if env is None else env
        return bool(env.get('DISPLAY') or env.get('WAYLAND_DISPLAY'))
    return False


def pet_python(env=None, root=ROOT) -> Path:
    """The Python her window runs in. The launcher names its own (AMIKA_PET_PYTHON: launch.py runs in the brain
    environment, and `launch.py --pet` looks for pywebview there too); without the launcher it is settings.json's
    "brain_python", else the default environment."""
    env = os.environ if env is None else env
    named = str(env.get('AMIKA_PET_PYTHON') or '').strip()
    if named:
        return Path(named)
    root = Path(root)
    try:
        settings = json.loads((root / 'settings.json').read_text(encoding='utf-8-sig'))
        named = str(settings.get('brain_python') or '').strip() if isinstance(settings, dict) else ''
    except (OSError, ValueError):
        named = ''
    if named:
        path = Path(named)
        return path if path.is_absolute() else root / path
    if os.name == 'nt':
        return root / 'envs' / 'brain' / 'Scripts' / 'python.exe'
    return root / 'envs' / 'brain' / 'bin' / 'python'


def has_pywebview(python, fresh=False) -> bool:
    """Whether `python` can import pywebview (and Qt6 WebEngine on Linux). Asked of that Python itself: it is not this
    one. A yes is kept; a no is asked again after RECHECK_S seconds, or at once with fresh=True (after an install)."""
    key = str(python)
    with _lock:
        known = _installed.get(key)
    if known and not fresh and (known[0] or time.monotonic() - known[1] < RECHECK_S):
        return known[0]
    check = CHECK_LINUX if sys.platform == 'linux' else CHECK
    try:
        verdict = subprocess.run([key, '-c', check], cwd=str(ROOT), stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=30, creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        verdict = False
    with _lock:
        _installed[key] = (verdict, time.monotonic())
    return verdict


def forget_pywebview(python=None) -> None:
    """Ask again next time (her window said it has no pywebview after all)."""
    with _lock:
        if python is None:
            _installed.clear()
        else:
            _installed.pop(str(python), None)


# ── the named event (Windows) / the Unix socket in her user's own folder (Linux) ────────────────────────────────
def event_name(root=ROOT) -> str:
    """The name of the event (Windows) or of the Unix socket in ipc_folder() (Linux) pet.py holds while her window is
    open (pet.py instance_name(): keep the two the same). One per OpenAmika folder, so two installs on one PC do not
    see each other's window."""
    key = os.path.normcase(str(Path(root).resolve()))
    digest = hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]
    if os.name == 'nt':
        return r'Local\OpenAmika-pet-' + digest
    return 'openamika-pet-' + digest


def _kernel32():
    global _k32
    if _k32 is None:
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        k32.OpenEventW.restype = wintypes.HANDLE
        k32.SetEvent.argtypes = (wintypes.HANDLE,)
        k32.SetEvent.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.CloseHandle.restype = wintypes.BOOL
        _k32 = k32
    return _k32


def ipc_folder(root=ROOT, env=None) -> Path:
    """Linux: the folder of her window's sockets (pet.py ipc_folder(): keep the two the same).
    $XDG_RUNTIME_DIR/openamika when the session has a runtime folder, else logs/pet-window/ipc in this OpenAmika
    folder."""
    env = os.environ if env is None else env
    runtime = str(env.get('XDG_RUNTIME_DIR') or '')
    if os.path.isabs(runtime):
        return Path(runtime) / 'openamika'
    return Path(root) / 'logs' / 'pet-window' / 'ipc'


def _private(folder) -> bool:
    """True when `folder` is a directory (not a link to one) of this user that nobody else may enter: the only kind
    pet.py makes its sockets in."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


@contextlib.contextmanager
def _unix_address(path: Path):
    """The address to connect the socket file `path` by (pet.py _unix_address): the path, or /proc/self/fd/<n>/<name>
    through an O_PATH descriptor of its folder when the path is longer than a Unix socket address holds."""
    if len(os.fsencode(str(path))) <= SUN_PATH_MAX:
        yield str(path)
        return
    folder = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        yield f'/proc/self/fd/{folder}/{path.name}'
    finally:
        os.close(folder)


def _knock(name, timeout):
    """Linux: ('open', connected socket) when her window listens on `name`; ('gone', None) when nothing does: no
    socket file (ENOENT), a file nobody listens on (ECONNREFUSED: a window that crashed), the folder missing or not
    her user's alone (pet.py never uses such a folder), or a listener of another user; ('unknown', None) for any other
    answer (a full queue's timeout, a refused access): something may be there."""
    folder = ipc_folder()
    if not _private(folder):
        return 'gone', None
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        with _unix_address(folder / (name + '.sock')) as address:
            sock.connect(address)
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
        if struct.unpack('3i', raw)[1] != os.getuid():
            sock.close()
            return 'gone', None
        return 'open', sock
    except OSError as error:
        sock.close()
        return ('gone' if error.errno in NOT_THERE else 'unknown'), None


def running(name=None) -> bool:
    """True while her window is open (whoever opened it): the event exists (Windows), or something answers on its
    socket or may be there (Linux: only "no socket" and "connection refused" mean it is not)."""
    if os.name == 'nt':
        k32 = _kernel32()
        handle = k32.OpenEventW(SYNCHRONIZE, False, name or event_name())
        if handle:
            k32.CloseHandle(handle)
            return True
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED # it is there, held by a process started as administrator
    if sys.platform == 'linux':
        verdict, sock = _knock(name or event_name(), 0.2)
        if sock is not None:
            sock.close()
        return verdict != 'gone'
    return False


# ── open, close, install (blocking: call them from a worker thread) ─────────────────────────────────────────────
def _lines(path, start) -> list:
    """The non-empty lines a log gained after byte `start`."""
    try:
        with open(path, 'rb') as handle:
            handle.seek(start)
            text = handle.read().decode('utf-8', 'replace')
    except OSError:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def _said(path, start, limit=400) -> str:
    """What her window printed, as one line for the page: the last line of a traceback, else all of it."""
    lines = _lines(path, start)
    if not lines:
        return ''
    if any(line.startswith('Traceback (most recent call last)') for line in lines):
        return lines[-1][:limit]
    return ' '.join(lines)[:limit]


def _kill_tree(pid, proc=None) -> None:
    """The process with its children (her window's WebView2 or Qt WebEngine processes)."""
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=20, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if proc is not None:
            proc.poll()
        try:
            os.killpg(pid, 0)
        except OSError:
            return
        time.sleep(0.05)
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if proc is not None:
        try:
            proc.wait(timeout=2.0)
        except subprocess.SubprocessError:
            pass


def _failed(reason, code='failed') -> dict:
    return {'ok': False, 'code': code, 'reason': reason}


def sandbox_retry_wanted(output, env) -> bool:
    """Linux: whether what her window printed at its start says that Chromium stopped it for want of a sandbox it
    could use (SANDBOX_FAILED), while that sandbox was on (no QTWEBENGINE_DISABLE_SANDBOX, no --no-sandbox in
    QTWEBENGINE_CHROMIUM_FLAGS). start() then starts it once more without that sandbox (where SANDBOX_RETRY_HERE)."""
    if env.get('QTWEBENGINE_DISABLE_SANDBOX') or \
            '--no-sandbox' in str(env.get('QTWEBENGINE_CHROMIUM_FLAGS') or '').split():
        return False
    return bool(SANDBOX_FAILED.search(str(output or '')))


def _unsupported_reason() -> str:
    if sys.platform == 'linux':
        return 'Her desktop window needs a graphical session (DISPLAY or WAYLAND_DISPLAY).'
    return 'Her desktop window is supported on Windows and Linux only.'


def start(base_url, *, power=False, mic=False, audio=None, voice_output=None, python=None, script=PET, name=None, wait=25.0, log=LOG) -> dict:
    """Open her window (pet.py --url base_url) and wait until her page is alive in it.

    power, mic: what the page that sends her there had on; her window's page takes both over once (pet.py
    PetApi.handover: no click is needed there, and nothing travels in the address). Optional audio labels travel
    in the child's environment; readiness then waits for the page to resolve and apply its own device IDs.
    voice_output preserves the page's spoken-reply setting before the pet connects.
    On Linux, when Chromium stopped her window at its start because it found no sandbox it could use (its line in
    pet.log), she is started once more with QTWEBENGINE_DISABLE_SANDBOX=1, and pet.log says so first (SANDBOX_RETRY).
    Returns {'ok': True} ('already': True when her window was open before), or {'ok': False, 'code', 'reason'} with
    code 'unsupported', 'no_python', 'not_installed' (pywebview / Qt6 WebEngine is missing: install() adds it),
    'closed' (it opened and went away) or 'failed'."""
    global _child
    if not supported():
        return _failed(_unsupported_reason(), 'unsupported')
    if installing():                             # Linux: pip is still changing the Python her window runs in
        return _failed('Her desktop window is still being installed. One moment.', 'installing')
    name = name or event_name()
    if running(name):
        return {'ok': True, 'already': True}
    python = Path(python or pet_python())
    if not python.is_file():
        return _failed(f'The Python for her desktop window was not found: {python}', 'no_python')
    if not has_pywebview(python):
        if sys.platform == 'linux':
            return _failed('Her desktop window needs Qt6 WebEngine first (pywebview and PyQt6-WebEngine): a one-time '
                           f'download of about {LINUX_DOWNLOAD_MB} MB.', 'not_installed')
        return _failed('Her desktop window needs one small install first (pywebview).', 'not_installed')
    command = [str(python), '-X', 'utf8', str(script), '--url', str(base_url), '--close-with', str(os.getpid())]
    command += ['--power'] if power else []
    command += ['--mic'] if mic else []
    if voice_output is not None:
        command += ['--voice-output' if voice_output else '--no-voice-output']
    env = os.environ.copy()
    env.pop('AMIKA_PET_AUDIO', None)
    if audio is not None:
        # Device labels cross browser profiles; their private device IDs do not. Keep labels out of URLs/commands.
        env['AMIKA_PET_AUDIO'] = json.dumps(audio)
    log = Path(log)
    # Linux: a first start that Chromium stopped for want of a sandbox it can use (sandbox_retry_wanted) is followed by
    # one more without that sandbox, which pet.log names (SANDBOX_RETRY)
    for again in (False, True):
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, 'ab') as handle:
                if again:
                    handle.write(f'{SANDBOX_RETRY}\n'.encode('utf-8'))
                how = "the Use page's Desktop pet button" + (", again without Chromium's sandbox" if again else '')
                handle.write(f"\n--- {datetime.now():%Y-%m-%d %H:%M:%S} {how}: {' '.join(command)}\n".encode('utf-8'))
                handle.flush()
                offset = handle.tell()
                popen_kwargs = dict(cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=handle,
                                    stderr=subprocess.STDOUT)
                if os.name == 'nt':
                    popen_kwargs['creationflags'] = NO_WINDOW
                else:
                    popen_kwargs['start_new_session'] = True
                proc = subprocess.Popen(command, **popen_kwargs)
        except OSError as error:
            return _failed(f'Her desktop window could not start: {error}')
        may_retry = not again and SANDBOX_RETRY_HERE
        answer = _until_ready(proc, name, python, log, offset, wait, audio, may_retry=may_retry)
        if answer is None:
            break
        if may_retry and answer.get('code') == 'failed' and sandbox_retry_wanted('\n'.join(_lines(log, offset)), env):
            env['QTWEBENGINE_DISABLE_SANDBOX'] = '1'
            continue
        return answer
    with _lock:
        _child = proc
    return {'ok': True}


def _until_ready(proc, name, python, log, offset, wait, audio, may_retry=False):
    """start()'s wait for one start of her window: None once her page is alive in it (or, without an audio transfer,
    once a window that is slow to show her page at least exists), else start()'s answer. A window that exists but has
    printed Chromium's sandbox failure by the deadline is stopped instead when start() may try once more."""
    deadline = time.monotonic() + wait
    while True:
        if running(name + READY):
            return None
        code = proc.poll()
        if code is not None:
            if running(name):                    # another start won the race: that window is hers too
                return {'ok': True, 'already': True}
            if code == 2:
                forget_pywebview(python)         # pet.py: no pywebview, WebView2, or Qt6 WebEngine
            said = _said(log, offset)
            if code == 0:
                return _failed(said or 'Her desktop window opened and closed again.', 'closed')
            return _failed(said or f'Her desktop window stopped with code {code}. See logs/{log.name}.')
        if time.monotonic() >= deadline:
            stopped = may_retry and SANDBOX_FAILED.search('\n'.join(_lines(log, offset)))
            if audio is None and running(name) and not stopped:   # the slow page is hers to finish
                return None
            _kill_tree(proc.pid, proc)
            return _failed(f'Her desktop window did not open in time. See logs/{log.name}.')
        time.sleep(0.1)


def close(name=None, wait=6.0) -> dict:
    """Ask her window to close (whoever opened it) and wait until it has gone.
    {'ok': True, 'was_running': bool}, or {'ok': False, 'reason': ...} when it stays."""
    global _child
    name = name or event_name()
    if os.name == 'nt':
        k32 = _kernel32()
        handle = k32.OpenEventW(EVENT_MODIFY_STATE | SYNCHRONIZE, False, name)
        if not handle:
            if ctypes.get_last_error() == ERROR_FILE_NOT_FOUND:
                with _lock:
                    _child = None
                return {'ok': True, 'was_running': False}
            return {'ok': False, 'reason': 'Her window was started as administrator, so this page may not close it. '
                                           'Close it with its own ✕ button (hover her).'}
        try:
            k32.SetEvent(handle)
        finally:
            k32.CloseHandle(handle)              # an open handle would keep the event (and "running") alive
    elif sys.platform == 'linux':
        verdict, sock = _knock(name, 1.0)
        if verdict == 'gone':
            with _lock:
                _child = None
            return {'ok': True, 'was_running': False}
        if sock is not None:                     # 'unknown': not asked; ours is stopped below if it stays
            try:
                sock.sendall(b'close')
            except OSError:
                pass
            finally:
                sock.close()
    else:
        return {'ok': True, 'was_running': False}
    with _lock:
        proc = _child
    deadline = time.monotonic() + wait
    while running(name) and time.monotonic() < deadline:
        time.sleep(0.1)
    if running(name) and proc is not None and proc.poll() is None:
        _kill_tree(proc.pid, proc)               # ours, and it did not listen
        deadline = time.monotonic() + 3.0
        while running(name) and time.monotonic() < deadline:
            time.sleep(0.1)
    if running(name):
        return {'ok': False, 'reason': 'Her window did not close. Close it with its own ✕ button (hover her).'}
    with _lock:
        _child = None
    return {'ok': True, 'was_running': True}


def download_mb():
    """What the page's install prompt names: on Linux the size of the one-time Qt6 WebEngine download in MB (GET
    /api/pet "download_mb"); None on Windows, where the page's own words (one small install, pywebview) are right."""
    return LINUX_DOWNLOAD_MB if sys.platform == 'linux' else None


def glibc_version():
    """Linux: (major, minor) of the GNU C library this system runs, or None (another C library, or none to ask)."""
    try:
        name = os.confstr('CS_GNU_LIBC_VERSION') or ''
    except (AttributeError, ValueError, OSError):
        return None
    match = re.fullmatch(r'glibc (\d+)\.(\d+)\D*.*', name)
    return (int(match.group(1)), int(match.group(2))) if match else None


def wheels_reason(machine=None, glibc=None) -> str:
    """Linux: why Qt6 WebEngine's wheels from PyPI cannot install on this system, in words for the page, or '' when
    they can (LINUX_GLIBC). Without this check pip would try to build PyQt6 from its source and fail after a while."""
    machine = (machine or platform.machine() or '').lower()
    needed = LINUX_GLIBC.get(machine)
    if needed is None:
        return (f'Her desktop window on Linux needs Qt6 WebEngine, which PyPI has for x86_64 and aarch64 only (this '
                f'system: {machine or "unknown"}). The page in your browser works as before.')
    glibc = glibc_version() if glibc is None else glibc
    wanted = f'{needed[0]}.{needed[1]}'
    if not glibc:
        return (f'Her desktop window on Linux needs the GNU C library (glibc) {wanted} or newer, which Qt6 '
                "WebEngine's packages are built for; this system has another one. The page in your browser works as "
                'before.')
    if tuple(glibc) < needed:
        return (f'Her desktop window on Linux needs glibc {wanted} or newer (Ubuntu 22.04, Debian 12 or later), which '
                f"Qt6 WebEngine's packages are built for; this system has {glibc[0]}.{glibc[1]}. The page in your "
                'browser works as before.')
    return ''


def _before_pip(python):
    """What install() and install_start() ask before pip: (her window's Python, None), or (…, the answer) when there
    is nothing for pip to do (not here, no such Python, installed already, wheels that cannot install)."""
    if not supported():
        return None, _failed(_unsupported_reason(), 'unsupported')
    python = Path(python or pet_python())
    if not python.is_file():
        return python, _failed(f'The Python for her desktop window was not found: {python}', 'no_python')
    if has_pywebview(python, fresh=True):
        return python, {'ok': True, 'already': True}
    if sys.platform == 'linux':
        reason = wheels_reason()
        if reason:
            return python, _failed(reason, 'unsupported')
    return python, None


def install(python=None, requirements=REQUIREMENTS, log=INSTALL_LOG, timeout=None) -> dict:
    """pip-install her window's dependencies into the Python her window runs in: the page's "Install and open".
    The same as `python -m pip install -r brain/requirements-pet.txt` (on Linux with the Qt packages as wheels only,
    QT_WHEELS_ONLY). pip may take INSTALL_TIMEOUT_S (Windows: pywebview) or INSTALL_TIMEOUT_LINUX_S (Linux: Qt6
    WebEngine, LINUX_DOWNLOAD_MB) unless timeout says otherwise. Linux's page runs it through install_start()."""
    python, answer = _before_pip(python)
    if answer is not None:
        return answer
    return _pip(python, requirements, log, timeout)


def _pip(python, requirements, log, timeout) -> dict:
    if timeout is None:
        timeout = INSTALL_TIMEOUT_LINUX_S if sys.platform == 'linux' else INSTALL_TIMEOUT_S
    command = [str(python), '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input',
               '-r', str(requirements)]
    if sys.platform == 'linux':
        command += ['--only-binary', QT_WHEELS_ONLY]
    log = Path(log)
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, 'wb') as handle:
            handle.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} {' '.join(command)}\n".encode('utf-8'))
            handle.flush()
            offset = handle.tell()
            code = subprocess.run(command, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=handle,
                                  stderr=subprocess.STDOUT, timeout=timeout, creationflags=NO_WINDOW).returncode
    except subprocess.TimeoutExpired:
        return _failed(f'The install took too long and was stopped. See logs/{log.name}.', 'install_failed')
    except OSError as error:
        return _failed(f'The install could not start: {error}', 'install_failed')
    if code == 0:
        if has_pywebview(python, fresh=True):
            return {'ok': True}
        return _failed(f'pip finished, but that Python still cannot load pywebview. See logs/{log.name}.',
                       'install_failed')
    lines = _lines(log, offset)
    errors = [line for line in lines if line.startswith('ERROR:')]
    said = (errors[-1] if errors else lines[-1] if lines else f'pip stopped with code {code}.')[:300]
    return _failed(f'{said} The full output is in logs/{log.name}.', 'install_failed')


# ── Linux: the install runs on after the page's request has answered ────────────────────────────────────────────
# About 220 MB can take longer than a browser waits for one answer (Firefox gives up on a request after some minutes),
# and pip would go on while the page said it failed. So on Linux POST /api/pet/install starts it here and answers at
# once, and the page asks GET /api/pet how far it is (install_state) until it has ended.
def installs_in_background() -> bool:
    """Whether the page's install runs through install_start() (Linux: Qt6 WebEngine) or install() (Windows)."""
    return sys.platform == 'linux'


def installing() -> bool:
    """True while install_start()'s pip runs (never on Windows, which installs within the request)."""
    with _lock:
        thread = _job['thread']
    return thread is not None and thread.is_alive()


def install_start(python=None, requirements=REQUIREMENTS, log=INSTALL_LOG, timeout=None) -> dict:
    """Linux's "Install and open": what install() does, with pip in a thread of its own. Answers at once:
    {'ok': True, 'installing': True} once pip runs (a second call meanwhile joins it), or what install() answers
    when there is nothing for pip to do. install_state() then says how far it is and how it ended."""
    with _job_lock:
        if installing():
            return {'ok': True, 'installing': True}
        python, answer = _before_pip(python)
        if answer is not None:
            return answer

        def run():
            try:
                result = _pip(python, requirements, log, timeout)
            except Exception as error:               # never a thread that dies without an answer
                result = _failed(f'The install stopped: {type(error).__name__}: {error}', 'install_failed')
            with _lock:
                _job['result'] = result

        thread = threading.Thread(target=run, name='pet-install', daemon=True)
        with _lock:
            _job.update(thread=thread, result=None, log=Path(log))
        thread.start()
    return {'ok': True, 'installing': True}


def install_progress(log) -> float:
    """The megabytes pip has fetched (or taken from its cache) so far, read from its log. pip draws no progress bar
    into a file: a file counts once a line follows its "Downloading" line."""
    try:
        text = Path(log).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return 0.0
    found = list(FETCHED.finditer(text))
    if found and not text[found[-1].end():].strip():
        found.pop()                                  # the last file is still on its way
    units = {'kB': 0.001, 'MB': 1.0, 'GB': 1000.0}
    return round(sum(float(match.group(1)) * units[match.group(2)] for match in found), 1)


def install_state():
    """What GET /api/pet adds about install_start()'s install: {'installing': True, 'install_mb': megabytes so far}
    while pip runs, {'install_error': reason} after one that failed (until the next one starts), else None (also
    always on Windows)."""
    with _lock:
        thread, result, log = _job['thread'], _job['result'], _job['log']
    if thread is None:
        return None
    if thread.is_alive():
        return {'installing': True, 'install_mb': install_progress(log)}
    if result is not None and not result.get('ok'):
        return {'install_error': result.get('reason') or 'The install did not work.'}
    return None
