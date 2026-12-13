#!/usr/bin/env python3
"""linux-check's desktop pet job (.github/workflows/linux-check.yml, job "pet"; pet.sh starts this): her desktop pet
window on real Linux, as the Use page's Desktop pet button installs and opens it, under the virtual X server, window
manager and compositor that pet.sh starts. Standard library only; it drives speech/pet_window.py, the gateway's own
side of that button, and a stub of her page (her real page needs her whole stack).

    python3 pet_check.py <checkout> <out folder>

Checks, each a row of <out>/summary.md (its screenshots and logs are in <out> too):
- the install: pet_window.install_start(), as POST /api/pet/install calls it on Linux, into envs/brain: it answers at
  once, install_state() (what GET /api/pet says) follows pip, the download's size and time, the wheels fit
- the window: pet_window.start() opens pet.py, her page in it is alive (its hand-over) and the window's sockets say so;
  her renderer in Chromium's sandbox (found among pet.py's descendants in /proc: Chromium forks it from its zygote,
  so its command line may be the zygote's; each window's processes are kept in processes-<window>.json); the
  switches Qt started Chromium with (its qt.webenginecontext lines in pet.log); her HTTP cache and her 0700 state
  folder in logs/pet-window
- the sockets: a 0700 folder of her user, no abstract name; another user cannot reach them, root's "close" is not
  heard (SO_PEERCRED); only "no socket" or "refused" means "not open" (a crashed window's file)
- the window on X11: always on top (_NET_WM_STATE_ABOVE and the stacking order after another window is raised), no
  decorations (_MOTIF_WM_HINTS), a 32-bit visual, see-through with a compositor and not without one (screenshots; and
  pet.log names the missing compositor), her wheel zoom around her feet, dragging her (start_move: the window manager
  moves the window) and her position kept where the drag left her
- her microphone: granted to her own page, refused to another origin, and the camera refused to both
  (Chromium's fake capture devices; the switch that makes Chromium grant every request by itself is kept out,
  pet.keep_media_requests_asked): what the page got (a stream, or the DOMException's name and message) and what her
  window's rule answered (pet.permission_line's line in pet.log), and navigator.permissions afterwards
- the gateway's guard (speech/local_guard.py): the stub answers her page with the headers the gateway adds to every
  page, and every request her window sent it (her page, its POSTs, a read under /api/, her dialog socket) is
  replayed through the gateway's own LocalGuard in her brain Python and passes; the same requests with another site's
  Origin, Sec-Fetch-Site or Host are refused there
- closing through the socket, --close-with, a second start, the folder without XDG_RUNTIME_DIR, launch.py --pet's
  PetWindow row and its stop, nothing left running
- Chromium's sandbox has two layers: a seccomp filter on her renderer, and namespaces of its own around it (a pid
  namespace of its own in /proc). pet.py never switches it off, and once her page is alive pet.log says what it
  holds her page with (pet.sandbox_line); each row below compares that line with /proc. The earlier checks run with
  Ubuntu's kernel.apparmor_restrict_unprivileged_userns at 0, where both layers are there.
- Ubuntu's own setting at 1 (a stock 23.10+ desktop): whether the restriction is in force on this kernel at all (a
  user namespace of an unconfined program, at 0 and at 1); without her profile her window opens at its first start
  with the seccomp filter, and the row says whether the namespace layer is there; with the AppArmor profiles from
  `pet.py --apparmor-profile` installed as README "On Linux" says, at the runner's own
  kernel.apparmor_restrict_unprivileged_unconfined and with it at 1: pet.py executes scripts/pet_apparmor.sh with its
  own command line and its own process carries the plain label of its profile (not a stack), its QtWebEngineProcess
  runs under its own, AppArmor refuses nothing (the kernel's audit lines of that window, by their numbers), the
  renderer has both layers again, and pet.py's process is still the one that was started, with its command line and
  environment, which launch.py's process discovery still knows, while her Qt programs get that environment; the same
  for her window started by hand from her folder and from the folder above it, and from launch.py --pet's row; and
  scripts/pet_apparmor.sh without its executable bit, where pet.py asks AppArmor for the profile instead: what that
  comes to at 0 and at 1, as pet.log tells it. Before those windows, a probe without Qt: a shell script in a folder
  named "Open [Amika] {2} (copy)" under a profile of its own, at both values, whether AppArmor reads that path, the
  kernel puts the script under its profile by its path, and the Python it executes keeps the profile and makes a user
  namespace with a capability in it; what AppArmor logged meanwhile (apparmor-audit.txt)
- a kernel that allows no unprivileged user namespaces at all (user.max_user_namespaces = 0, restored afterwards): her
  window opens with the seccomp filter
- Chromium stopping her window at its start for want of a sandbox: a stand-in for her Python prints Chromium's line
  and ends, and pet_window.start() and launch.py --pet's row start her once more without the sandbox, as pet.log says
- her rule asked every time: a second window on the same profile folder asks it again, and Qt keeps no answer there
"""
from __future__ import annotations

import ast
import contextlib
import errno
import http.server
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT, OUT = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
OUT.mkdir(parents=True, exist_ok=True)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pw = load('pet_window', ROOT / 'speech' / 'pet_window.py')
petpy = load('openamika_pet', ROOT / 'pet.py')    # pet.py's names (standard library only): nothing of it runs here
PY = pw.pet_python()                    # envs/brain/bin/python: what the button installs into and opens her with
NAME = pw.event_name()
QT_NAME = NAME + petpy.QT_PROFILE       # pet.py --apparmor-profile's profile for her QtWebEngineProcess
SCRIPT = ROOT / petpy.APPARMOR_SCRIPT   # her window's way under her profile (pet.py through_script)
# pet.log's words for the ways to her profile: the kernel put her window under it by the script's path, or pet.py
# could not execute the script and asked AppArmor instead
PATH_SAID = f'the kernel put it under it by the path of {petpy.APPARMOR_SCRIPT}, which pet.py executed'
CLOSED_SAID = f'pet.py cannot execute {petpy.APPARMOR_SCRIPT} here'
OTHER_USER = 'petother'                 # pet.sh makes this account
GREEN, MAGENTA = (0, 255, 0), (255, 0, 255)
KNOB = Path('/proc/sys/kernel/apparmor_restrict_unprivileged_userns')
UNCONFINED_KNOB = Path('/proc/sys/kernel/apparmor_restrict_unprivileged_unconfined')
MAX_USERNS = Path('/proc/sys/user/max_user_namespaces')


def system_name() -> str:
    """The system this runs on, as /etc/os-release names it ("Ubuntu 24.04.3 LTS")."""
    try:
        text = Path('/etc/os-release').read_text('utf-8', errors='replace')
    except OSError:
        return 'Linux'
    found = re.search(r'^PRETTY_NAME="?([^"\n]+)"?$', text, re.M)
    return found.group(1).strip() if found else 'Linux'


SYSTEM = system_name()
ROWS, FACTS = [], []


class Stop(Exception):
    """A check that the rest of its part depends on failed."""


def check(name, ok, detail='') -> bool:
    ROWS.append((name, bool(ok), str(detail)))
    print(('PASS  ' if ok else 'FAIL  ') + name + (f'  [{detail}]' if detail else ''), flush=True)
    return bool(ok)


def must(name, ok, detail=''):
    if not check(name, ok, detail):
        raise Stop(name)


def fact(name, value):
    FACTS.append((name, str(value)))
    print(f'FACT  {name}: {value}', flush=True)


def run(*command, timeout=60, **options):
    return subprocess.run([str(part) for part in command], capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, **options)


def wait_for(probe, timeout, step=0.2):
    deadline = time.monotonic() + timeout
    while True:
        value = probe()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(step)


# ── a stub of her page: /health, /use?pet=1 (transparent, a magenta square in the middle), /cross ──────────────────
# What a page reports of one getUserMedia: {got: true} with a stream, else the DOMException's name and message (a
# refusal and a device that did not start differ there), and how long it took; the stub's own 20 s limit is name
# 'Error'. And what navigator.permissions says afterwards.
MEDIA = """
const report = (what, value) => fetch('/report', {method: 'POST', headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({what, value, origin: location.origin})});
async function media(constraints) {
  const started = performance.now();
  const took = () => Math.round(performance.now() - started);
  try {
    const stream = await Promise.race([navigator.mediaDevices.getUserMedia(constraints),
      new Promise((_, no) => setTimeout(() => no(new Error('no answer in 20 s')), 20000))]);
    stream.getTracks().forEach(track => track.stop());
    return {got: true, name: 'granted', message: '', ms: took()};
  } catch (error) {
    return {got: false, name: String(error.name), message: String(error.message || ''), ms: took()};
  }
}
async function permissionState(name) {
  try { return (await navigator.permissions.query({name})).state; } catch (error) { return String(error.name); }
}
async function permissions() {
  return {microphone: await permissionState('microphone'), camera: await permissionState('camera')};
}
"""
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>OpenAmika</title>
<style>html,body{margin:0;width:100%;height:100%;background:transparent;overflow:hidden}
#her{position:fixed;left:50%;top:50%;width:160px;height:160px;margin:-80px 0 0 -80px;background:#ff00ff}</style>
<script src="/cached.js"></script>
</head><body><div id="her"></div><script>""" + MEDIA + """
// as ui/use.js does on Linux: a press on her asks the desktop to move her window (pet.py start_move)
document.addEventListener('mousedown', async event => {
  if (event.button === 0) report('move', await window.pywebview.api.start_move());
});
async function her() {
  report('handover', await window.pywebview.api.handover());
  report('mic', await media({audio: true}));
  report('camera', await media({video: true}));
  report('permissions', await permissions());
  for (;;) {
    let cmd = null;
    try { cmd = (await (await fetch('/cmd', {cache: 'no-store'})).json()).cmd; } catch (_) {}
    if (cmd === 'zoom') { await window.pywebview.api.zoom(1.25); report('zoomed', true); }
    else if (cmd) { location.href = cmd; return; }
    await new Promise(resolve => setTimeout(resolve, 300));
  }
}
report('loaded', navigator.userAgent);
// what the gateway's guard reads (speech/local_guard.py), as her real page asks it: a read under /api/ and her dialog
// socket (the stub has no socket: its handshake is answered 404)
fetch('/api/pet', {cache: 'no-store'})
  .then(response => report('api', response.status), error => report('api', error.name));
let socketTold = false;
const dialog = new WebSocket(location.origin.replace(/^http/, 'ws') + '/ws/dialog?pet=1');
dialog.onclose = () => { if (!socketTold) { socketTold = true; report('socket', 'tried'); } };
if (window.pywebview && window.pywebview.api && window.pywebview.api.handover) her();
else window.addEventListener('pywebviewready', her, {once: true});
</script></body></html>"""
CROSS = """<!doctype html><html><head><meta charset="utf-8"><title>OpenAmika</title></head><body>
<script>""" + MEDIA + """
report('loaded', navigator.userAgent);
(async () => {
  report('mic', await media({audio: true}));
  report('camera', await media({video: true}));
  report('permissions', await permissions());
})();
</script></body></html>"""
STATE = {'reports': [], 'cmd': None, 'requests': []}
LOCK = threading.Lock()


def gateway_page_headers():
    """The headers the gateway adds to every page it answers (speech/local_guard.py FRAME_HEADERS), read from its
    source: this Python has none of the gateway's packages."""
    tree = ast.parse((ROOT / 'speech' / 'local_guard.py').read_text('utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(target, 'id', None) == 'FRAME_HEADERS'
                                                for target in node.targets):
            return [(name.decode('latin-1'), value.decode('latin-1')) for name, value in ast.literal_eval(node.value)]
    raise RuntimeError('speech/local_guard.py has no FRAME_HEADERS')


PAGE_HEADERS = gateway_page_headers()


class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def note(self):
        """Keep the request as the window sent it, for the replay through the gateway's guard (guard_replay)."""
        with LOCK:
            STATE['requests'].append({'method': self.command, 'path': self.path, 'port': self.server.server_address[1],
                                      'headers': list(self.headers.items()), 'at': time.monotonic()})

    def answer(self, code, body=b'', kind='text/plain', cache='no-store'):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        if kind.startswith('text/html'):
            for name, value in PAGE_HEADERS:         # as the gateway answers her page (local_guard._pages_unframed)
                self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.note()
        path = self.path.split('?', 1)[0]
        if path == '/health':
            self.answer(200, b'ok')
        elif path == '/cached.js':                   # something for her page's HTTP cache to keep
            self.answer(200, b'window.cached = true;', 'text/javascript', 'public, max-age=86400')
        elif path == '/api/pet':                     # a read under /api/, as her real page makes many
            self.answer(200, b'{"supported": true}', 'application/json')
        elif path == '/use':
            self.answer(200, PAGE.encode(), 'text/html; charset=utf-8')
        elif path == '/cross':
            self.answer(200, CROSS.encode(), 'text/html; charset=utf-8')
        elif path == '/cmd':
            with LOCK:
                cmd, STATE['cmd'] = STATE['cmd'], None          # each command once
            self.answer(200, json.dumps({'cmd': cmd}).encode(), 'application/json')
        else:
            self.answer(404)

    def do_POST(self):
        self.note()
        length = int(self.headers.get('Content-Length') or 0)
        try:
            data = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            data = {}
        with LOCK:
            STATE['reports'].append({**data, 'at': time.monotonic()})
        self.answer(204)


def reports(what, origin=None, since=0.0):
    with LOCK:
        return [r for r in STATE['reports'] if r.get('what') == what and r['at'] >= since
                and (origin is None or r.get('origin') == origin)]


def command(cmd):
    with LOCK:
        STATE['cmd'] = cmd


# ── the gateway's guard (speech/local_guard.py), asked about the requests her window sent the stub ─────────────────
# Run in her brain Python, which has starlette (requirements-dev.txt): the guard's own code decides, with the Host,
# Origin and Sec-Fetch headers as Qt WebEngine sent them. Prints one verdict per request: true when it let it through.
GUARD = r'''
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from local_guard import LocalGuard


async def passes(request):
    reached = []

    async def app(scope, receive, send):
        reached.append(True)

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        pass

    headers = [(name.lower().encode('latin-1'), value.encode('latin-1')) for name, value in request['headers']]
    socket = (b'upgrade', b'websocket') in [(name, value.strip().lower()) for name, value in headers]
    scope = {'type': 'websocket' if socket else 'http', 'scheme': 'ws' if socket else 'http',
             'method': request['method'], 'path': request['path'].split('?', 1)[0],
             'server': ('127.0.0.1', request['port']), 'client': ('127.0.0.1', 40000), 'headers': headers}
    await LocalGuard(app, extra_hosts='')(scope, receive, send)
    return bool(reached)


async def main(requests):
    return [await passes(request) for request in requests]


print(json.dumps(asyncio.run(main(json.load(open(sys.argv[2], encoding='utf-8'))))))
'''
# what differs between two requests that are otherwise the same (each poll of /cmd, each socket's key)
VOLATILE = ('content-length', 'sec-websocket-key', 'cookie', 'if-none-match', 'if-modified-since')
KINDS = {'page': 'her page', 'post': 'a POST', 'api': 'a read under /api/', 'socket': 'her dialog socket'}
SHOWN = ('host', 'origin', 'sec-fetch-site', 'sec-fetch-mode', 'sec-fetch-dest', 'sec-purpose', 'purpose')


def kind_of(request):
    headers = {name.lower(): value for name, value in request['headers']}
    path = request['path'].split('?', 1)[0]
    if headers.get('upgrade', '').strip().lower() == 'websocket':
        return 'socket'
    if request['method'] not in ('GET', 'HEAD'):
        return 'post'
    if path.startswith('/api/'):
        return 'api'
    return 'page' if path in ('/use', '/cross') else 'other'


def as_another_site(request):
    """The same request as a page of another site sends it (its Origin, or Sec-Fetch-Site: cross-site for a read
    under /api/), or for anything else under a name of another site that points at this PC: refused by the guard."""
    kind = kind_of(request)
    drop = {'post': 'origin', 'socket': 'origin', 'api': 'sec-fetch-site'}.get(kind, 'host')
    headers = [(name, value) for name, value in request['headers'] if name.lower() != drop]
    if kind in ('post', 'socket'):
        headers.append(('Origin', 'http://pages.example'))
    elif kind == 'api':
        headers.append(('Sec-Fetch-Site', 'cross-site'))
    else:
        headers.append(('Host', f'pages.example:{request["port"]}'))
    return {**request, 'headers': headers}


def guard_replay(base, since):
    """Every request her window sent the stub since `since` (each distinct one once) through the gateway's own guard:
    each passes; and the same requests from another site's page, or under another site's name, are refused, so the
    replay decides. The facts say what Qt WebEngine sent."""
    api = wait_for(lambda: reports('api', origin=base, since=since), 15)
    sock = wait_for(lambda: reports('socket', origin=base, since=since), 15)
    check('her page in the window reads under /api/ and opens her dialog socket, as her real page does (GET /api/pet; '
          '/ws/dialog?pet=1, whose handshake the stub answers 404)', api and api[-1]['value'] == 200 and sock,
          f'GET /api/pet: {api[-1]["value"] if api else "no answer"}, socket: {"tried" if sock else "no answer"}')
    with LOCK:
        sent = [request for request in STATE['requests'] if request['at'] >= since]
    distinct = {}
    for request in sent:
        key = json.dumps([request['method'], request['path'].split('?', 1)[0], request['port'],
                          sorted((name.lower(), value) for name, value in request['headers']
                                 if name.lower() not in VOLATILE)])
        distinct.setdefault(key, {name: request[name] for name in ('method', 'path', 'port', 'headers')})
    mine = list(distinct.values())
    for kind, label in KINDS.items():
        first = next((request for request in mine if kind_of(request) == kind), None)
        if first is not None:
            headers = {name.lower(): value for name, value in first['headers']}
            fact(f'what her window sent with {label} ({first["method"]} {first["path"]})',
                 ', '.join(f'{name}: {headers[name]}' for name in SHOWN if name in headers))
    others = [as_another_site(request) for request in mine]
    path = OUT / 'guard-requests.json'
    path.write_text(json.dumps(mine + others, indent=1), 'utf-8')
    done = run(PY, '-I', '-c', GUARD, ROOT / 'speech', path, timeout=120)
    try:
        verdicts = json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        verdicts = None
    if not isinstance(verdicts, list) or len(verdicts) != len(mine) + len(others):
        check("the gateway's guard answers the replay (LocalGuard in her brain Python)", False,
              (done.stdout + done.stderr).strip()[-300:])
        return
    kinds = {kind_of(request) for request in mine}
    refused = [request for request, ok in zip(mine, verdicts) if not ok]
    check("every request her window sent passes the gateway's guard (speech/local_guard.py LocalGuard, replayed): her "
          "page, answered with the headers the gateway adds to it, its POSTs, a read under /api/ and her dialog socket",
          not refused and set(KINDS) <= kinds,
          f'{len(mine)} distinct requests ({", ".join(sorted(kinds))}); refused: '
          + ('; '.join(f'{r["method"]} {r["path"]}' for r in refused)[:200] or 'none'))
    let_through = [request for request, ok in zip(others, verdicts[len(mine):]) if ok]
    check("the same requests from another site's page, or under another site's name, are refused there",
          not let_through,
          '; '.join(f'{r["method"]} {r["path"]}' for r in let_through)[:200] or f'{len(others)} refused')


# ── processes, X11 and pixels ────────────────────────────────────────────────────────────────────────────────────
COMM = 'QtWebEngineProc'        # the kernel's name for QtWebEngineProcess (15 characters), in /proc/<pid>/comm


def command_line(raw: bytes):
    """A /proc/<pid>/cmdline as its process shows it: (its words, 'nul' or 'spaces'). The kernel keeps the arguments
    separated by NULs; Chromium may write its process title over them, all of them in one string separated by spaces
    (as psutil reads it too). A word of a path with a space in it is split there: only the switches matter here."""
    parts = [part.decode('utf-8', 'replace') for part in raw.split(b'\0') if part]
    if len(parts) == 1 and ' ' in parts[0]:
        return parts[0].split(' '), 'spaces'
    return parts, 'nul'


def _proc(pid, name, binary=False):
    try:
        path = Path(f'/proc/{pid}/{name}')
        return path.read_bytes() if binary else path.read_text('utf-8', 'replace')
    except OSError:
        return b'' if binary else ''


def process_info(pid):
    """What /proc says of process `pid`, or None when it is gone: status, cmdline and comm are readable even when
    Chromium made the process non-dumpable (its sandboxed ones); its AppArmor label from attr/ when that can be read."""
    status = _proc(pid, 'status')
    if not status:
        return None

    def field(name):
        match = re.search(rf'^{name}:\s*(.*)$', status, re.M)
        return match.group(1).strip() if match else '?'
    args, separated = command_line(_proc(pid, 'cmdline', binary=True))
    label = (_proc(pid, 'attr/apparmor/current') or _proc(pid, 'attr/current')).strip('\0\n ')
    return {'pid': pid, 'ppid': int(field('PPid')) if field('PPid').isdigit() else None,
            'state': field('State')[:1], 'uid': field('Uid').split()[:1], 'comm': _proc(pid, 'comm').strip(),
            'type': next((arg.split('=', 1)[1] for arg in args if arg.startswith('--type=')), None),
            'separated_by': separated, 'seccomp': field('Seccomp'), 'nspid': field('NSpid'),
            'no_new_privs': field('NoNewPrivs'), 'threads': int(field('Threads')) if field('Threads').isdigit() else 0,
            'no_sandbox_switch': '--no-sandbox' in args, 'no_zygote_sandbox': '--no-zygote-sandbox' in args,
            'apparmor': label or None, 'cmdline': ' '.join(args)[:800]}


def all_processes():
    found = {}
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            info = process_info(int(entry.name))
            if info and info['state'] not in ('Z', 'X'):          # an exited one that is not reaped yet runs nothing
                found[info['pid']] = info
    return found


def is_qt_webengine(info) -> bool:
    """A QtWebEngineProcess: by its kernel name, which Chromium keeps in every process it starts or forks (it does not
    rename a main thread), or by the first word of its command line."""
    first = info['cmdline'].split(' ', 1)[0]
    return info['comm'] == COMM or first.endswith('QtWebEngineProcess')


def pet_processes():
    """(pid, words of its command line) of this user's QtWebEngineProcess processes, wherever they hang now."""
    me = str(os.getuid())
    return [(info['pid'], info['cmdline'].split(' ')) for info in all_processes().values()
            if info['uid'] == [me] and is_qt_webengine(info)]


def descendants(infos, root_pid):
    below, frontier = [], [root_pid]
    while frontier:
        pid = frontier.pop()
        children = [info for info in infos if info['ppid'] == pid]
        below += children
        frontier += [info['pid'] for info in children]
    return sorted(below, key=lambda info: info['pid'])


def window_processes(root_pid):
    """Her window's processes: what pet.py (process `root_pid`, Chromium's browser process) started, and what those
    started in turn, each as process_info() reads it."""
    return descendants(list(all_processes().values()), root_pid)


def renderers(procs):
    """Her page's renderer(s) among her window's processes, and how they were told apart. Chromium forks a renderer
    from its zygote: a renderer that writes its title over its command line names --type=renderer there; one that does
    not keeps the zygote's command line. Then her renderers are among what her window's sandboxed zygote (--type=zygote
    without --no-zygote-sandbox, started by pet.py itself) forked to run: the processes with threads below it, since a
    zygote, and the init process of its pid namespace, stay single-threaded so that they can fork."""
    named = [info for info in procs if info['type'] == 'renderer']
    if named:
        return named, 'they name --type=renderer'
    by_pid = {info['pid']: info for info in procs}
    zygotes = [info for info in procs if info['type'] == 'zygote' and not info['no_zygote_sandbox']
               and (by_pid.get(info['ppid']) or {}).get('type') != 'zygote']
    forked = [info for zygote in zygotes for info in descendants(procs, zygote['pid']) if info['threads'] > 1]
    return forked, "no process names --type=renderer: what her window's sandboxed zygote forked (its command line)"


def own_pid_namespace(info) -> bool:
    return len(info['nspid'].split()) > 1


def in_sandbox(info) -> bool:
    """Chromium's sandbox as /proc shows it: a seccomp filter (mode 2) and a pid namespace of its own (the namespace
    sandbox), and no --no-sandbox."""
    return info['seccomp'] == '2' and own_pid_namespace(info) and not info['no_sandbox_switch']


def brief(info) -> str:
    kind = info['type'] or 'no --type'
    return (f"{info['pid']}<{info['ppid']} {kind}{' (title)' if info['separated_by'] == 'spaces' else ''} "
            f"seccomp {info['seccomp']} nspid {info['nspid']} threads {info['threads']}"
            + (' --no-sandbox' if info['no_sandbox_switch'] else '')
            + (f" apparmor {info['apparmor']}" if info['apparmor'] else ''))


def record_processes(label, root_pid):
    """Her window's processes now, kept in processes-<label>.json (each one's /proc status fields, command line and
    AppArmor label) and as a fact."""
    procs = window_processes(root_pid)
    slug = re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')
    (OUT / f'processes-{slug}.json').write_text(json.dumps(procs, indent=1), 'utf-8')
    fact(f"her window's processes ({label}; processes-{slug}.json)", '; '.join(brief(info) for info in procs) or 'none')
    return procs


def renderer_row(name, label, root_pid):
    """Wait up to 15 s for her renderers to run sandboxed (Chromium engages seccomp once a renderer starts), then
    check it on what /proc says, and keep her window's processes (record_processes)."""
    wait_for(lambda: sandboxed(renderers(window_processes(root_pid))[0]), 15, step=0.5)
    procs = record_processes(label, root_pid)
    found, how = renderers(procs)
    check(name, sandboxed(found), f'{how}: ' + ('; '.join(brief(info) for info in found) or 'none')
          if found else f'no renderer found among {len(procs)} processes of her window')
    return procs


def window_of(pid, title='OpenAmika'):
    """Her window's X id (wmctrl: the window manager's list), by its title and _NET_WM_PID."""
    for line in run('wmctrl', '-l', '-p').stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and parts[4] == title and (pid is None or parts[2] == str(pid)):
            return int(parts[0], 16)
    return None


def xprop(wid, *names):
    found = {}
    for line in run('xprop', '-id', hex(wid), *names).stdout.splitlines():
        name, _, value = line.partition('=')
        found[name.split('(')[0].strip()] = value.strip()
    return found


def geometry(wid):
    """(x, y, width, height, depth, visual class) from xwininfo."""
    text = run('xwininfo', '-id', hex(wid)).stdout

    def number(label):
        match = re.search(rf'{label}:\s*(-?\d+)', text)
        return int(match.group(1)) if match else None
    visual = re.search(r'Visual Class:\s*(\w+)', text)
    return (number('Absolute upper-left X'), number('Absolute upper-left Y'), number('Width'), number('Height'),
            number('Depth'), visual.group(1) if visual else None)


def stacking():
    value = run('xprop', '-root', '_NET_CLIENT_LIST_STACKING').stdout
    return [int(x, 16) for x in re.findall(r'0x[0-9a-fA-F]+', value)]


def screenshot(name):
    path = OUT / f'{name}.png'
    done = run('import', '-window', 'root', path)
    return path if done.returncode == 0 and path.exists() else None


def pixel(path, x, y):
    text = run('convert', path, '-crop', f'1x1+{x}+{y}', '+repage', '-depth', '8', 'txt:-').stdout
    match = re.search(r'#([0-9A-Fa-f]{6})', text)
    return tuple(int(match.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if match else None


def near(colour, wanted, slack=24):
    return colour is not None and all(abs(a - b) <= slack for a, b in zip(colour, wanted))


def log_tail(name='pet.log', lines=25):
    try:
        return '\n'.join((ROOT / 'logs' / name).read_text('utf-8', 'replace').splitlines()[-lines:])
    except OSError:
        return '(no log)'


def log_size():
    try:
        return pw.LOG.stat().st_size
    except OSError:
        return 0


def log_since(offset):
    """What pet.log gained after byte `offset` (one window's own lines)."""
    try:
        with open(pw.LOG, 'rb') as handle:
            handle.seek(offset)
            return handle.read().decode('utf-8', 'replace')
    except OSError:
        return ''


def sandboxed(found) -> bool:
    """True when her page's renderers were found and every one of them runs in Chromium's sandbox (in_sandbox)."""
    return bool(found) and all(in_sandbox(info) for info in found)


FALLBACK = pw.SANDBOX_RETRY      # pet.log's line before her window starts once more without the sandbox (launch.py too)
# Qt WebEngine's own line when QTWEBENGINE_DISABLE_SANDBOX is set: it then starts Chromium with --no-sandbox. (A
# variable set for pet.py after it started is not in /proc/<pid>/environ, which keeps what it started with.)
QT_NO_SANDBOX = 'Sandboxing disabled by user.'
# pet.log's line once her page is alive (pet.sandbox_line): what Chromium's sandbox holds her page with
SAID_STATES = (("her page runs in Chromium's sandbox with both of its layers", 'namespaces'),
               ("her page runs in Chromium's sandbox with its seccomp filter, but without its namespace layer",
                'seccomp'),
               ("her page runs without Chromium's sandbox", 'off'))


def said_sandbox(said):
    """(state, line) of pet.py's last line in `said` on what Chromium's sandbox holds her page with, or (None, None)."""
    found = (None, None)
    for line in said.splitlines():
        for words, state in SAID_STATES:
            if line.startswith('pet: ' + words):
                found = (state, line.strip())
    return found


def proc_state(procs):
    """What /proc shows Chromium's sandbox holding her page with: 'namespaces' (every renderer with the seccomp
    filter and a pid namespace of its own), 'seccomp' (the filter without the namespace), 'off' (--no-sandbox), or
    None (no renderer, or one with neither)."""
    found, _ = renderers(procs)
    if found and all(info['seccomp'] == '2' for info in found):
        return 'namespaces' if all(own_pid_namespace(info) for info in found) else 'seccomp'
    if any(info['no_sandbox_switch'] for info in procs):
        return 'off'
    return None


def namespace_layer(procs) -> str:
    """Whether her renderers have Chromium's namespace layer, in words with their NSpid."""
    found, _ = renderers(procs)
    if not found:
        return 'no renderer found'
    spaced = ', '.join(info['nspid'].replace('\t', ' ') for info in found)
    if all(own_pid_namespace(info) for info in found):
        return f'namespace layer there (NSpid {spaced})'
    return f'namespace layer not there (NSpid {spaced}: one field, no pid namespace of its own)'


def told_truly(label, procs):
    """A row: pet.log's line on Chromium's sandbox (it comes once her page is alive) says what /proc shows. Returns
    (what /proc shows, pet.log's line)."""
    wait_for(lambda: said_sandbox(log_since(OPENED['log']))[0], 25)
    state, line = said_sandbox(log_since(OPENED['log']))
    seen = proc_state(procs)
    check(f"{label}: pet.log says what Chromium's sandbox holds her page with, as /proc shows it",
          state is not None and state == seen, f'/proc: {seen}, {namespace_layer(procs)}; pet.log: {line or "no line"}')
    return seen, line or ''


def first_start(label, said):
    """A row: her window opened at its first start (no start again without the sandbox in its lines of pet.log)."""
    retried = FALLBACK in said
    check(f'{label}: her window opened at its first start, with Chromium\'s sandbox left on (Qt did not stop: no '
          '"Chromium stopped her window at its start" in pet.log)', not retried and QT_NO_SANDBOX not in said,
          (said[max(0, said.find('FATAL') - 200):said.find('FATAL') + 300] if 'FATAL' in said else '')
          + (' | started again without the sandbox' if retried else '')
          + (f' | Qt: "{QT_NO_SANDBOX}"' if QT_NO_SANDBOX in said else ''))
    return not retried


def seccomp_row(label, root_pid):
    """A row: her renderer has Chromium's seccomp filter and no process of her window has --no-sandbox; its detail
    says whether the namespace layer is there too (not required). Her window's processes are kept
    (record_processes) and returned."""
    def filtered():
        found = renderers(window_processes(root_pid))[0]
        return found and all(info['seccomp'] == '2' for info in found)
    wait_for(filtered, 15, step=0.5)
    procs = record_processes(label, root_pid)
    found, how = renderers(procs)
    check(f"{label}: her page's renderer runs with Chromium's seccomp filter, and no process of her window has "
          '--no-sandbox (the row says whether the namespace layer is there too)',
          found and all(info['seccomp'] == '2' for info in found) and not any(p['no_sandbox_switch'] for p in procs),
          f'{namespace_layer(procs)}; {how}: ' + '; '.join(brief(info) for info in found))
    fact(f"Chromium's namespace layer ({label})", namespace_layer(procs))
    return procs
# what makes Qt WebEngine list the switches it starts Chromium with ("Init Parameters") in pet.log; main() sets it
QT_LOGGING_RULES = 'qt.webenginecontext.debug=true'


def qt_switches(said):
    """The switches Qt WebEngine started this window's Chromium with, as its qt.webenginecontext lines list them after
    "Init Parameters" (names without their dashes); None when this window's lines in pet.log list none."""
    start = said.find('Init Parameters')
    if start < 0:
        return None
    names = re.findall(r'^\S*\s*\*\s+"?([A-Za-z0-9][\w.-]*)"?', said[start:], re.M)
    return names or None


def kept_sandbox(said, procs):
    """'' when nothing says her window runs without Chromium's sandbox: no line of pet.py's about it, no Qt line, no
    --no-sandbox among Qt's switches or in her window's processes; else what does."""
    switches = qt_switches(said) or []
    found = [what for what, there in (
        (f'pet.log: "{FALLBACK}"', FALLBACK in said), (f'pet.log: Qt\'s "{QT_NO_SANDBOX}"', QT_NO_SANDBOX in said),
        ("no-sandbox among Qt's switches", 'no-sandbox' in switches),
        ('--no-sandbox in ' + ', '.join(str(p['pid']) for p in procs if p['no_sandbox_switch']),
         any(p['no_sandbox_switch'] for p in procs))) if there]
    return '; '.join(found)


def media_answer(value) -> str:
    """One getUserMedia answer the stub page reported, in words."""
    if not isinstance(value, dict):
        return str(value)
    if value.get('got'):
        return f"a stream after {value.get('ms')} ms"
    return f"{value.get('name')}: {value.get('message') or '(no message)'} after {value.get('ms')} ms"


def got_stream(value) -> bool:
    return isinstance(value, dict) and value.get('got') is True


# what Chromium says when a device it was allowed to open did not start ("Timeout starting video source", "Could not
# start audio source", "Error starting capture", "Device in use"): not a refusal
DEVICE_FAILED = re.compile(r'start|timeout|in use|could not|not readable|hardware', re.I)


def answered_without(value) -> bool:
    """The page's request was answered without a stream, and not because a device failed to start or was not found
    (which a request that was let through gets too); the stub's own 20 s limit (name 'Error') is no answer."""
    return (isinstance(value, dict) and value.get('got') is False and value.get('name') != 'Error'
            and value.get('name') not in ('NotReadableError', 'OverconstrainedError', 'NotFoundError')
            and not DEVICE_FAILED.search(str(value.get('message') or '')))


def rule_said(said, origin, kind):
    """What her window's rule answered (pet.permission_line's line in this window's pet.log) when a page of `origin`
    asked for `kind` (Qt's name: MediaAudioCapture, MediaVideoCapture): 'allowed', 'refused', or None when nothing
    in pet.log says it was asked."""
    answers = re.findall(rf'^pet: {re.escape(origin)}(?:/\S*)? asked for {kind}: (allowed|refused)', said, re.M)
    return answers[-1] if answers else None


OPENED = {'log': 0}
STATE_DIR = ROOT / 'logs' / 'pet-window'


PROBE = r'''
import errno, socket, sys
where, action = sys.argv[1], sys.argv[2]
sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.settimeout(3)
try:
    sock.connect("\0" + where if action == "abstract" else where)
except OSError as error:
    print(errno.errorcode.get(error.errno, str(error)))
    sys.exit(0)
if action == "close":
    sock.sendall(b"close")
print("connected")
'''


def probe_as(user, where, action):
    """Connect to `where` as `user` (None: root) through sudo and say what happened: an errno name or 'connected'."""
    prefix = ['sudo', '-n'] + (['-u', user] if user else [])
    done = run(*prefix, '/usr/bin/python3', '-I', '-c', PROBE, where, action, cwd='/')
    return (done.stdout.strip() or done.stderr.strip())[-200:]


# Ubuntu's package for each library Qt 6's X11 plugin and Qt WebEngine link (Qt's "Qt for X11 Requirements")
LIBRARY_PACKAGES = {
    'libxcb-cursor.so.0': 'libxcb-cursor0', 'libxcb-icccm.so.4': 'libxcb-icccm4', 'libxcb-image.so.0': 'libxcb-image0',
    'libxcb-keysyms.so.1': 'libxcb-keysyms1', 'libxcb-render-util.so.0': 'libxcb-render-util0',
    'libxcb-shape.so.0': 'libxcb-shape0', 'libxcb-randr.so.0': 'libxcb-randr0', 'libxcb-xfixes.so.0': 'libxcb-xfixes0',
    'libxcb-xinerama.so.0': 'libxcb-xinerama0', 'libxcb-xkb.so.1': 'libxcb-xkb1', 'libxcb-sync.so.1': 'libxcb-sync1',
    'libxcb-shm.so.0': 'libxcb-shm0', 'libxcb-glx.so.0': 'libxcb-glx0', 'libxcb-util.so.1': 'libxcb-util1',
    'libxkbcommon-x11.so.0': 'libxkbcommon-x11-0', 'libxkbcommon.so.0': 'libxkbcommon0',
    'libX11-xcb.so.1': 'libx11-xcb1',
    'libxkbfile.so.1': 'libxkbfile1', 'libXcomposite.so.1': 'libxcomposite1', 'libXdamage.so.1': 'libxdamage1',
    'libXrandr.so.2': 'libxrandr2', 'libXtst.so.6': 'libxtst6', 'libxshmfence.so.1': 'libxshmfence1',
    'libgbm.so.1': 'libgbm1', 'libnss3.so': 'libnss3', 'libnssutil3.so': 'libnss3', 'libsmime3.so': 'libnss3',
    'libnspr4.so': 'libnspr4', 'libplc4.so': 'libnspr4', 'libplds4.so': 'libnspr4', 'libasound.so.2': 'libasound2t64',
    'libEGL.so.1': 'libegl1', 'libGL.so.1': 'libgl1', 'libOpenGL.so.0': 'libopengl0',
    'libfontconfig.so.1': 'libfontconfig1',
}


def libraries_missing(qt_dir: Path):
    """What ldd cannot find for Qt's X11 plugin, its OpenGL integrations, QtWebEngineProcess and Qt WebEngine."""
    parts = [qt_dir / 'plugins' / 'platforms' / 'libqxcb.so', qt_dir / 'libexec' / 'QtWebEngineProcess',
             qt_dir / 'lib' / 'libQt6WebEngineCore.so.6']
    parts += sorted((qt_dir / 'plugins' / 'xcbglintegrations').glob('*.so'))
    missing = set()
    for part in parts:
        missing |= {line.split()[0] for line in run('ldd', part).stdout.splitlines() if 'not found' in line}
    return sorted(missing)


# the versions and licenses of what the install brought (THIRD_PARTY_NOTICES.md names them)
VERSIONS = r'''
import importlib.metadata as m, json
found = {}
for name in ("pywebview", "PyQt6", "PyQt6-Qt6", "PyQt6-sip", "PyQt6-WebEngine", "PyQt6-WebEngine-Qt6", "QtPy",
             "bottle", "proxy_tools", "typing_extensions", "packaging"):
    try:
        meta = m.metadata(name)
        found[name] = f"{meta['Version']} ({meta.get('License-Expression') or meta.get('License') or '?'})"[:80]
    except m.PackageNotFoundError:
        found[name] = "not installed"
print(json.dumps(found))
'''


# ── the parts ─────────────────────────────────────────────────────────────────────────────────────────────────────
def install():
    fact('Python of her window', f'{PY} ({run(PY, "-c", "import sys; print(sys.version.split()[0])").stdout.strip()})')
    fact('GET /api/pet download_mb on Linux', pw.download_mb())
    fact('glibc, machine', f'{pw.glibc_version()}, {pw.platform.machine()}')
    check("Qt6 WebEngine's wheels fit this system (wheels_reason)", pw.wheels_reason() == '', pw.wheels_reason())
    must('her brain Python has no pywebview / Qt6 WebEngine yet', not pw.has_pywebview(PY, fresh=True))
    must('on Linux the page installs in the background (installs_in_background)', pw.installs_in_background())
    started = time.monotonic()
    answer = pw.install_start()                         # as POST /api/pet/install calls it on Linux: the defaults
    check('Install and open: install_start() answers at once, while pip runs on',
          answer == {'ok': True, 'installing': True} and time.monotonic() - started < 60, answer)
    seen = []                                            # what GET /api/pet says meanwhile, as the page asks it
    while pw.installing() and time.monotonic() - started < pw.INSTALL_TIMEOUT_LINUX_S + 120:
        state = pw.install_state() or {}
        if state.get('installing'):
            seen.append(state.get('install_mb'))
        time.sleep(2.0)
    took = time.monotonic() - started
    state = pw.install_state()
    fact("GET /api/pet's install_mb every 2 s while pip ran", ', '.join(f'{mb:g}' for mb in seen) or 'not asked in time')
    check('install_mb only grows while pip runs', seen == sorted(seen), seen[:40])
    answer = {'ok': True} if not pw.installing() and state is None else (state or {'installing': True})
    text = (ROOT / 'logs' / 'pet-install.log').read_text('utf-8', 'replace')
    (OUT / 'pet-install.log').write_text(text, 'utf-8')
    sizes = [(name, float(size) * {'kB': 0.001, 'MB': 1, 'GB': 1000}[unit])
             for name, size, unit in re.findall(r'Downloading (\S+) \(([\d.]+) (kB|MB|GB)\)', text)]
    total = sum(size for _, size in sizes)
    fact('install took', f'{took:.0f} s (pip may take {pw.INSTALL_TIMEOUT_LINUX_S:.0f} s here)')
    fact('downloaded', f'{total:.1f} MB in {len(sizes)} files: ' +
         ', '.join(f'{name.split("-")[0]} {size:.1f} MB' for name, size in sorted(sizes, key=lambda s: -s[1])[:4]))
    must('the install ended without an error (GET /api/pet has no install_error)', answer == {'ok': True}, answer)
    check('the download is about the 220 MB the page names (160-280 MB)', not sizes or 160 <= total <= 280,
          f'{total:.1f} MB' if sizes else "pip's output named no sizes")
    must('afterwards the gateway finds pywebview and Qt6 WebEngine there', pw.has_pywebview(PY, fresh=True))
    versions = run(PY, '-c', VERSIONS)
    fact('installed', versions.stdout.strip() or versions.stderr.strip()[-300:])
    qt = run(PY, '-c', 'from PyQt6.QtCore import QT_VERSION_STR as q; from PyQt6.QtWebEngineCore import '
             'qWebEngineVersion as w, qWebEngineChromiumVersion as c; print(q, w(), c())')
    fact('Qt, Qt WebEngine, Chromium', qt.stdout.strip() or qt.stderr.strip()[-300:])
    qt_dir = run(PY, '-c', 'import PyQt6, os; print(os.path.join(os.path.dirname(PyQt6.__file__), "Qt6"))')
    qt_dir = Path(qt_dir.stdout.strip())
    missing = libraries_missing(qt_dir)
    fact('libraries Qt6 WebEngine links that this runner lacked (pet.sh installed libxcb-cursor0, as the README says)',
         ', '.join(missing) or 'none')
    if missing:                          # a server image lacks some a desktop has: add them, and say which
        packages = sorted({LIBRARY_PACKAGES[name] for name in missing if name in LIBRARY_PACKAGES})
        if packages:
            run('sudo', '-n', 'env', 'DEBIAN_FRONTEND=noninteractive', 'apt-get', 'install', '-y',
                '--no-install-recommends', *packages, timeout=900)
        fact('so the check installed', ' '.join(packages) or 'nothing (no package known for them)')
        missing = libraries_missing(qt_dir)
    must('every library Qt6 WebEngine links is on this system now', not missing, ', '.join(missing) or 'none missing')


def unit_tests():
    """The pet tests in her brain Python, where pywebview and Qt6 WebEngine are installed now: the socket tests on
    Linux, and the check that the installed pywebview appends the media switch the way the filter expects."""
    done = run(PY, '-B', '-m', 'pytest', 'tests/test_pet.py', 'tests/test_pet_button.py', '-q', '-p',
               'no:cacheprovider', '-k', 'not live', '-rs', cwd=ROOT, timeout=600)
    (OUT / 'pytest-pet.txt').write_text(done.stdout + done.stderr, 'utf-8')
    tail = (done.stdout.strip().splitlines() or ['(no output)'])[-1]
    check('tests/test_pet.py and test_pet_button.py in her brain Python with Qt installed', done.returncode == 0, tail)
    one = run(PY, '-B', '-m', 'pytest', 'tests/test_pet.py::MediaRequestTests::'
              'test_the_installed_pywebview_adds_the_switch_the_way_the_filter_expects', '-q', '-p', 'no:cacheprovider',
              cwd=ROOT, timeout=120)
    tail = (one.stdout.strip().splitlines() or ['(no output)'])[-1]
    check('the installed pywebview appends the media switch where the filter takes it out (read in its qt.py)',
          one.returncode == 0 and '1 passed' in tail, tail)
    rows = run(PY, '-B', '-m', 'pytest', 'tests/test_launch_linux.py', '-q', '-p', 'no:cacheprovider', '-k',
               'pet_window_row', cwd=ROOT, timeout=300)
    (OUT / 'pytest-launcher-pet.txt').write_text(rows.stdout + rows.stderr, 'utf-8')
    tail = (rows.stdout.strip().splitlines() or ['(no output)'])[-1]
    check("launch.py --pet's row takes what her window started with it (tests/test_launch_linux.py)",
          rows.returncode == 0 and '2 passed' in tail, tail)
    retry = run(PY, '-B', '-m', 'pytest', 'tests/test_pet.py', 'tests/test_pet_button.py', '-q', '-p',
                'no:cacheprovider', '-k', 'without_the_sandbox or sandbox_is_followed', cwd=ROOT, timeout=300)
    tail = (retry.stdout.strip().splitlines() or ['(no output)'])[-1]
    check('the retry without the sandbox, with stand-ins, in her brain Python (launch.py --pet\'s row and '
          'pet_window.start())', retry.returncode == 0 and '2 passed' in tail, tail)


def open_window(base, label):
    """pet_window.start() as POST /api/pet/open does; then wait for her page's hand-over and its 'ready' socket.
    Returns when it started (for reports()); OPENED['log'] is where this window's lines in pet.log begin."""
    since = time.monotonic()
    OPENED['log'] = log_size()
    answer = pw.start(base)
    must(f'{label}: pet_window.start() opens her window', answer.get('ok') and not answer.get('already'),
         f'{answer} | pet.log: {log_tail(lines=6)}')
    must(f'{label}: her page in the window is alive (it asked for its hand-over)',
         wait_for(lambda: reports('handover', since=since), 60), log_tail(lines=6))
    must(f'{label}: the window\'s sockets say it is open and ready',
         pw.running() and wait_for(lambda: pw.running(NAME + pw.READY), 20))
    return since


def close_window(label, proc=None):
    proc = proc or pw._child
    answer = pw.close()
    check(f'{label}: pet_window.close() closes her through her socket', answer == {'ok': True, 'was_running': True},
          answer)
    if proc is not None:
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            pass
        check(f'{label}: pet.py ended with exit code 0', proc.returncode == 0, proc.returncode)
    check(f'{label}: no Qt WebEngine process is left', wait_for(lambda: not pet_processes(), 10),
          pet_processes())
    check(f'{label}: her sockets are gone', not (pw.ipc_folder() / (NAME + '.sock')).exists()
          and not (pw.ipc_folder() / (NAME + pw.READY + '.sock')).exists())


def media_rows(name, value, rule, wanted):
    """A row of the microphone rule: `wanted` 'allowed' (a stream, and her window's rule allowed it) or 'refused' (no
    stream, and her rule refused it). The DOMException alone cannot say who refused: Qt WebEngine may report its
    embedder's refusal as another error than NotAllowedError, and a device that did not start rejects as well."""
    page_ok = got_stream(value) if wanted == 'allowed' else answered_without(value)
    check(name, page_ok and rule == wanted,
          f'{media_answer(value) if value is not None else "no answer"}; her rule: {rule or "not asked (pet.log)"}')


def the_window(base):
    since = open_window(base, 'window')
    proc = pw._child
    procs = renderer_row("her page's renderer runs in Chromium's sandbox (a seccomp filter, a pid namespace of its "
                         'own, no --no-sandbox)', 'window', proc.pid)
    told_truly('window', procs)
    fact('Qt WebEngine processes of her first window', f'{len(procs)} below pet.py; {len(pet_processes())} of this '
         f'user by the name {COMM} or their command line')
    said = log_since(OPENED['log'])
    switches = qt_switches(said)
    fact("the switches Qt started her window's Chromium with (pet.log, qt.webenginecontext)",
         ', '.join(switches) if switches else 'not listed in pet.log')
    reason = kept_sandbox(said, procs)
    check('pet.py kept the sandbox here (no line about it in pet.log, no "Sandboxing disabled by user." from Qt, no '
          "--no-sandbox among Qt's switches or in her window's processes)", not reason, reason)
    media_switches = {'use-fake-device-for-media-stream', 'use-fake-ui-for-media-stream'} & set(switches or ())
    if media_switches:    # the list shows QTWEBENGINE_CHROMIUM_FLAGS' switches (pet.sh's fake device at least)
        check("Qt started her window's Chromium without --use-fake-ui-for-media-stream, which grants every media "
              "request by itself (its switches in pet.log, which list pet.sh's --use-fake-device-for-media-stream)",
              'use-fake-ui-for-media-stream' not in media_switches, ', '.join(switches)[:300])
    elif switches:
        fact("Qt's switches and the media ones", "the list has neither media switch, not even pet.sh's fake device: "
             'not decided from it')
    check('without a compositor pet.log says her see-through window shows in a black box (libX11: no owner of '
          '_NET_WM_CM_S0)', 'no compositor runs on this X11 desktop' in said, said.strip()[-300:])
    mic = wait_for(lambda: reports('mic', origin=base, since=since), 30)
    camera = wait_for(lambda: reports('camera', origin=base, since=since), 30)
    seen = wait_for(lambda: reports('permissions', origin=base, since=since), 10)
    said = log_since(OPENED['log'])                      # pet.py writes its rule's answer before the page hears it
    media_rows("her own page gets the microphone (Chromium's fake capture device), and her window's rule allowed it "
               '(pet.log)', mic[-1]['value'] if mic else None, rule_said(said, base, 'MediaAudioCapture'), 'allowed')
    media_rows("her own page is refused the camera (the rule: the microphone only): no stream, and her window's rule "
               'refused it (pet.log)', camera[-1]['value'] if camera else None,
               rule_said(said, base, 'MediaVideoCapture'), 'refused')
    fact('navigator.permissions on her page afterwards', seen[-1]['value'] if seen else 'no answer')
    cache = STATE_DIR / 'webview' / 'http-cache'
    files = wait_for(lambda: [p for p in cache.rglob('*') if p.is_file()] if cache.is_dir() else [], 15)
    check("her page's HTTP cache is in her folder (logs/pet-window/webview/http-cache; the stub page loads a script "
          'that may be cached a day)', files, f'{len(files or [])} files in {cache}')
    # Qt may have made its default folder before prepare_linux() moved the cache: what is there is a fact
    elsewhere = [p for p in (Path.home() / '.cache').glob('*/QtWebEngine/pywebview')]
    fact("Qt's default cache folder (~/.cache/<app>/QtWebEngine/pywebview)",
         ', '.join(f'{p}: {sum(1 for q in p.rglob("*") if q.is_file())} files' for p in elsewhere) or 'none')
    check('her state folder (logs/pet-window: her webview profile) is 0700',
          oct(STATE_DIR.stat().st_mode & 0o777) == '0o700', oct(STATE_DIR.stat().st_mode & 0o777))
    folder = pw.ipc_folder()
    info = folder.lstat()
    check('her sockets are in a folder of her user alone (0700)', oct(info.st_mode & 0o777) == '0o700'
          and info.st_uid == os.getuid(), f'{folder} {oct(info.st_mode & 0o777)} uid {info.st_uid}')
    table = Path('/proc/net/unix').read_text()
    check('no abstract socket name of hers exists', '@openamika-pet' not in table)
    check('the socket file is in the kernel\'s table', str(folder / (NAME + '.sock')) in table)

    wid = wait_for(lambda: window_of(proc.pid), 20)
    must('the window manager lists her window (title OpenAmika, her pid)', wid, run('wmctrl', '-l', '-p').stdout)
    props = xprop(wid, '_NET_WM_STATE', '_MOTIF_WM_HINTS', '_NET_WM_WINDOW_TYPE', 'WM_CLASS')
    (OUT / 'xprop-window.txt').write_text(json.dumps(props, indent=1), 'utf-8')
    check('always on top: _NET_WM_STATE has _NET_WM_STATE_ABOVE', 'ABOVE' in props.get('_NET_WM_STATE', ''),
          props.get('_NET_WM_STATE'))
    hints = [int(v, 16) for v in re.findall(r'0x[0-9a-fA-F]+', props.get('_MOTIF_WM_HINTS', ''))]
    check('no decorations: _MOTIF_WM_HINTS asks for none', len(hints) >= 3 and hints[0] & 0x2 and hints[2] == 0,
          props.get('_MOTIF_WM_HINTS'))
    x, y, width, height, depth, visual = geometry(wid)
    check('a 32-bit TrueColor visual (an alpha channel for her see-through window)',
          depth == 32 and visual == 'TrueColor', f'depth {depth}, {visual}')
    fact('her window', f'{width}x{height} at {x},{y}')

    backdrop = subprocess.Popen([str(PY), '-c', BACKDROP], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.STDOUT, start_new_session=True)
    try:
        under = wait_for(lambda: window_of(backdrop.pid, 'Backdrop'), 20)
        must('a second, ordinary window opens (a green backdrop)', under)
        run('xdotool', 'windowactivate', '--sync', under)
        run('xdotool', 'windowraise', under)
        time.sleep(1.0)
        order = stacking()
        check('after the other window is raised and active, hers is still above it',
              wid in order and under in order and order.index(wid) > order.index(under),
              [hex(w) for w in order])
        centre, corner = (x + width // 2, y + height // 2), (x + 12, y + 12)
        plain = screenshot('without-compositor')
        check('without a compositor her window covers the backdrop: its transparent corner is not see-through',
              plain and not near(pixel(plain, *corner), GREEN) and near(pixel(plain, *centre), MAGENTA),
              f'corner {pixel(plain, *corner) if plain else None}, centre {pixel(plain, *centre) if plain else None}')
        # no configuration file: Debian's and Ubuntu's /etc/xdg/picom.conf is picom's sample, which draws inactive
        # windows at 80 % (hers is inactive now: the backdrop was activated), with shadows and fading
        fact('picom', run('picom', '--version').stdout.strip() or '?')
        compositor = subprocess.Popen(['picom', '--config', '/dev/null', '--backend', 'xrender'],
                                      stdin=subprocess.DEVNULL, stdout=open(OUT / 'picom.log', 'wb'),
                                      stderr=subprocess.STDOUT)
        time.sleep(3.0)
        check('a compositor runs (picom, xrender, no configuration file)', compositor.poll() is None,
              compositor.returncode)
        shot = screenshot('with-compositor')
        check('with a compositor she is see-through: the backdrop shows in her corner, her square stays opaque',
              shot and near(pixel(shot, *corner), GREEN) and near(pixel(shot, *centre), MAGENTA),
              f'corner {pixel(shot, *corner) if shot else None}, centre {pixel(shot, *centre) if shot else None}')
    finally:
        backdrop.terminate()

    command('zoom')
    zoomed = wait_for(lambda: reports('zoomed', since=since), 15)
    time.sleep(1.0)
    x2, y2, width2, height2, _, _ = geometry(wid)
    check('her wheel zoom (PetApi.zoom on the Qt thread) grows the window around her feet',
          zoomed and abs(width2 - round(width * 1.25)) <= 2 and abs(height2 - round(height * 1.25)) <= 2
          and abs((y2 + height2) - (y + height)) <= 2 and abs((x2 + width2 // 2) - (x + width // 2)) <= 2,
          f'{width}x{height} at {x},{y} -> {width2}x{height2} at {x2},{y2}')

    # dragging her, as ui/use.js does on Linux: a left press asks start_move, the window manager moves the window
    press = (x2 + width2 // 2, y2 + height2 // 2)                   # her magenta square
    pressed = time.monotonic()
    run('xdotool', 'mousemove', '--sync', *press)
    run('xdotool', 'mousedown', '1')
    moved = wait_for(lambda: reports('move', since=pressed), 10)
    time.sleep(0.5)
    for step in range(1, 11):
        run('xdotool', 'mousemove', press[0] - 30 * step, press[1] - 5 * step)
        time.sleep(0.05)
    time.sleep(0.5)
    run('xdotool', 'mouseup', '1')
    time.sleep(1.5)
    x3, y3, _, _, _, _ = geometry(wid)
    check('a press on her asks the desktop to move her window (start_move: QWindow.startSystemMove, answered yes)',
          moved and moved[-1]['value'] is True, moved[-1]['value'] if moved else 'no answer')
    check('dragging her moves the window with the pointer (openbox, _NET_WM_MOVERESIZE)',
          abs((x3 - x2) + 300) <= 12 and abs((y3 - y2) + 50) <= 12, f'{x2},{y2} -> {x3},{y3} (dragged by -300,-50)')

    other = base.replace('localhost', '127.0.0.1')
    command(other + '/cross')
    refused = wait_for(lambda: reports('mic', origin=other, since=since), 40)
    camera = wait_for(lambda: reports('camera', origin=other, since=since), 30)
    seen = wait_for(lambda: reports('permissions', origin=other, since=since), 10)
    said = log_since(OPENED['log'])
    media_rows("another origin in the same window is refused the microphone: no stream, and her window's rule "
               'refused it (pet.log)', refused[-1]['value'] if refused else None,
               rule_said(said, other, 'MediaAudioCapture'), 'refused')
    media_rows("another origin in the same window is refused the camera: no stream, and her window's rule refused it "
               '(pet.log)', camera[-1]['value'] if camera else None, rule_said(said, other, 'MediaVideoCapture'),
               'refused')
    fact('navigator.permissions on another origin afterwards', seen[-1]['value'] if seen else 'no answer')
    fact("what her window's rule answered (pet.log)",
         ' | '.join(re.findall(r'^pet: \S+ asked for .*$', log_since(OPENED['log']), re.M)) or 'nothing')
    guard_replay(base, since)

    sock = str(folder / (NAME + '.sock'))
    said = probe_as(OTHER_USER, sock, 'close')
    check(f'another user ({OTHER_USER}) cannot reach her socket (her 0700 folder)', said in ('EACCES', 'EPERM'), said)
    said = probe_as(OTHER_USER, NAME, 'abstract')
    check('nobody can reach her through an abstract name', said in ('ECONNREFUSED', 'ENOENT'), said)
    said = probe_as(None, sock, 'close')
    time.sleep(2.0)
    check('root reaches the socket, but its "close" is not heard (SO_PEERCRED: not her user)',
          said == 'connected' and pw.running() and proc.poll() is None, said)
    close_window('window', proc)
    fact("what Qt kept in her profile folder after her first window (logs/pet-window/webview: its entries; files "
         "about permissions)", profile_folder())
    try:
        kept = json.loads((STATE_DIR / 'window.json').read_text('utf-8'))
    except (OSError, ValueError):
        kept = {}
    check('her position is kept where the drag left her (logs/pet-window/window.json)',
          abs(kept.get('x', -9999) - x3) <= 12 and abs(kept.get('y', -9999) - y3) <= 12, f'{kept} vs {x3},{y3}')


def permission_files():
    """The files under her profile folder (logs/pet-window/webview) that Qt keeps permission answers in."""
    folder = STATE_DIR / 'webview'
    return sorted(str(p.relative_to(folder)) for p in folder.rglob('*') if p.is_file() and 'ermission' in p.name) \
        if folder.is_dir() else []


def profile_folder() -> str:
    """Her profile folder's entries, and its files about permissions with the start of each."""
    folder = STATE_DIR / 'webview'
    if not folder.is_dir():
        return 'no such folder'
    shown = []
    for name in permission_files():
        try:
            shown.append(f'{name}: {(folder / name).read_text("utf-8", "replace")[:200]}')
        except OSError as error:
            shown.append(f'{name}: {error}')
    return (', '.join(sorted(p.name for p in folder.iterdir())) + ' | '
            + ('; '.join(shown) or 'no file about permissions'))


def without_runtime_dir(base):
    """No XDG_RUNTIME_DIR: the folder in logs/; a second start; --close-with; a window that crashed. The second
    window on the same profile folder also shows that her rule is asked every time (pet.ask_every_time)."""
    os.environ.pop('XDG_RUNTIME_DIR', None)
    folder = pw.ipc_folder()
    check('without XDG_RUNTIME_DIR her sockets go to logs/pet-window/ipc',
          folder == ROOT / 'logs' / 'pet-window' / 'ipc', folder)
    since = open_window(base, 'no XDG_RUNTIME_DIR')
    wait_for(lambda: reports('camera', origin=base, since=since), 30)
    said = log_since(OPENED['log'])
    asked = (rule_said(said, base, 'MediaAudioCapture'), rule_said(said, base, 'MediaVideoCapture'))
    kept = permission_files()
    check('her rule is asked every time: this second window on the same profile folder asks it again for the '
          'microphone and the camera (its own lines in pet.log), and Qt keeps no answer in that folder (no file about '
          'permissions under logs/pet-window/webview)', asked == ('allowed', 'refused') and not kept,
          f'microphone: {asked[0] or "not asked"}, camera: {asked[1] or "not asked"}; {profile_folder()}')
    check('that folder is 0700 too', oct(folder.lstat().st_mode & 0o777) == '0o700')
    second = run(PY, ROOT / 'pet.py', '--url', base, timeout=90, cwd=ROOT)
    check('a second pet.py finds her window and leaves with exit code 0', second.returncode == 0
          and 'already open' in second.stderr, (second.returncode, second.stderr.strip()[-200:]))
    close_window('no XDG_RUNTIME_DIR')

    server = subprocess.Popen(['sleep', '600'])
    log = open(OUT / 'pet-direct.log', 'ab')
    pet = subprocess.Popen([str(PY), str(ROOT / 'pet.py'), '--url', base, '--close-with', str(server.pid)],
                           cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                           start_new_session=True)
    must('pet.py --close-with: her window opens', wait_for(lambda: pw.running(NAME + pw.READY), 60))
    server.kill()
    server.wait()
    try:
        pet.wait(20)
    except subprocess.TimeoutExpired:
        pass
    check('--close-with: she closes when that process ends, exit code 0', pet.returncode == 0, pet.returncode)
    check('--close-with: nothing says she is open any more', not pw.running())

    pet = subprocess.Popen([str(PY), str(ROOT / 'pet.py'), '--url', base], cwd=ROOT, stdin=subprocess.DEVNULL,
                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    must('a window that will crash: it opens', wait_for(lambda: pw.running(NAME + pw.READY), 60))
    os.killpg(pet.pid, signal.SIGKILL)
    pet.wait(20)
    wait_for(lambda: not pet_processes(), 10)
    left = folder / (NAME + '.sock')
    check('a crashed window leaves its socket file, which reads as "not open" (ECONNREFUSED)',
          left.exists() and not pw.running(), f'file there: {left.exists()}')
    open_window(base, 'after a crash')
    close_window('after a crash')


def launcher_window(base):
    """launch.py --pet's own way: its PetWindow row starts pet.py in a process group of its own, and stopping her
    takes her window with its Qt WebEngine processes."""
    spec = importlib.util.spec_from_file_location('openamika_launch', ROOT / 'launch.py')
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    window = launch.PetWindow(base)
    window.cmd[0] = str(PY)                             # launch.py runs in her brain Python; this script does not
    window.start()
    try:
        must('launch.py --pet: its pet window row starts pet.py in a process group of its own',
             window.state == 'starting' and window.process_group == window.proc.pid, window.state)
        must('launch.py --pet: her window opens and her page in it is alive',
             wait_for(lambda: pw.running(NAME + pw.READY), 60), log_tail(lines=6))
        window.poll()
        check('launch.py --pet: the row is up', window.state == 'up', f'{window.state} {window.detail}')
        helpers = pet_processes()
        fact('Qt WebEngine processes of her window', len(helpers))
        window.stop()
        check('launch.py --pet: stopping her ends pet.py', window.proc.poll() is not None, window.proc.returncode)
        check('launch.py --pet: and every Qt WebEngine process of her window', wait_for(lambda: not pet_processes(), 10),
              pet_processes())
        check('launch.py --pet: nothing says her window is open any more', not pw.running())
    finally:
        if window.proc is not None and window.proc.poll() is None:
            window.stop()


PROFILE_FILE = Path('/etc/apparmor.d/openamika-pet')    # where README "On Linux" puts pet.py --apparmor-profile
USERNS = {}                                             # what userns_probe() said with the knob at '0' and '1'
USERNS_PROBE = r'''
import ctypes, os
def unshare(flag):          # os.unshare is new in Python 3.12, and her brain Python may be 3.11 (uv's, on Ubuntu 26.04)
    if hasattr(os, "unshare"):
        return os.unshare(flag)
    if ctypes.CDLL(None, use_errno=True).unshare(flag) != 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
step = "unshare(CLONE_NEWUSER)"
try:
    unshare(0x10000000)     # CLONE_NEWUSER
    step = "in it, unshare(CLONE_NEWNET), which needs CAP_SYS_ADMIN there"
    unshare(0x40000000)     # CLONE_NEWNET
except Exception as error:
    print(f"{step}: {type(error).__name__}: {error}")
else:
    print("made")
'''


def userns_probe() -> str:
    """What this kernel lets an unconfined program of this user (this Python: no AppArmor profile names it) do with a
    user namespace of its own: make one, then use a capability in it (a network namespace), as Chromium's namespace
    sandbox does. Ubuntu's restriction lets the first happen and takes the capability away. 'made', or where and why
    not."""
    done = run(sys.executable, '-I', '-c', USERNS_PROBE, timeout=30)
    return (done.stdout.strip() or done.stderr.strip() or f'exit code {done.returncode}')[-200:]


def apparmor_loaded():
    """The loaded AppArmor profiles about user namespaces or Qt WebEngine (ours among them), or None unreadable."""
    done = run('sudo', '-n', 'cat', '/sys/kernel/security/apparmor/profiles', timeout=30)
    if done.returncode != 0:
        return None
    return [line for line in done.stdout.splitlines() if re.search(r'userns|qtwebengine|openamika', line, re.I)]


def kernel_clock() -> float:
    """Now, in seconds since boot (the clock of the kernel log's [stamps])."""
    try:
        return float(Path('/proc/uptime').read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def apparmor_lines(since):
    """AppArmor's lines in the kernel log after `since` (seconds since boot; through sudo dmesg), or None when the
    log cannot be read."""
    done = run('sudo', '-n', 'dmesg', timeout=30)
    if done.returncode != 0:
        return None
    lines = []
    for line in done.stdout.splitlines():
        stamp = re.match(r'\[\s*(\d+\.\d+)\]', line)
        if 'apparmor=' in line and stamp and float(stamp.group(1)) >= since - 1.0:
            lines.append(line)
    return lines


def audit_serial(line) -> int:
    """The number the kernel gave an audit line (audit(<time>:<number>)): each line gets the next one, so it orders
    the lines exactly, where their [stamps] and /proc/uptime are two clocks. 0 for a line without one."""
    found = re.search(r'audit\(\d+(?:\.\d+)?:(\d+)\)', line)
    return int(found.group(1)) if found else 0


def apparmor_mark():
    """The number of AppArmor's newest line in the kernel log now (0 when it has none), or None when the log cannot
    be read: what AppArmor writes from here on has a higher one (apparmor_after)."""
    lines = apparmor_lines(0.0)
    if lines is None:
        return None
    return max((audit_serial(line) for line in lines), default=0)


def apparmor_after(mark):
    """AppArmor's lines in the kernel log that came after apparmor_mark() gave `mark`, or None when the log cannot be
    read (then or now). Her windows open and close within a second of each other, so a window's own lines are told
    from the window's before it by their numbers, not by the time."""
    lines = None if mark is None else apparmor_lines(0.0)
    if lines is None:
        return None
    return [line for line in lines if audit_serial(line) > mark]


def apparmor_events(since):
    """AppArmor's lines in the kernel log after `since`, kept in apparmor-audit.txt: which program made a user
    namespace, which profile it ran under, what was refused. Returns a summary for the facts, or None when the log
    cannot be read."""
    lines = apparmor_lines(since)
    if lines is None:
        return None
    (OUT / 'apparmor-audit.txt').write_text('\n'.join(lines) + '\n', 'utf-8')
    counted = {}
    for line in lines:
        fields = {name: value.strip('"') for name, value in re.findall(r'(\w+)=("[^"]*"|\S+)', line)}
        key = ' '.join(f'{name}={fields[name]}' for name in ('apparmor', 'operation', 'profile', 'comm', 'info',
                                                             'target', 'capname', 'requested') if fields.get(name))
        counted[key] = counted.get(key, 0) + 1
    return '; '.join(f'{count}x {key}' for key, count in counted.items()) or 'none'


def sysctl(name, value):
    """Set a kernel setting through sudo; True when it reads `value` afterwards."""
    run('sudo', '-n', 'sysctl', '-w', f'{name}={value}')
    path = Path('/proc/sys') / name.replace('.', '/')
    return path.exists() and path.read_text().strip() == str(value)


def own_label(pid):
    """AppArmor's label of process `pid` (attr/current), or None."""
    info = process_info(pid)
    return info['apparmor'] if info else None


def without_profile_at_1(base, label):
    """Ubuntu's restriction, no profile: her window opens at its first start with the seccomp filter, and the rows say
    whether the namespace layer is there (B: pet.py does not switch the sandbox off)."""
    open_window(base, label)
    procs = seccomp_row(label, pw._child.pid)
    said = log_since(OPENED['log'])
    first_start(label, said)
    seen, line = told_truly(label, procs)
    check(f'{label}: where the namespace layer is missing, pet.log names her AppArmor profile as the way to it',
          seen != 'seccomp' or '"pet.py --apparmor-profile"' in line, line or 'no line')
    fact(f"pet.py's own AppArmor label ({label})", own_label(pw._child.pid))
    close_window(label)


def environ_of(pid):
    """Process `pid`'s environment as the kernel keeps it from its last exec (/proc/<pid>/environ), or None."""
    raw = _proc(pid, 'environ', binary=True)
    if not raw:
        return None
    return dict(part.decode('utf-8', 'replace').split('=', 1) for part in raw.split(b'\0') if b'=' in part)


def cwd_of(pid):
    try:
        return os.readlink(f'/proc/{pid}/cwd')
    except OSError:
        return None


LAUNCH = {}


def launcher():
    """launch.py as a module (its process discovery: linux_processes, linux_core_script, linux_owned)."""
    if 'module' not in LAUNCH:
        LAUNCH['module'] = load('openamika_launch_discovery', ROOT / 'launch.py')
    return LAUNCH['module']


def coerced_locale(given) -> set:
    """{'LC_CTYPE'} where Python sets LC_CTYPE=C.UTF-8 in its own environment at its start (PEP 538: no LC_ALL, and
    LC_CTYPE, else LANG, unset, C or POSIX), which an exec of pet.py then passes on; an empty set otherwise."""
    if given.get('LC_ALL') or given.get('PYTHONCOERCECLOCALE') == '0':
        return set()
    return {'LC_CTYPE'} if (given.get('LC_CTYPE') or given.get('LANG') or 'C') in ('C', 'POSIX') else set()


def own_process_rows(label, pid, sent, started_in, given, who, said):
    """A row on her window's own process (pet.py), whichever way it took to her profile, which the row names
    (pet.APPARMOR_ONCE in /proc/<pid>/environ, the environment of its last exec): the one `who` started (this
    check's child: the same pid), still in `started_in`, with the command line `sent` (after scripts/pet_apparmor.sh
    its first word is that Python's sys.executable, the same path made absolute) and every variable of `given`, the
    environment it was started with (pet.sh's QTWEBENGINE_CHROMIUM_FLAGS reached Chromium: Qt's switches). What may
    have been added on the way: pet.py's markers, what /bin/sh sets itself (PWD to the folder it runs in; bash also
    OLDPWD, SHLVL and _: pet.py puts them back for her Qt programs, qt_environment_row) and LC_CTYPE where Python
    itself coerces a C locale (coerced_locale). Returns the ways taken."""
    info = process_info(pid) or {}
    words = command_line(_proc(pid, 'cmdline', binary=True))[0]
    environ, cwd = environ_of(pid), cwd_of(pid)
    if environ is not None:
        taken = environ.get(petpy.APPARMOR_ONCE, '').split()
        python_set = coerced_locale(given)
        added = sorted(set(environ) - set(given))
        allowed = {petpy.APPARMOR_ONCE, petpy.APPARMOR_SHELL, *petpy.SHELL_VARIABLES, *python_set}
        changed = sorted(name for name, value in given.items() if environ.get(name) != value)
        odd = [name for name in changed if name not in {*petpy.SHELL_VARIABLES, *python_set}]
        pwd = environ.get('PWD')
        if pwd is not None and pwd != given.get('PWD') and not (cwd and os.path.realpath(pwd) == cwd):
            odd.append(f'PWD={pwd} (not its folder)')
        kept = (f"variables added: {', '.join(added) or 'none'}; changed: {', '.join(changed) or 'none'}"
                + (f"; LC_CTYPE as Python sets it: {environ.get('LC_CTYPE')}" if python_set else ''))
    else:                       # unreadable (not dumpable): pet.log tells the way, Qt's switches the environment
        taken = (['path'] if PATH_SAID in said else ['path', 'request'] if 'so it asks AppArmor for that profile' in
                 said else ['request'] if CLOSED_SAID in said else [])
        added, allowed, odd, kept = [], set(), [], '/proc/<pid>/environ unreadable'
    first = os.path.normpath(os.path.join(started_in, sent[0]))
    wanted = [first if 'path' in taken else sent[0], *sent[1:]]
    switches = qt_switches(said) or []
    fact(f"pet.py's own process ({label})", f"pid {pid} (parent {info.get('ppid')}), AppArmor {info.get('apparmor')}, "
         f"NoNewPrivs {info.get('no_new_privs')}, in {cwd}, ways taken: {' '.join(taken) or 'none'}, command line "
         + ' '.join(words)[:200])
    check(f"{label}: pet.py's process is the one {who} started (the same pid), in the folder it was started in, with "
          'the command line it was given (after scripts/pet_apparmor.sh its first word the same Python, made '
          'absolute) and the environment it was given (pet.sh\'s QTWEBENGINE_CHROMIUM_FLAGS among Qt\'s switches)',
          info.get('ppid') == os.getpid() and words == wanted and cwd == os.path.realpath(started_in)
          and not odd and set(added) <= allowed and 'use-fake-device-for-media-stream' in switches,
          f"ways taken: {' '.join(taken) or 'none'}; {' '.join(words)[:160]} (wanted {' '.join(wanted)[:160]}); in "
          f"{cwd}; {kept}{'; ' + ', '.join(odd) if odd else ''}; Qt's switches: {', '.join(switches) or 'not listed'}")
    return taken


def qt_environment_row(label, procs, given):
    """A row where /proc lets it be read: her window's Qt WebEngine processes got the environment pet.py was started
    with, none of pet.py's markers and the variables /bin/sh sets (pet.SHELL_VARIABLES) as `given` had them, which
    pet.py puts back after scripts/pet_apparmor.sh. Chromium makes most of them non-dumpable, which hides
    /proc/<pid>/environ: then a fact says that nothing was measured."""
    seen = next(((info, environ) for info in procs if is_qt_webengine(info)
                 for environ in [environ_of(info['pid'])] if environ is not None), None)
    if seen is None:
        fact(f"the environment of her window's Qt WebEngine processes ({label})",
             'no /proc/<pid>/environ of them could be read (Chromium makes them non-dumpable): not measured')
        return
    info, environ = seen
    markers = [name for name in (petpy.APPARMOR_ONCE, petpy.APPARMOR_SHELL) if name in environ]
    shell = [f'{name}={environ.get(name)!r} (given {given.get(name)!r})' for name in petpy.SHELL_VARIABLES
             if environ.get(name) != given.get(name)]
    check(f"{label}: her Qt WebEngine processes got the environment pet.py was started with (none of its markers; "
          'PWD, OLDPWD, SHLVL and _ as it was given them, whatever /bin/sh set on the way)', not markers and not shell,
          f"pid {info['pid']}: markers {', '.join(markers) or 'none'}; {'; '.join(shell) or 'those four as given'}")


def road_row(label, taken, said, wanted):
    """A row: pet.py took the way to her profile that `wanted` names, as /proc/<pid>/environ's marker and pet.log say:
    'path' (it executed scripts/pet_apparmor.sh, and the kernel put it under the profile by that file's path) or
    'request' (it could not, said why, and asked AppArmor for the profile instead)."""
    told = re.findall(r'^pet: .*AppArmor.*$', said, re.M)
    if wanted == 'path':
        ok = taken == ['path'] and any(PATH_SAID in line for line in told)
        name = (f'{label}: pet.py executed scripts/pet_apparmor.sh with its own command line, and pet.log says the '
                'kernel put her window under her profile by that file\'s path')
    else:
        ok = taken == ['request'] and any(CLOSED_SAID in line for line in told)
        name = (f'{label}: pet.py cannot execute scripts/pet_apparmor.sh, says why in pet.log, and asks AppArmor for '
                'her profile by its name instead')
    check(name, ok, f"ways taken: {' '.join(taken) or 'none'}; pet.log: " + ('; '.join(told) or 'no line')[:300])


def label_rows(label, pid, procs, said, plain):
    """Rows on the labels in attr/current: pet.py's own process carries the plain label of her profile for her window
    (the one that names scripts/pet_apparmor.sh; `plain`), or a stack of it on "unconfined" (not `plain`), and
    pet.log says which; every QtWebEngineProcess of her window runs under her profile for it, by its path."""
    mine = own_label(pid) or ''
    told = re.findall(r'^pet: .*AppArmor.*$', said, re.M)
    shown = f'{mine or "unreadable"}; pet.log: ' + ('; '.join(told) or 'no line about AppArmor')[:300]
    if plain:
        check(f"{label}: pet.py's own process carries the plain label of her profile for her window ({NAME} "
              '(unconfined), not a stack), and pet.log says it runs under it', mine == f'{NAME} (unconfined)'
              and any(line.startswith(f'pet: her window runs under her AppArmor profile {NAME} (') for line in told),
              shown)
    else:
        check(f"{label}: pet.py's own process carries a stack of her profile on \"unconfined\", and pet.log says so",
              '//&' in mine and NAME in mine and any(f'but it runs as "{mine}"' in line for line in told), shown)
    qt = sorted({info['apparmor'] or 'unreadable' for info in procs if is_qt_webengine(info)})
    check(f"{label}: every QtWebEngineProcess of her window runs under her profile for it ({QT_NAME} (unconfined), by "
          'its path)', qt == [f'{QT_NAME} (unconfined)'], ', '.join(qt) or 'no QtWebEngineProcess')


def refused_nothing(label, mark, required, pids):
    """AppArmor's lines in the kernel log while her window ran (those after `mark`, by their numbers), as a fact; and
    with `required` a row: none of them says DENIED for her window (a process of hers, `pids`, one of her profiles, or
    Ubuntu's unprivileged_userns, where a user namespace of hers goes without them; another program's line, as the
    runner's own `who` gets, is a fact only). A log that cannot be read fails it: nothing was measured."""
    lines = apparmor_after(mark)
    shown = 'the kernel log could not be read' if lines is None else ' | '.join(
        re.sub(r'^\[[^\]]*\]\s*audit:\s*type=\d+\s*audit\([^)]*\):\s*', '', line) for line in lines)[:500] or 'none'
    fact(f'AppArmor in the kernel log while her window ran ({label})', shown)

    def of_hers(line):
        fields = {name: value.strip('"') for name, value in re.findall(r'(\w+)=("[^"]*"|\S+)', line)}
        profile = fields.get('profile', '')
        return (NAME in profile or profile == 'unprivileged_userns'
                or (fields.get('pid', '').isdigit() and int(fields['pid']) in pids))
    denied = [line for line in lines or [] if 'apparmor="DENIED"' in line]
    others = [line for line in denied if not of_hers(line)]
    if others:
        fact(f"AppArmor refused other programs while her window ran ({label})", ' | '.join(others)[:300])
    if required:
        hers = [line for line in denied if of_hers(line)]
        check(f'{label}: AppArmor refused nothing to her window while it ran (no DENIED line of her processes, her '
              "profiles or unprivileged_userns among that window's audit lines in the kernel log)",
              lines is not None and not hers, ' | '.join(hers)[:300] or shown[:300])


def discovery_row(label, pid):
    """A row: launch.py's process discovery (--stop, --is-running, a new start's cleanup) knows pet.py's process by
    its command line as /proc shows it now (linux_core_script: her folder's pet.py; linux_owned: a core script)."""
    launch = launcher()
    procs = launch.linux_processes()
    mine = next((proc for proc in procs if proc['pid'] == pid), None)
    script = launch.linux_core_script(mine) if mine else None
    owned = launch.linux_owned(procs).get(pid)
    check(f"{label}: launch.py's process discovery (--stop, --is-running, a new start's cleanup) knows pet.py's "
          'process by its command line', script == str(ROOT / 'pet.py') and owned == 'core',
          f"{script or 'no such process'}; {owned or 'not owned'}; exe {mine.get('exe') if mine else '?'}")


def start_for(how, base, label):
    """Open her window `how` (profile_window): returns (its process, the command it was started with, the folder it
    was started in, the environment it was given, who started it, launch.py's row or None)."""
    if how == 'button':
        given = {name: value for name, value in os.environ.items() if name != 'AMIKA_PET_AUDIO'}
        open_window(base, label)
        sent = [str(PY), '-X', 'utf8', str(pw.PET), '--url', base, '--close-with', str(os.getpid())]
        return pw._child, sent, str(ROOT), given, 'the button', None
    OPENED['log'] = log_size()
    since = time.monotonic()
    if how == 'launcher':
        window = launcher().PetWindow(base)
        window.cmd[0] = str(PY)                         # launch.py runs in her brain Python; this script does not
        given = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1', **window.env}
        window.start()
        try:
            must(f'{label}: the row starts pet.py, and her window opens with her page alive in it',
                 window.state == 'starting' and wait_for(lambda: pw.running(NAME + pw.READY), 60), log_tail(lines=6))
        except Stop:
            window.stop()
            raise
        return window.proc, list(window.cmd), window.cwd, given, "launch.py --pet's row", window
    cwd = ROOT if how == 'here' else ROOT.parent        # by hand: from her folder, or from the folder above it
    folder = '' if how == 'here' else ROOT.name + '/'
    sent = [folder + 'envs/brain/bin/python', folder + 'pet.py', '--url', base]
    given = dict(os.environ)
    with open(pw.LOG, 'ab') as handle:                  # her window's lines go to pet.log, as the button's do
        handle.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} by hand, in {cwd}: {' '.join(sent)}\n".encode())
        handle.flush()
        proc = subprocess.Popen(sent, cwd=cwd, env=given, stdin=subprocess.DEVNULL, stdout=handle,
                                stderr=subprocess.STDOUT, start_new_session=True)
    try:
        must(f'{label}: her window opens and her page in it is alive', wait_for(
            lambda: reports('handover', since=since), 60) and wait_for(lambda: pw.running(NAME + pw.READY), 20),
             log_tail(lines=6))
    except Stop:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        raise
    return proc, sent, str(cwd), given, 'this terminal', None


def profile_window(base, label, how, wanted):
    """One window with her AppArmor profiles installed and loaded, opened `how`: 'button' (pet_window.start(), as the
    Desktop pet button), 'here' (envs/brain/bin/python pet.py, by hand from her folder), 'elsewhere' (the same by hand
    from the folder above hers) or 'launcher' (launch.py --pet's PetWindow row). `wanted`: 'path' (pet.py executes
    scripts/pet_apparmor.sh: the plain label of her profile on its own process, AppArmor refusing nothing, both
    layers of Chromium's sandbox), 'request' (pet.py cannot, and asks AppArmor instead: the same rows, as where the
    stricter setting is 0) or 'stack' (that request where it is 1: a stack and the seccomp filter, pet.log telling
    both). In every case her QtWebEngineProcess runs under its own profile, pet.log says what /proc shows, launch.py
    still knows pet.py's process, and her Qt programs got the environment it was started with where /proc shows it."""
    mark = apparmor_mark()
    proc, window = None, None
    try:
        proc, sent, started_in, given, who, window = start_for(how, base, label)
        pid = proc.pid
        if wanted == 'stack':
            procs = seccomp_row(label, pid)
        else:
            procs = renderer_row(f"{label}: her page's renderer runs in Chromium's sandbox with both of its layers",
                                 label, pid)
        said = log_since(OPENED['log'])
        taken = own_process_rows(label, pid, sent, started_in, given, who, said)
        road_row(label, taken, said, 'path' if wanted == 'path' else 'request')
        label_rows(label, pid, procs, said, plain=wanted != 'stack')
        qt_environment_row(label, procs, given)
        reason = kept_sandbox(said, procs)
        check(f'{label}: pet.py kept the sandbox (no line about it in pet.log, none from Qt, no --no-sandbox)',
              not reason, reason or said.strip()[-300:])
        told_truly(label, procs)
        refused_nothing(label, mark, wanted != 'stack', {pid, *(info['pid'] for info in procs)})
        discovery_row(label, pid)
    finally:
        if window is not None:
            window.stop()
            check(f'{label}: stopping the row ends pet.py and every Qt WebEngine process of her window, and nothing '
                  'says her window is open',
                  window.proc.poll() is not None and wait_for(lambda: not pet_processes(), 10) and not pw.running(),
                  pet_processes())
        elif proc is not None:
            close_window(label, proc)
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)


def without_executable_bit(base, setting):
    """scripts/pet_apparmor.sh without its executable bit (a copy that lost it, say): pet.py cannot execute it, says
    so, and asks AppArmor for her profile instead. With kernel.apparmor_restrict_unprivileged_unconfined at 0 (or none
    on this kernel) that request gave the plain label and both layers in linux-check's earlier runs, at 1 a stack and
    the seccomp filter alone: wanted here, and pet.log must tell what it came to as /proc shows it."""
    label = 'scripts/pet_apparmor.sh without its executable bit' + (
        f', apparmor_restrict_unprivileged_unconfined = {setting}' if setting is not None else '')
    mode = stat.S_IMODE(SCRIPT.stat().st_mode)
    SCRIPT.chmod(mode & ~0o111)
    try:
        must(f'{label}: it has no executable bit now', not os.access(SCRIPT, os.X_OK), oct(SCRIPT.stat().st_mode))
        profile_window(base, label, 'button', 'stack' if setting == '1' else 'request')
    finally:
        SCRIPT.chmod(mode)
        check(f'{label}: it has its executable bit again afterwards', os.access(SCRIPT, os.X_OK),
              oct(SCRIPT.stat().st_mode))


PROBE_FOLDER = 'Open [Amika] {2} (copy)'    # a folder name with a space, brackets, braces and parentheses
PROBE_NAME = 'openamika-pet-probe'
PROBE_SCRIPT = '''#!/bin/sh
read -r label < /proc/self/attr/apparmor/current
printf 'script: %s\\n' "$label"
exec "$@"
'''
LABEL_PROBE = r'''
with open('/proc/self/attr/apparmor/current') as handle:
    print('python: ' + handle.read().strip('\0\n '))
''' + USERNS_PROBE


def script_probe(settings, restore):
    """Before her windows, without Qt: the mechanism her window's way under her profile rests on. A shell script in a
    folder named PROBE_FOLDER, under a profile of its own that names it as pet.py --apparmor-profile names her files
    (pet._apparmor_quoted), is executed by this check (unconfined) with her brain Python as its command, at each value
    of kernel.apparmor_restrict_unprivileged_unconfined in `settings` (None: a kernel without it): whether AppArmor
    reads that path, whether the kernel puts the script under its profile by its path, and whether the Python it
    executes in its place keeps the profile (no profile names that Python) and may make a user namespace with a
    capability in it. The profile goes again afterwards, and the setting back to `restore`."""
    base = Path(tempfile.mkdtemp(prefix='pet-probe-', dir=ROOT.parent))
    script, profile = base / PROBE_FOLDER / 'probe.sh', base / 'profile'
    loaded = None
    try:
        script.parent.mkdir()
        script.write_text(PROBE_SCRIPT, 'utf-8')
        script.chmod(0o755)
        profile.write_text('abi <abi/4.0>,\ninclude <tunables/global>\n\n'
                           f'profile {PROBE_NAME} {petpy._apparmor_quoted(os.path.realpath(script))} '
                           'flags=(unconfined) {\n  userns,\n}\n', 'utf-8')
        loaded = run('sudo', '-n', 'apparmor_parser', '-r', profile, timeout=120)
        fact("the probe's profile", next(line for line in profile.read_text('utf-8').splitlines()
                                         if line.startswith('profile ')))
        if not check(f'probe: AppArmor loads a profile that names a script in a folder named "{PROBE_FOLDER}" '
                     '(quoted as pet.py --apparmor-profile quotes her paths)', loaded.returncode == 0,
                     (loaded.stdout + loaded.stderr).strip()[-300:]):
            return
        plain = f'{PROBE_NAME} (unconfined)'
        for setting in settings:
            suffix = f' (apparmor_restrict_unprivileged_unconfined = {setting})' if setting is not None else ''
            if setting is not None and not check(f'probe{suffix}: the setting is {setting} now',
                                                 sysctl('kernel.apparmor_restrict_unprivileged_unconfined', setting)):
                continue
            try:
                done = run(script, PY, '-I', '-c', LABEL_PROBE, timeout=60)
            except OSError as error:                    # the kernel would not execute it (a noexec mount, say)
                done = subprocess.CompletedProcess([], 126, '', f'{type(error).__name__}: {error}')
            lines = done.stdout.strip().splitlines()
            said = dict(line.split(': ', 1) for line in lines if line.startswith(('script: ', 'python: ')))
            shown = ' | '.join(lines) or (done.stderr.strip()[-200:] or f'exit code {done.returncode}')
            check(f'probe{suffix}: the kernel puts a shell script under the profile that names its path when an '
                  f'unconfined program executes it ({plain})', said.get('script') == plain, shown)
            check(f'probe{suffix}: the Python that script executes in its place keeps the profile (no profile names '
                  'that Python) and makes a user namespace with a capability in it',
                  said.get('python') == plain and lines[-1:] == ['made'], shown)
    finally:
        if loaded is not None:
            run('sudo', '-n', 'apparmor_parser', '-R', profile, timeout=120)
        if restore is not None:
            sysctl('kernel.apparmor_restrict_unprivileged_unconfined', restore)
        shutil.rmtree(base, ignore_errors=True)


def attempt(label, part):
    """Run one window's part; a row that it depends on stops only that part (pet.log's end is kept as a fact)."""
    try:
        part()
    except Stop:
        fact(f'pet.log ({label})', log_tail(lines=12))
    finally:
        if pw.running():
            pw.close()


def stock_ubuntu(base, value_before):
    """Ubuntu 23.10+'s default kernel.apparmor_restrict_unprivileged_userns = 1: first whether it is in force on this
    kernel at all (userns_probe at 0 and at 1); without her profile her window opens with Chromium's seccomp filter,
    and pet.log says what is missing and how to get it; the probe of a script under a profile of its own, at the
    runner's own kernel.apparmor_restrict_unprivileged_unconfined first and then at the other value, 0 or 1
    (script_probe); with the AppArmor profiles
    installed the way README "On Linux" says, at the runner's own value and at 1, pet.py executes
    scripts/pet_apparmor.sh and runs under its profile (not a stack), its QtWebEngineProcess under its own, and her
    renderer has both layers again (profile_window): from the button, by hand from her folder and from the one above
    it, and from launch.py --pet's row; then scripts/pet_apparmor.sh without its executable bit, at 0 and at 1."""
    if value_before is None:
        fact('kernel.apparmor_restrict_unprivileged_userns', 'not on this kernel: the stock-Ubuntu part did not run')
        return
    run('sudo', '-n', 'sysctl', '-w', 'kernel.apparmor_restrict_unprivileged_userns=1')
    label = 'stock Ubuntu userns setting'
    unconfined_before = UNCONFINED_KNOB.read_text().strip() if UNCONFINED_KNOB.exists() else None
    try:
        check('the runner now has Ubuntu\'s default (apparmor_restrict_unprivileged_userns = 1)',
              KNOB.read_text().strip() == '1')
        USERNS['1'] = userns_probe()
        check("Ubuntu's restriction is in force on this kernel: at 1 an unconfined program's own user namespace gives "
              'it no capability (a network namespace in it is refused), at 0 it did',
              USERNS.get('0') == 'made' and USERNS['1'] != 'made', f"0: {USERNS.get('0')}; 1: {USERNS['1']}")
        try:
            without_profile_at_1(base, label)
        except Stop:
            fact('pet.log with the stock setting', log_tail(lines=12))
            pw.close()
        fact('kernel.apparmor_restrict_unprivileged_unconfined on the runner',
             unconfined_before or 'not on this kernel')
        script_probe((unconfined_before, '1' if unconfined_before == '0' else '0') if unconfined_before is not None
                     else (None,), unconfined_before)

        label = 'stock Ubuntu with her AppArmor profile'
        made = run('bash', '-c', f'set -o pipefail; "{PY}" pet.py --apparmor-profile | sudo -n tee {PROFILE_FILE} '
                   f'>/dev/null && sudo -n apparmor_parser -r {PROFILE_FILE}', cwd=ROOT, timeout=120)
        try:
            (OUT / 'apparmor-profile.txt').write_text(PROFILE_FILE.read_text('utf-8'), 'utf-8')
        except OSError:
            pass
        must(f"{label}: README's two lines install and load it (pet.py --apparmor-profile, apparmor_parser -r)",
             made.returncode == 0, (made.stdout + made.stderr).strip()[-300:])
        loaded = apparmor_loaded()
        fact('AppArmor profiles about user namespaces or Qt WebEngine, with hers loaded',
             'unreadable' if loaded is None else ', '.join(loaded) or 'none')
        names = set() if loaded is None else {line.split(' (')[0] for line in loaded}
        check(f'{label}: AppArmor has loaded both of her profiles ({NAME} for scripts/pet_apparmor.sh, {QT_NAME} for '
              'her QtWebEngineProcess)', {NAME, QT_NAME} <= names,
              'unreadable' if loaded is None else ', '.join(loaded))
        # Ubuntu's second setting keeps an unconfined program from moving itself under a profile (a request for one
        # becomes a stack): pet.py executes scripts/pet_apparmor.sh instead, at the runner's own value and at 1 alike
        attempt(label, lambda: profile_window(base, label, 'button', 'path'))
        stricter = ''
        if unconfined_before is not None:
            label = 'her AppArmor profile, with apparmor_restrict_unprivileged_unconfined = 1'
            if check(f'{label}: the setting is 1 now', sysctl('kernel.apparmor_restrict_unprivileged_unconfined', 1)):
                stricter = ', apparmor_restrict_unprivileged_unconfined = 1'
                attempt(label, lambda: profile_window(base, label, 'button', 'path'))
        for how, started in (('here', 'started by hand from her folder (envs/brain/bin/python pet.py)'),
                             ('elsewhere', f'started by hand from the folder above hers ({ROOT.name}/envs/brain/bin/'
                                           f'python {ROOT.name}/pet.py)'),
                             ('launcher', "started by launch.py --pet's row")):
            label = f'her AppArmor profile, her window {started}{stricter}'
            attempt(label, lambda how=how, label=label: profile_window(base, label, how, 'path'))
        # without the script's executable bit pet.py takes the request instead: at 0 (or a kernel without the setting)
        # and at 1
        for setting in ('0', '1') if unconfined_before is not None else (None,):
            if setting is not None and not check(f'scripts/pet_apparmor.sh without its executable bit: '
                                                  f'apparmor_restrict_unprivileged_unconfined is {setting} now',
                                                  sysctl('kernel.apparmor_restrict_unprivileged_unconfined', setting)):
                continue
            attempt(f'scripts/pet_apparmor.sh without its executable bit ({setting})',
                    lambda setting=setting: without_executable_bit(base, setting))
    except Stop:
        fact('pet.log with the stock setting and her profile', log_tail(lines=12))
        pw.close()
    finally:
        if unconfined_before is not None:
            sysctl('kernel.apparmor_restrict_unprivileged_unconfined', unconfined_before)
        run('sudo', '-n', 'sysctl', '-w', f'kernel.apparmor_restrict_unprivileged_userns={value_before}')
        if PROFILE_FILE.exists():
            run('sudo', '-n', 'apparmor_parser', '-R', PROFILE_FILE)
            run('sudo', '-n', 'rm', '-f', PROFILE_FILE)


def no_user_namespaces(base, value_before):
    """A kernel that lets no unprivileged program make user namespaces (user.max_user_namespaces = 0, with Ubuntu's
    AppArmor setting at 0 so that the kernel's limit alone decides; both restored afterwards, also when a row stops
    the part): her window opens at its first start with Chromium's seccomp filter, and pet.log says why the namespace
    layer is missing."""
    if not MAX_USERNS.exists():
        fact('user.max_user_namespaces', 'not on this kernel: that part did not run')
        return
    before, label = MAX_USERNS.read_text().strip(), 'no user namespaces at all'
    try:
        if value_before is not None:
            sysctl('kernel.apparmor_restrict_unprivileged_userns', 0)
        must(f'{label}: the runner now has user.max_user_namespaces = 0', sysctl('user.max_user_namespaces', 0),
             MAX_USERNS.read_text().strip())
        probed = userns_probe()
        check(f'{label}: an unconfined program cannot make one', probed != 'made', probed)
        open_window(base, label)
        procs = seccomp_row(label, pw._child.pid)
        first_start(label, log_since(OPENED['log']))
        seen, line = told_truly(label, procs)
        check(f'{label}: pet.log names the kernel setting that refuses them (user.max_user_namespaces = 0)',
              seen != 'seccomp' or 'user.max_user_namespaces = 0' in line, line or 'no line')
        close_window(label)
    except Stop:
        fact('pet.log without user namespaces', log_tail(lines=12))
        pw.close()
    finally:
        restored = sysctl('user.max_user_namespaces', before)
        if value_before is not None:
            sysctl('kernel.apparmor_restrict_unprivileged_userns', value_before)
        check(f'{label}: user.max_user_namespaces is back at {before}', restored, MAX_USERNS.read_text().strip())


# A stand-in for her brain Python that plays Chromium stopping at its start for want of a sandbox it can use: for
# pet.py without QTWEBENGINE_DISABLE_SANDBOX it prints Chromium's line (as Qt WebEngine's build writes it) and ends as
# a fatal error ends a process; everything else, and pet.py with the variable, runs in her real brain Python.
STAND_IN = '''#!/bin/bash
for arg in "$@"; do
  if [ "$arg" = {pet} ] && [ -z "${{QTWEBENGINE_DISABLE_SANDBOX:-}}" ]; then
    printf '%s\\n' {line} >&2
    exit 133
  fi
done
exec {python} "$@"
'''
CHROMIUM_STOPS = ('[4242:4242:1213/083720.000000:FATAL:../../../qtwebengine/src/3rdparty/chromium/content/browser/'
                  'zygote_host/zygote_host_impl_linux.cc:128] No usable sandbox! If you are running on Ubuntu 23.10+ '
                  'or another Linux distro that has disabled unprivileged user namespaces with AppArmor, see '
                  'https://chromium.googlesource.com/chromium/src/+/main/docs/security/'
                  'apparmor-userns-restrictions.md.')


def sandbox_retry(base):
    """Chromium stopping her window at its start (the stand-in above): pet_window.start(), as the Use page's button
    does, and launch.py --pet's row start her once more without the sandbox, and pet.log says so, then why."""
    import shlex
    import tempfile
    folder = Path(tempfile.mkdtemp(prefix='pet-stand-in-'))
    stand_in = folder / 'python'
    stand_in.write_text(STAND_IN.format(pet=shlex.quote(str(pw.PET)), line=shlex.quote(CHROMIUM_STOPS),
                                        python=shlex.quote(str(PY))), 'utf-8')
    stand_in.chmod(0o755)
    label = 'Chromium stops her window at its start (a stand-in prints its "No usable sandbox!" and ends)'
    OPENED['log'] = log_size()
    since = time.monotonic()
    answer = pw.start(base, python=stand_in)
    said = log_since(OPENED['log'])
    order = [said.find(CHROMIUM_STOPS), said.find(FALLBACK), said.find("again without Chromium's sandbox")]
    must(f'{label}: pet_window.start() still opens her window, at its second start', answer.get('ok')
         and not answer.get('already') and wait_for(lambda: reports('handover', since=since), 60),
         f'{answer} | pet.log: {said.strip()[-400:]}')
    check(f"{label}: pet.log has Chromium's line, then says her window runs without that sandbox this time and why, "
          'then the second start', -1 not in order and order == sorted(order), f'at {order}')
    procs = record_processes(label, pw._child.pid)
    said = log_since(OPENED['log'])
    check(f'{label}: the second start runs without the sandbox, as said: Qt\'s "{QT_NO_SANDBOX}", --no-sandbox in her '
          "window's processes and no seccomp filter in any", QT_NO_SANDBOX in said
          and any(p['no_sandbox_switch'] for p in procs) and not any(p['seccomp'] == '2' for p in procs),
          f'Qt\'s line: {"yes" if QT_NO_SANDBOX in said else "no"}; ' + '; '.join(brief(info) for info in procs))
    told_truly(label, procs)
    close_window(label)

    spec = importlib.util.spec_from_file_location('openamika_launch_retry', ROOT / 'launch.py')
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    window = launch.PetWindow(base)
    window.cmd[0] = str(stand_in)
    label = "launch.py --pet, when Chromium stops her window at its start"
    OPENED['log'] = log_size()
    window.start()
    try:
        def opened():
            window.poll()
            return pw.running(NAME + pw.READY)
        must(f'{label}: its row starts her once more without the sandbox, and she opens',
             wait_for(opened, 60) and window.sandbox_retried, f'{window.state} {window.detail} | {log_tail(lines=6)}')
        window.poll()
        said = log_since(OPENED['log'])
        check(f'{label}: the row is up, and pet.log has Chromium\'s line, then the row\'s "{FALLBACK[:40]}…"',
              window.state == 'up' and -1 < said.find(CHROMIUM_STOPS) < said.find(launch.PET_SANDBOX_RETRY),
              f'{window.state}; Chromium\'s line at {said.find(CHROMIUM_STOPS)}, the row\'s at '
              f'{said.find(launch.PET_SANDBOX_RETRY)}')
        window.stop()
        check(f'{label}: stopping her ends every Qt WebEngine process of her window', wait_for(
            lambda: not pet_processes(), 10), pet_processes())
    finally:
        if window.proc is not None and window.proc.poll() is None:
            window.stop()


BACKDROP = r'''
import sys
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QWidget
app = QApplication(sys.argv)
w = QWidget()
w.setWindowTitle("Backdrop")
palette = w.palette()
palette.setColor(QPalette.ColorRole.Window, QColor("#00ff00"))
w.setPalette(palette)
w.setAutoFillBackground(True)
w.setGeometry(0, 0, 1280, 800)
w.show()
app.exec()
'''

NOT_SHOWN = """### Not tested here

- A real desktop's compositor and window manager (GNOME, KDE Plasma, Xfce): here openbox and picom on Xvfb.
- Wayland: none of this ran under a Wayland compositor. On GNOME's and KDE Plasma's Wayland session pet.py runs her
  window through XWayland (QT_QPA_PLATFORM=xcb;wayland) and elsewhere natively, where dragging her asks the
  compositor (xdg_toplevel.move); none of that was seen.
- Her real Use page: its install polling and its drag listener ran in the browser tests with stand-ins
  (tests/browser), not in this window, which showed a stub page that calls the same bridge.
- Her real gateway (speech/api.py): a stub answered her window. The gateway's guard decided on the requests her window
  sent only as they were replayed through it afterwards, not in front of a live socket; her real page's own requests
  (its Socket.IO, its many reads under /api/) were not among them.
- A microphone: Chromium's fake capture device answered; no real device, PipeWire or PulseAudio was involved, and
  no audio hand-over by device name.
- A slow line: the install ran at the runner's speed, so how the page fares over half an hour was not seen.
- GPU drivers: Mesa's software renderer (llvmpipe, LIBGL_ALWAYS_SOFTWARE=1); no NVIDIA, AMD or Intel driver.
- How she looks: her Live2D model, her voice and her real page need her whole stack; the window showed a stub page
  (transparent, a magenta square).
- Other distributions and their libraries: only GitHub's Ubuntu runner images (24.04 and 26.04, a job each), which
  have more installed than a fresh desktop; the ldd row says what Qt6 WebEngine still needed here. On Arch Linux, Manjaro, NixOS, RHEL and
  Pop!_OS pywebview adds --no-sandbox itself (its qt.py); that was not run.
- Chromium really stopping her window for want of a sandbox: no window here did; the start again without it ran
  after a stand-in for her Python that prints Chromium's line and ends.
- A real desktop's AppArmor: GitHub's runner kernel and its loaded profiles, with the knobs set by this check.
- Her folder mounted noexec: pet.py cannot execute scripts/pet_apparmor.sh there either and asks AppArmor instead,
  as it did here without the script's executable bit; that case itself did not run. Nor did her window with a brain
  Python from elsewhere (settings.json), which takes the same way through the script.
- Her own folder with a space or brackets in its name under her profiles: the probe's script ran in such a folder,
  her window in /home/runner/work/OpenAmika/OpenAmika.
- Two OpenAmika folders on one system: README "On Linux" puts the profiles of each in the same file
  (/etc/apparmor.d/openamika-pet), so the second install replaces the first one's file.
"""


def write_summary():
    failed = [name for name, ok, _ in ROWS if not ok]
    lines = [f"## Desktop pet ({SYSTEM}, GitHub's runner, Xvfb, openbox, picom, no GPU)", '',
             f'{len(ROWS) - len(failed)} of {len(ROWS)} checks passed.', '', '| check | result | detail |',
             '|---|---|---|']
    for name, ok, detail in ROWS:
        lines.append(f'| {name} | {"pass" if ok else "**FAIL**"} | {detail.replace("|", "/")[:300]} |')
    lines += ['', '| fact | value |', '|---|---|']
    lines += [f'| {name} | {value.replace("|", "/")[:500]} |' for name, value in FACTS]
    lines += ['', NOT_SHOWN]
    (OUT / 'summary.md').write_text('\n'.join(lines), 'utf-8')
    return failed


def main():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Page)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_address[1]}'
    fact('her stub page', base + '/use?pet=1')
    fact('the headers the stub adds to every page, as the gateway does (speech/local_guard.py FRAME_HEADERS)',
         '; '.join(f'{name}: {value}' for name, value in PAGE_HEADERS))
    fact('DISPLAY, XDG_RUNTIME_DIR', f'{os.environ.get("DISPLAY")}, {os.environ.get("XDG_RUNTIME_DIR")}')
    fact('QTWEBENGINE_CHROMIUM_FLAGS', os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS'))
    fact('LANG, LC_ALL, LC_CTYPE for her windows (Python coerces a C locale to LC_CTYPE=C.UTF-8 itself)',
         ', '.join(f'{name}={os.environ.get(name)!r}' for name in ('LANG', 'LC_ALL', 'LC_CTYPE')))
    # Qt WebEngine lists the switches it starts Chromium with (pet.log): her windows' sandbox and media switches
    os.environ['QT_LOGGING_RULES'] = ';'.join(filter(None, (os.environ.get('QT_LOGGING_RULES'), QT_LOGGING_RULES)))
    fact('QT_LOGGING_RULES for her windows', os.environ['QT_LOGGING_RULES'])
    started = kernel_clock()
    fact('system', f'{SYSTEM}; the check runs on Python {sys.version.split()[0]}')
    fact('kernel', f'{os.uname().release} {os.uname().version}')
    enabled = Path('/sys/module/apparmor/parameters/enabled')
    fact('AppArmor enabled (/sys/module/apparmor/parameters/enabled)',
         enabled.read_text().strip() if enabled.exists() else 'no such file')
    value_before = KNOB.read_text().strip() if KNOB.exists() else None
    fact('kernel.apparmor_restrict_unprivileged_userns on the runner', value_before)
    for knob in (Path('/proc/sys/kernel/unprivileged_userns_clone'), Path('/proc/sys/user/max_user_namespaces')):
        fact(f'{knob.parent.name}.{knob.name}', knob.read_text().strip() if knob.exists() else 'not on this kernel')
    loaded = apparmor_loaded()
    fact('AppArmor profiles about user namespaces or Qt WebEngine, loaded at the start',
         'unreadable' if loaded is None else ', '.join(loaded) or 'none')
    if value_before not in (None, '0'):
        run('sudo', '-n', 'sysctl', '-w', 'kernel.apparmor_restrict_unprivileged_userns=0')
    USERNS['0'] = userns_probe()
    fact("an unconfined program's own user namespace with the knob at 0", USERNS['0'])
    parts = [('install', install), ('unit tests', unit_tests), ('window', lambda: the_window(base))]
    for label, part in parts:
        try:
            part()
        except Stop as stop:
            check(f'{label}: the rest of this part did not run', False, f'stopped at: {stop}')
            if label == 'install':
                break
        except Exception as error:                          # a bug of the check itself: say so and go on
            check(f'{label}: the check itself failed', False, f'{type(error).__name__}: {error}')
        finally:
            if pw.running():
                pw.close()
    else:
        for label, part in (('no XDG_RUNTIME_DIR', lambda: without_runtime_dir(base)),
                            ('launch.py --pet', lambda: launcher_window(base)),
                            ('Chromium stops at its start', lambda: sandbox_retry(base)),
                            ('stock Ubuntu', lambda: stock_ubuntu(base, value_before)),
                            ('no user namespaces', lambda: no_user_namespaces(base, value_before))):
            try:
                part()
            except Stop as stop:
                check(f'{label}: the rest of this part did not run', False, f'stopped at: {stop}')
            except Exception as error:
                check(f'{label}: the check itself failed', False, f'{type(error).__name__}: {error}')
            finally:
                if pw.running():
                    pw.close()
    if value_before is not None:
        run('sudo', '-n', 'sysctl', '-w', f'kernel.apparmor_restrict_unprivileged_userns={value_before}')
    events = apparmor_events(started)
    fact("AppArmor in the kernel log while the check ran (apparmor-audit.txt)",
         'the kernel log could not be read' if events is None else events)
    for name in ('pet.log', 'pet-install.log'):
        try:
            (OUT / name).write_bytes((ROOT / 'logs' / name).read_bytes())
        except OSError:
            pass
    failed = write_summary()
    print(f'{len(ROWS) - len(failed)} of {len(ROWS)} checks passed', flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
