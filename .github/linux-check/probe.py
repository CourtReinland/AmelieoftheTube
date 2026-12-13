"""linux-check's eyes (.github/workflows/linux-check.yml, stack.sh): reads what her launcher left on a real Linux machine
(logs/instance.json, logs/preflight.json, logs/launcher.log, /proc, the backup zip) and says in one line each what it
found. Standard library only; run with her brain python. Every command exits 0 when what it checks holds, 1 when it
does not, and prints why either way.

    probe.py settings <folder>                         settings.json as the setup writes it on Linux, and her ports
    probe.py preflight <preflight.json> check|run <voice mode>
    probe.py port-row <preflight.json> <row> <pid>     that row names the program holding the port
    probe.py hold <port> <ready file>                  listen on 127.0.0.1:<port> until stopped
    probe.py wait-log <launcher.log> <pid> <seconds>   until that launcher's start is done (it logs where her page is)
    probe.py instance <folder> <launcher pid> <name>…  logs/instance.json against /proc
    probe.py pids <folder>                             the pids logs/instance.json records, one line
    probe.py gone <seconds> <pid>…                     until none of them runs
    probe.py pgid <pid>
    probe.py leftovers <folder>                        no process runs from that folder
    probe.py listening <port>…                         none of them is listened on
    probe.py json <file> <key>=<value>…                a JSON answer has those values (a.b for nested keys)
    probe.py has <file> <key> <item>                   a JSON answer's list at that key holds that item
    probe.py absent <preflight.json> <row>             the pre-flight report has no row of that name
    probe.py mode <file> <octal>                       that file's permission bits (600: her user only)
    probe.py embedding <file> <dims>                   the embedder's answer: one vector of that many finite numbers
    probe.py assets <page.html>…                       every /ui/ script and stylesheet the pages load, and a font
    probe.py wav <file>                                one second of quiet, 16 kHz mono
    probe.py asr <answer.json> <file name> <seconds>   speech recognition answered for that file and that much audio
    probe.py set-json <file> <key> <value>             her own change to a tracked file
    probe.py backup <zip> <folder>                     the update's backup: private, and what it must hold
    probe.py terminal <console> <pid file> <command>…  the command in a terminal of its own (see terminal())
    probe.py tty <pid>                                 that process leads a session with its own terminal
    probe.py dashboard <console> <seconds>             until her dashboard has drawn in that terminal
    probe.py versions <folder> <x.y> <python>…         each of her interpreters is Python x.y
    probe.py base <python> <uv|apt> <uv>               that interpreter's Python is uv's, or the system's (/usr)
    probe.py scrub <folder>                            every file (a zip's members too) holding HF_TOKEN goes
    probe.py scripts-python <folder> <expected> <start trace> <stop trace> <update trace>
                                                       the Python the start, stop and update scripts ran with
    probe.py wait-up <launcher.log> <pid> <name> <s>   until that launcher says the part is up
    probe.py licensed <preflight.json>                 her voice, Live2D model and paper doll rows are OK
    probe.py stage <gateway url>                       her pages' stage finds her Live2D model and the paper doll
    probe.py wav-info <file> <min seconds>             a WAV of speech: its length, size and loudness
    probe.py said <answer.json> <wav>                  /api/tts_say's answer: one WAV of her saying the line
    probe.py heard <answer.json> <file name> <line>    speech recognition heard most words of that line
    probe.py outgoing <folder> <upload folder> <MB>    what may be uploaded, copied: nothing of hers (see outgoing)
"""
import base64
import json
import math
import os
import re
import shlex
import socket
import stat
import sys
import time
import wave
import zipfile
from array import array
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

PROC = Path('/proc')
CORES = ('embedder', 'brain', 'speech', 'messengers')


def say(text):
    try:
        print(text, flush=True)
    except UnicodeEncodeError:                          # a console that cannot show what she heard (그.) still gets it
        print(text.encode('ascii', 'backslashreplace').decode('ascii'), flush=True)


def stat_of(pid):
    """(state, ppid, pgid, sid, start) of a process, or None (gone)."""
    try:
        _, _, fields = (PROC / str(pid) / 'stat').read_bytes().rpartition(b') ')
        f = fields.split()
        return f[0].decode(), int(f[1]), int(f[2]), int(f[3]), int(f[19])
    except (OSError, ValueError, IndexError):
        return None


def running(pid):
    st = stat_of(pid)
    return st is not None and st[0] != 'Z'


def load(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


# ── settings.json ─────────────────────────────────────────────────────────────────────────
def settings(folder):
    cfg = load(Path(folder) / 'settings.json')
    want = {
        'brain_python': 'envs/brain/bin/python', 'speech_python': 'envs/speech/bin/python',
        'embedder.python': 'envs/embed/bin/python', 'speech_device': 'cpu', 'embedder.device': 'cpu',
        'vision.enabled': False, 'services.tts.command.0': 'vendor/tts-engine/.venv/bin/python',
        'services.tts.cwd': 'vendor/tts-engine',
    }
    bad = []
    for key, value in want.items():
        got = dig(cfg, key)
        if got != value:
            bad.append(f'{key} is {got!r}, not {value!r}')
    for key in ('brain_python', 'speech_python', 'embedder.python'):
        path = Path(folder) / str(dig(cfg, key))
        if not (path.is_symlink() or path.is_file()) or not os.access(path, os.X_OK):
            bad.append(f'{key}: {path} does not run')
    ports = {'brain': cfg.get('brain_port'), 'chat': cfg.get('chat_port'), 'messengers': cfg.get('messengers_port', 5215),
             'embedder': dig(cfg, 'embedder.port'), 'tts': urlsplit(str(cfg.get('tts_url') or '')).port or 8002}
    if bad:
        say('settings.json: ' + '; '.join(bad))
        return 1
    say('settings.json: relative POSIX interpreter paths (the venv links as written), CPU, eyes off')
    say('PORTS ' + ' '.join(f'{k}={v}' for k, v in ports.items()))
    return 0


def dig(data, dotted):
    for part in dotted.split('.'):
        if isinstance(data, list) and part.isdigit():
            data = data[int(part)] if int(part) < len(data) else None
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
    return data


# ── the pre-flight report ──────────────────────────────────────────────────────────────────
MUST_BE_OK = ('brain python', 'speech python', 'embedder python', 'required files', 'her clock')
MUST_BE_OK_CHECK = MUST_BE_OK + ('brain_python imports', 'speech_python imports', 'embedder check', 'brain port',
                                 'web/speech port', 'embedder port', 'messengers port')
# what cannot be had on a runner without her license (her voice, her Live2D model and the paper doll: one license),
# and her voice server's row, which without her voice says so
LICENSED = ('her voice', 'Live2D model', 'paper doll', 'TTS (voice)')


def preflight(path, mode, voice):
    report = load(path)
    checks = {c['name']: c for c in report.get('checks', [])}
    must = MUST_BE_OK_CHECK if mode == 'check' else MUST_BE_OK
    allowed = LICENSED if voice != 'full' else ()
    failed = []
    for name in must:
        c = checks.get(name)
        if c is None or c['level'] != 'ok':
            failed.append(f"{name}: {c['level'] + ' ' + c['detail'] if c else 'no such row'}")
    for c in checks.values():
        name, level = c['name'], c['level']
        if name.endswith(' start') and name[:-len(' start')] in CORES:
            failed.append(f"{name}: {level} {c['detail']}")          # a core part that did not come up says why here
        elif level == 'err' and name not in must and name not in allowed:
            failed.append(f'{name}: err {c["detail"]}')
    for c in checks.values():
        if c['level'] != 'ok':
            say(f"  [{c['level']}] {c['name']}: {c['detail']}")
    summary = report.get('summary') or {}
    say(f"pre-flight ({mode}): {summary.get('ok', '?')} ok, {summary.get('warn', '?')} warning(s), "
        f"{summary.get('err', '?')} problem(s)")
    if failed:
        say('NOT AS EXPECTED: ' + ' | '.join(failed))
        return 1
    return 0


def port_row(path, row, pid):
    c = next((c for c in load(path).get('checks', []) if c['name'] == row), None)
    say(f'{row}: {c and c["level"]} {c and c["detail"]}')
    return 0 if c and c['level'] == 'err' and f'in use by pid {pid} ' in c['detail'] else 1


def absent(path, row):
    """A row the report must not have: launch.py --check with Discord on warns in "speech_python discord.py" when
    envs/speech has no discord.py."""
    c = next((c for c in load(path).get('checks', []) if c['name'] == row), None)
    if c is not None:
        say(f'NOT AS EXPECTED: [{c["level"]}] {row}: {c["detail"]}')
        return 1
    say(f'no "{row}" row')
    return 0


def hold(port, ready):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', int(port)))
        sock.listen()
        Path(ready).write_text(str(os.getpid()), 'ascii')
        while True:
            time.sleep(1)


# ── the launcher's log and its record ────────────────────────────────────────────────────────
def wait_log(log, pid, seconds):
    """Her launcher logs "no graphical session: open <her page> in your browser" (no display here) once its start is
    done and her page answers. Fails at once when it ends, or when a core part fails to start."""
    deadline = time.monotonic() + float(seconds)
    mine = f'[{pid}] '
    broken = re.compile(r'\] (embedder|brain|speech|messengers): (could not start|exited with code|no answer after)')
    seen = 0
    while time.monotonic() < deadline:
        try:
            lines = Path(log).read_text('utf-8', errors='replace').splitlines()
        except OSError:
            lines = []
        for line in lines[seen:]:
            if mine not in line:
                continue
            say('  ' + line)
            if 'no graphical session: open ' in line:
                return 0
            if broken.search(line):
                say(f'launcher {pid}: a core part did not come up')
                return 1
        seen = len(lines)
        if not running(int(pid)):
            say(f'launcher {pid} ended before her page answered')
            return 1
        time.sleep(1)
    say(f'launcher {pid}: her page did not answer within {seconds} s')
    return 1


def instance(folder, launcher, names):
    path = Path(folder) / 'logs' / 'instance.json'
    record = load(path)
    boot = (PROC / 'sys/kernel/random/boot_id').read_text('ascii').strip()
    bad = []
    if record.get('launcher_pid') != int(launcher):
        bad.append(f"launcher_pid {record.get('launcher_pid')} is not {launcher}")
    if record.get('boot_id') != boot:
        bad.append(f"boot_id {record.get('boot_id')} is not this boot's {boot}")
    rows = record.get('processes') or []
    for row in rows:
        st = stat_of(row.get('pid'))
        what = f"{row.get('name')} (pid {row.get('pid')})"
        if st is None or st[0] == 'Z':
            bad.append(f'{what} is not running')
            continue
        state, ppid, pgid, sid, start = st
        if row.get('start') != start:
            bad.append(f"{what}: recorded start {row.get('start')}, /proc says {start}")
        if ppid != int(launcher):
            bad.append(f'{what}: its parent is {ppid}, not the launcher')
        if not pgid == sid == row['pid']:
            bad.append(f'{what}: not the leader of its own session (pgid {pgid}, sid {sid})')
        say(f"  {row.get('name'):<11} pid {row['pid']:<7} start {start:<10} session leader, child of {launcher}: "
            f"{row.get('cmd', '')[:120]}")
    missing = [n for n in names if n not in {r.get('name') for r in rows}]
    if missing:
        bad.append('not recorded: ' + ', '.join(missing))
    if stat.S_IMODE(path.stat().st_mode) & 0o002:
        bad.append('logs/instance.json is writable by everyone')
    if bad:
        say('logs/instance.json: ' + '; '.join(bad))
        return 1
    say(f'logs/instance.json: launcher {launcher}, this boot, {len(rows)} processes, each with its start time')
    return 0


def pids(folder):
    record = load(Path(folder) / 'logs' / 'instance.json')
    say(' '.join(str(r['pid']) for r in record.get('processes') or [] if isinstance(r.get('pid'), int)))
    return 0


def gone(seconds, *pids_):
    deadline = time.monotonic() + float(seconds)
    while time.monotonic() < deadline:
        left = [p for p in pids_ if running(int(p))]
        if not left:
            say('gone: ' + (' '.join(pids_) or 'nothing to wait for'))
            return 0
        time.sleep(0.5)
    say('still running: ' + ' '.join(left))
    return 1


def pgid(pid):
    st = stat_of(pid)
    say(str(st[2] if st else ''))
    return 0 if st else 1


def leftovers(folder):
    """Processes of this user that run from her folder: its path on their command line, or their folder in it."""
    root = str(Path(folder).resolve())
    me = {os.getpid(), os.getppid()}
    found = []
    for path in PROC.iterdir():
        if not path.name.isdecimal() or int(path.name) in me or not running(int(path.name)):
            continue
        try:
            cmd = (path / 'cmdline').read_bytes().replace(b'\0', b' ').decode('utf-8', 'replace').strip()
        except OSError:
            continue
        try:
            cwd = os.readlink(path / 'cwd')
        except OSError:
            cwd = ''
        if root in cmd or cwd == root or cwd.startswith(root + '/'):
            found.append(f'{path.name}: {cmd[:160]} (in {cwd})')
    if found:
        say('still running from her folder:\n  ' + '\n  '.join(found))
        return 1
    say(f'nothing runs from {root}')
    return 0


def listening(*ports):
    wanted = {int(p) for p in ports}
    held = set()
    for table in ('tcp', 'tcp6'):
        try:
            lines = (PROC / 'net' / table).read_text('ascii').splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) > 3 and fields[3] == '0A':
                held.add(int(fields[1].rsplit(':', 1)[1], 16))
    still = sorted(wanted & held)
    say('still listened on: ' + ' '.join(map(str, still)) if still else 'free: ' + ' '.join(map(str, sorted(wanted))))
    return 1 if still else 0


# ── answers, pages, files ─────────────────────────────────────────────────────────────────────
def json_has(path, *pairs):
    data = load(path)
    bad = []
    for pair in pairs:
        key, _, want = pair.partition('=')
        got = dig(data, key)
        if str(got).lower() != want.lower():
            bad.append(f'{key} is {got!r}, not {want}')
    text = json.dumps(data, ensure_ascii=False)
    say(f'{Path(path).name}: ' + (text if len(text) < 400 else text[:400] + '…'))
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


def has(path, key, item):
    """A list in a JSON answer holds an item: her brain's health lists "origin" in its features (the messengers
    service opens a channel to everyone only with a brain that keeps audiences apart)."""
    got = dig(load(path), key)
    say(f'{Path(path).name}: {key} is {json.dumps(got, ensure_ascii=False)}')
    if not isinstance(got, list) or item not in got:
        say(f'NOT AS EXPECTED: {key} does not hold {item!r}')
        return 1
    return 0


def mode(path, want):
    """A file's permission bits: config/messengers.json, which holds the bots' tokens, is 600 (her user only)."""
    got = stat.S_IMODE(Path(path).stat().st_mode)
    say(f'{Path(path).name}: mode {got:o}')
    if got != int(want, 8):
        say(f'NOT AS EXPECTED: mode {got:o}, not {want}')
        return 1
    return 0


def embedding(path, dims):
    """The vector itself, not only the number the server reports: one text was sent, so one vector of dims finite
    numbers, not all zero."""
    data, dims = load(path), int(dims)
    vectors = data.get('embeddings') if isinstance(data, dict) else None
    bad = []
    if data.get('dims') != dims:
        bad.append(f"dims is {data.get('dims')!r}, not {dims}")
    if not isinstance(vectors, list) or len(vectors) != 1:
        bad.append(f"{len(vectors) if isinstance(vectors, list) else 'no list of'} vectors, not 1")
    else:
        vector = vectors[0]
        if not isinstance(vector, list) or len(vector) != dims:
            bad.append(f'the vector has {len(vector) if isinstance(vector, list) else "no"} numbers, not {dims}')
        elif not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in vector):
            bad.append('the vector holds something that is not a finite number')
        elif not any(vector):
            bad.append('every number in the vector is 0')
        else:
            norm = math.sqrt(sum(x * x for x in vector))
            say(f'{Path(path).name}: 1 vector of {len(vector)} finite numbers, norm {norm:.4f}, '
                f'begins {", ".join(f"{x:.4f}" for x in vector[:4])}')
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


def assets(*pages):
    """Every /ui/ script and stylesheet the pages load, each once (the first six of the Use page's alone left out two of
    its own and every other page's script), and one font file of hers."""
    refs = sorted({ref for page in pages for ref in re.findall(r'(?:src|href)="(/ui/[^"?#]+\.(?:js|css))',
                                                                Path(page).read_text('utf-8', errors='replace'))})
    font = None
    root = Path(__file__).resolve().parents[2]          # the checkout this file is in: the same commit as her folder
    for sheet in sorted((root / 'ui' / 'fonts').glob('*/*.css')):
        match = re.search(r'url\((["\']?)([^)"\']+\.woff2)\1\)', sheet.read_text('utf-8'))
        if match:
            font = '/ui/fonts/' + sheet.parent.name + '/' + match.group(2).split('/')[-1]
            break
    for ref in refs + ([font] if font else []):
        say(ref)
    return 0 if refs else 1


def asr(path, key, seconds):
    """Speech recognition's answer for one file: one result, for that file and that much audio, which the model
    decoded (SenseVoice's raw text begins with its language tag). A 200 with no result passed before. What it heard
    is printed, not judged: a second of quiet holds no words to compare."""
    data = load(path)
    results = data.get('result') if isinstance(data, dict) else None
    meta = data.get('meta') if isinstance(data, dict) else None
    bad = []
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
        bad.append(f"{len(results) if isinstance(results, list) else 'no list of'} results, not 1")
    else:
        result = results[0]
        if result.get('key') != key:
            bad.append(f"the result is for {result.get('key')!r}, not {key}")
        if not isinstance(result.get('text'), str) or not str(result.get('raw_text', '')).startswith('<|'):
            bad.append(f"raw text {result.get('raw_text')!r}: not what the model decodes (a language tag first)")
        say(f"{Path(path).name}: {key} heard as {result.get('text')!r} (raw {result.get('raw_text')!r})")
    duration = meta.get('audio_duration') if isinstance(meta, dict) else None
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or abs(duration - float(seconds)) > 0.05:
        bad.append(f'audio_duration is {duration!r}, not {seconds}')
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


def wav(path):
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b'\0\0' * 16000)
    return 0


def set_json(path, key, value):
    data = load(path)
    data[key] = json.loads(value)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', 'utf-8')
    return 0


def backup(zip_path, folder):
    zip_path, folder = Path(zip_path), Path(folder)
    bad = []
    mode, parent = stat.S_IMODE(zip_path.stat().st_mode), stat.S_IMODE(zip_path.parent.stat().st_mode)
    if mode != 0o600:
        bad.append(f'the zip is {oct(mode)}, not 0o600')
    if parent != 0o700:
        bad.append(f'backups/ is {oct(parent)}, not 0o700')
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
        for name in ('settings.json', 'brain/.env', 'config/build_f.json'):
            if name not in names:
                bad.append(f'{name} is not in it')
        if 'config/build_f.json' in names and 'linux_check_marker' not in archive.read('config/build_f.json').decode():
            bad.append('config/build_f.json in it is not her edited one')
        memory = sorted(n for n in names if n.startswith('memory_f/'))
        on_disk = sorted(p.relative_to(folder).as_posix() for p in (folder / 'memory_f').rglob('*')
                         if p.is_file() and not p.is_symlink()) if (folder / 'memory_f').is_dir() else []
        # every file of it, not some: one of them in the zip passed before. Her brain ran here, and it writes
        # memory_f/usage.sqlite when it starts: an empty memory_f would leave nothing to check the backup with
        missing = [name for name in on_disk if name not in names]
        if not on_disk:
            bad.append('memory_f holds no file, so the backup of her memory cannot be checked')
        elif missing:
            bad.append(f'{len(missing)} of the {len(on_disk)} files of her memory are not in it: ' + ', '.join(missing[:5]))
    say(f'{zip_path.name}: {len(names)} files, {len(memory)} of her memory ({len(on_disk)} in memory_f), '
        f'mode {oct(mode)} in a {oct(parent)} folder')
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


# ── a terminal of her own ─────────────────────────────────────────────────────────────────────
DASHBOARD_FOOTER = b'Ctrl+C stops everything started here'      # launch.py, Dashboard.compose: only the dashboard
ANSI = re.compile(rb'\x1b\[[0-9;?]*[A-Za-z]')


def terminal(console, pid_file, *cmd):
    """The command in a terminal of its own, as a terminal window runs it: a pseudo-terminal of 120 x 60 (tall enough
    for every row of her dashboard and its footer; it leaves out what a smaller terminal has no room for), the
    command the leader of a new session with that terminal as its controlling terminal, its output copied to
    <console> (the first 2 MB, under what outgoing lets go up; the rest is read and dropped, so the command never
    waits on it). <pid file> gets the command's pid. Ends when nothing has the terminal open any more. Killing this
    process closes the terminal, as closing the window does: the kernel sends SIGHUP to the leader of its session."""
    import fcntl
    import pty
    import struct
    import termios
    pid, master = pty.fork()
    if pid == 0:                                         # the session leader, on the terminal
        try:
            fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack('HHHH', 60, 120, 0, 0))
            os.execvp(cmd[0], list(cmd))
        finally:
            os._exit(127)
    Path(pid_file).write_text(str(pid), 'ascii')
    written, limit = 0, 2 << 20
    with open(console, 'wb') as sink:
        while True:
            try:
                data = os.read(master, 65536)
            except OSError:                              # EIO: every process has left the terminal
                break
            if not data:
                break
            if written < limit:
                sink.write(data[:limit - written])
                sink.flush()
                written += len(data)
    os.waitpid(pid, 0)
    return 0


def tty(pid):
    """Does the process lead a session whose controlling terminal it has, in the foreground (a terminal's shell or
    what it runs)?"""
    try:
        _, _, fields = (PROC / str(pid) / 'stat').read_bytes().rpartition(b') ')
        f = fields.split()
        pgrp, sid, tty_nr, tpgid = int(f[2]), int(f[3]), int(f[4]), int(f[5])
    except (OSError, ValueError, IndexError):
        say(f'pid {pid} is not running')
        return 1
    say(f'pid {pid}: session {sid}, process group {pgrp}, terminal {tty_nr:#x}, foreground group {tpgid}')
    return 0 if sid == int(pid) and tty_nr != 0 and tpgid == pgrp else 1


def dashboard(console, seconds):
    """Until her launcher's dashboard (it runs only when its output is a terminal) has drawn in the terminal: the
    redraw in place and its footer. Prints the last whole screen without its colours."""
    deadline = time.monotonic() + float(seconds)
    while time.monotonic() < deadline:
        data = Path(console).read_bytes() if Path(console).exists() else b''
        frames = data.split(b'\x1b[H')
        whole = [frame for frame in frames[1:-1] if DASHBOARD_FOOTER in frame]       # the last one may be half-written
        if whole:
            screen = ANSI.sub(b'', whole[-1]).decode('utf-8', 'replace')
            say('her dashboard, as the terminal showed it:\n' + '\n'.join(
                '  | ' + line.rstrip() for line in screen.splitlines()[:30]))
            return 0
        time.sleep(1)
    size = Path(console).stat().st_size if Path(console).exists() else 0
    say(f'no dashboard in {console} within {seconds} s ({size} bytes written there)')
    return 1


def versions(folder, want, *pythons):
    import subprocess
    bad, seen = [], []
    for rel in pythons:
        path = Path(folder) / rel
        try:
            got = subprocess.run([str(path), '-I', '-c', 'import sys; print("%d.%d" % sys.version_info[:2])'],
                                 capture_output=True, text=True, timeout=60).stdout.strip()
        except OSError as e:
            got = f'not runnable ({e})'
        seen.append(f'{rel}: {got}')
        if got != want:
            bad.append(f'{rel} is Python {got}, not {want}')
    say('; '.join(seen))
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


def base(python, source, uv=''):
    """Where that interpreter's Python comes from (a venv's base_prefix): uv's own folder of Pythons (`uv python dir`)
    for source uv, the system's /usr for source apt."""
    import subprocess

    def answer(*argv):
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=60).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ''

    got = answer(python, '-I', '-c', 'import sys; print(sys.base_prefix)')
    if source == 'uv':
        where = answer(uv, 'python', 'dir') if uv else ''
        ok = bool(where and got) and Path(got).is_relative_to(where)
        expected = f"uv's {where or '(uv python dir said nothing)'}"
    else:
        ok, expected = got == '/usr', "the system's /usr"
    say(f'{python}: Python from {got}' + ('' if ok else f', not from {expected}'))
    return 0 if ok else 1


# ── the scripts' own Python (openamika_tool_python), from their bash -x traces ─────────────────────
TRACE_ASSIGNED = re.compile(r'^\+ (?:tool|tool_python)=(.*)$')
TRACE_EXEC = re.compile(r'^\+ exec (.*)$')


def _words(text):
    try:
        return shlex.split(text)
    except ValueError:
        return []


def _traced(path):
    """(the tool Python the script assigned, the command it ended with exec, every command line) of a bash -x trace:
    bash writes `+ tool_python=/usr/bin/python3`, quoting a word with a space in it as the shell would read it."""
    tool, execed, calls = None, None, []
    for line in Path(path).read_text('utf-8', errors='replace').splitlines():
        if match := TRACE_ASSIGNED.match(line):
            tool = (_words(match.group(1)) or [''])[0]
        if match := TRACE_EXEC.match(line):
            execed = _words(match.group(1))
        if line.startswith('+'):
            calls.append(_words(line.lstrip('+').strip()))
    return tool, execed, calls


def scripts_python(folder, expected, start_trace, stop_trace, update_trace):
    """The Python the start, stop and update scripts ran with for themselves (reading settings.json, the update's
    backup): it must be `expected`, the README's rule for this system (the system's python3 when it has one, of
    whatever version, else her brain Python). `ROW <python> (Python x.y.z)` for the summary."""
    import subprocess
    folder, expected = os.path.normpath(folder), os.path.normpath(expected)
    launch = os.path.join(folder, 'launch.py')
    bad, said = [], []
    for name, trace, flag in (('start', start_trace, '--check'), ('stop', stop_trace, '--is-running')):
        tool, execed, calls = _traced(trace)
        if tool is None or os.path.normpath(tool) != expected:
            bad.append(f'./{name}_openamika.sh ran with {tool!r} for itself, not {expected}')
        elif [tool, '-I', '-', folder] not in calls:          # openamika_brain_python: settings.json's brain_python
            bad.append(f'./{name}_openamika.sh did not read settings.json with {tool} (its trace: {trace})')
        if not execed or launch not in execed or flag not in execed:
            bad.append(f'./{name}_openamika.sh did not end in launch.py {flag} (its trace: {trace})')
        else:
            said.append(f'./{name}_openamika.sh {flag.replace("--is-running", "--check")}: {tool} read settings.json, '
                        f'then {execed[0]} ran launch.py {flag}')
    tool, _, calls = _traced(update_trace)
    # the backup is `<tool> -I - <folder> <stamp>`; reading settings.json is the same without the stamp
    backed_up = any(len(call) == 5 and call[:4] == [tool, '-I', '-', folder] and re.fullmatch(r'\d{8}-\d{4}', call[4])
                    for call in calls)
    if tool is None or os.path.normpath(tool) != expected:
        bad.append(f'./update_openamika.sh ran with {tool!r} for itself, not {expected}')
    elif not backed_up:
        bad.append(f'./update_openamika.sh did not make her backup with {tool} (its trace: {update_trace})')
    else:
        said.append(f'./update_openamika.sh: {tool} made her backup')
    try:
        version = subprocess.run([expected, '-I', '-c', 'import sys; print("%d.%d.%d" % sys.version_info[:3])'],
                                 capture_output=True, text=True, timeout=60).stdout.strip() or '?'
    except OSError as error:
        version = f'not runnable ({error})'
    for line in said:
        say('  ' + line)
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    say(f'ROW {expected} (Python {version})')
    return 0


def wait_up(log, pid, name, seconds):
    """Until that launcher logs "<name>: up" (its health check answered: her voice server's /ping says ready only once
    her voice is loaded, which on the CPU comes after her page). Fails at once when the launcher says the part did not
    come up. `UP <n>` is how many seconds after its start the launcher saw it up."""
    deadline = time.monotonic() + float(seconds)
    started = re.compile(rf'^(\S+ \S+) \[{pid}\] {re.escape(name)}: started pid ')
    up = re.compile(rf'^(\S+ \S+) \[{pid}\] {re.escape(name)}: up\b')
    broken = re.compile(rf'\[{pid}\] {re.escape(name)}: '
                        r'(could not start|exited with code|no answer after|stopped answering)')
    while time.monotonic() < deadline:
        try:
            lines = Path(log).read_text('utf-8', errors='replace').splitlines()
        except OSError:
            lines = []
        began = None
        for line in lines:
            if match := started.match(line):
                began = match.group(1)
            if match := up.match(line):
                say('  ' + line)
                try:
                    took = (time.mktime(time.strptime(match.group(1), '%Y-%m-%d %H:%M:%S')) -
                            time.mktime(time.strptime(began, '%Y-%m-%d %H:%M:%S'))) if began else None
                except ValueError:
                    took = None
                say(f'UP {took:.0f}' if took is not None else 'UP ?')
                return 0
            if broken.search(line):
                say('  ' + line)
                say(f'launcher {pid}: {name} did not come up')
                return 1
        if not running(int(pid)):
            say(f'launcher {pid} ended before {name} was up')
            return 1
        time.sleep(2)
    say(f'launcher {pid}: {name} was not up within {seconds} s')
    return 1


# ── her voice, her Live2D model and the paper doll (voice: full) ──────────────────────────────────────
LICENSED_ROWS = ('her voice', 'Live2D model', 'paper doll')


def licensed(path):
    """The pre-flight's rows for what her license covers, each OK: her voice (its emotion clips), the Live2D model she
    wears and the paper doll. The first line is the summary's."""
    checks = {c['name']: c for c in load(path).get('checks', [])}
    bad, seen = [], []
    for name in LICENSED_ROWS:
        c = checks.get(name)
        if c is None:
            bad.append(f'{name}: no such row')
            continue
        seen.append(f"{name}: {c['detail']}")
        if c['level'] != 'ok':
            bad.append(f"{name}: {c['level']} {c['detail']}")
    say('; '.join(seen) or 'none of those rows')
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


def _fetch(url, timeout=60):
    """(content type, body) of a GET to her gateway, as a program on this PC asks (no Origin); kept in memory only."""
    import urllib.error
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url), timeout=timeout) as response:
            return response.headers.get('Content-Type', ''), response.read()
    except urllib.error.HTTPError as error:
        raise OSError(f'{urlsplit(url).path} answered {error.code}') from None


def _size(n):
    return f'{n / 1048576:.1f} MB' if n >= 1048576 else f'{max(1, round(n / 1024))} KB'


def stage(base_url):
    """What the Use page's stage loads: /api/avatar/models must list a model of hers ("character") and the paper doll
    ("agent"); for each, its model3.json, its .moc3 (a Live2D moc, MOC3 first), every texture (a picture) and its
    motions answer. Nothing is saved: sizes and types are printed. `ROW …` for the summary."""
    safe = "/?=&%#:@!$'()*+,;~"
    try:
        models = json.loads(_fetch(base_url + '/api/avatar/models')[1]).get('models') or []
    except (OSError, ValueError) as error:
        say(f'/api/avatar/models: {error}')
        return 1
    bad, shown, roles = [], [], {}
    for model in models:
        name, role = model.get('id'), model.get('role')
        roles.setdefault(role, []).append(name)
        try:
            model3 = urljoin(base_url, quote(model['model3_url'], safe=safe))     # a browser writes a space as %20
            refs = json.loads(_fetch(model3)[1]).get('FileReferences') or {}
            moc_ref, textures = refs.get('Moc'), [t for t in refs.get('Textures') or [] if isinstance(t, str)]
            if not isinstance(moc_ref, str) or not textures:
                bad.append(f'{name}: its model3.json names no Moc or no Textures')
                continue
            _, moc = _fetch(urljoin(model3, quote(moc_ref, safe=safe)))
            if not moc.startswith(b'MOC3'):
                bad.append(f'{name}: {moc_ref} is not a Live2D moc ({len(moc)} bytes)')
            pictures = []
            for texture in textures:
                kind, data = _fetch(urljoin(model3, quote(texture, safe=safe)))
                if not kind.startswith('image/') or not data:
                    bad.append(f'{name}: {texture} answers as {kind or "nothing"}')
                pictures.append(len(data))
            listed = json.loads(_fetch(urljoin(base_url, quote(model['motions_url'], safe=safe)))[1])
            motions = [m for m in listed if m.get('type') == 'motion']
            if motions:
                _fetch(urljoin(base_url, quote(motions[0]['path'], safe=safe)))
            moc_name = moc_ref.split('?')[0].split('/')[-1]
            shown.append(f'{name} ({role}): its model3.json, {moc_name} ({_size(len(moc))}), '
                         f'{len(pictures)} texture{"s" if len(pictures) != 1 else ""} ({_size(sum(pictures))}) and '
                         f'{len(motions)} motion{"s" if len(motions) != 1 else ""} listed'
                         + (', the first one served' if motions else ''))
        except (OSError, ValueError, KeyError, TypeError) as error:
            bad.append(f'{name}: {error}' if type(error) is OSError else f'{name}: {type(error).__name__}: {error}')
    for line in shown:
        say('  ' + line)
    if not roles.get('character'):
        bad.append('no Live2D model of hers ("character") in /api/avatar/models')
    if not roles.get('agent'):
        bad.append('no paper doll ("agent") in /api/avatar/models')
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    say('ROW ' + '; '.join(shown))
    return 0


def _audio_facts(path):
    """Length, format and loudness of a 16-bit PCM WAV: RMS and peak in dBFS, and how much of it (20 ms frames) is
    above -45 dBFS, so that a second of noise or of quiet is told from speech."""
    with wave.open(str(path), 'rb') as audio:
        channels, width, rate = audio.getnchannels(), audio.getsampwidth(), audio.getframerate()
        raw = audio.readframes(audio.getnframes())
    if width != 2:
        raise ValueError(f'{8 * width}-bit samples, not 16-bit PCM')
    samples = array('h')
    samples.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == 'big':
        samples.byteswap()
    samples = samples[::channels]                     # the first channel
    n = len(samples)
    rms = math.sqrt(sum(s * s for s in samples) / n) if n else 0.0
    peak = max((abs(s) for s in samples), default=0)
    window, floor = max(1, rate // 50), 32768 * 10 ** (-45 / 20)
    frames_ = [samples[i:i + window] for i in range(0, n - window + 1, window)]
    loud = sum(1 for f in frames_ if math.sqrt(sum(s * s for s in f) / len(f)) > floor)

    def db(x):
        return 20 * math.log10(x / 32768) if x > 0 else -math.inf

    return {'seconds': n / rate if rate else 0.0, 'rate': rate, 'channels': channels, 'size': Path(path).stat().st_size,
            'rms_db': db(rms), 'peak_db': db(peak), 'loud': loud / len(frames_) if frames_ else 0.0}


def _describe(f):
    return (f"{f['seconds']:.2f} s of 16-bit {'mono' if f['channels'] == 1 else str(f['channels']) + '-channel'} audio "
            f"at {f['rate']} Hz, {_size(f['size'])}; RMS {f['rms_db']:.1f} dBFS, peak {f['peak_db']:.1f} dBFS, "
            f"{f['loud']:.0%} of its 20 ms frames above -45 dBFS")


def _speech_problems(f, min_seconds):
    bad = []
    if f['seconds'] < float(min_seconds):
        bad.append(f"{f['seconds']:.2f} s long, under {min_seconds} s")
    if f['rms_db'] < -45 or f['loud'] < 0.2:
        bad.append('quiet: not speech')
    return bad


def wav_info(path, min_seconds):
    """A WAV of speech she made (the setup's self-test): its facts as text (`AUDIO …`), and 1 when it is shorter than
    min_seconds or as good as silent. The file itself stays where it is."""
    try:
        facts = _audio_facts(path)
    except (OSError, EOFError, ValueError, wave.Error) as error:
        say(f'{path}: not a WAV this can read ({type(error).__name__}: {error})')
        return 1
    say('AUDIO ' + _describe(facts))
    bad = _speech_problems(facts, min_seconds)
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


def said(answer_path, wav_path):
    """/api/tts_say's answer (the Setup page's "Hear her say it"): ok, one WAV of her voice in base64, as long as it
    says. The WAV goes to wav_path (outside the uploaded folder); only its facts are printed (`AUDIO …`)."""
    try:
        data = load(answer_path)
        audio = base64.b64decode(str(data.get('audio') or ''), validate=True)
    except (OSError, ValueError, AttributeError) as error:
        say(f'/api/tts_say: no answer this can read ({type(error).__name__})')
        return 1
    bad = []
    if data.get('ok') is not True or data.get('audio_format') != 'wav':
        bad.append(f"ok {data.get('ok')!r}, audio_format {data.get('audio_format')!r}, not a WAV")
    if audio[:4] != b'RIFF' or audio[8:12] != b'WAVE':
        bad.append(f'its audio ({len(audio)} bytes) is not a WAV')
    else:
        Path(wav_path).write_bytes(audio)
        try:
            facts = _audio_facts(wav_path)
        except (OSError, EOFError, ValueError, wave.Error) as error:
            say(f'its WAV cannot be read ({type(error).__name__}: {error})')
            return 1
        say('AUDIO ' + _describe(facts))
        reported = data.get('duration')
        if isinstance(reported, bool) or not isinstance(reported, (int, float)) or \
                abs(reported - facts['seconds']) > 0.15:
            bad.append(f"the gateway said {reported!r} s, the WAV holds {facts['seconds']:.2f} s")
        bad += _speech_problems(facts, 1.0)
    say(f"SPOKEN {data.get('spoken')!r} ({data.get('language')}, voice tag {data.get('voice_tag')})")
    if bad:
        say('NOT AS EXPECTED: ' + '; '.join(bad))
        return 1
    return 0


MOST = 0.6          # "most of the words": at least 6 of 10, case and punctuation aside


def _plain_words(text):
    return [w.strip("'") for w in re.findall(r"[a-z0-9']+", str(text).lower()) if w.strip("'")]


def heard(path, key, line):
    """Speech recognition's answer for the line she said: one result for that file, and most of the line's words in
    what it heard (each word counted once). Both are printed (`HEARD …`)."""
    data = load(path)
    results = data.get('result') if isinstance(data, dict) else None
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict) \
            or results[0].get('key') != key:
        say(f'NOT AS EXPECTED: not one result for {key}: {json.dumps(data, ensure_ascii=False)[:300]}')
        return 1
    text = str(results[0].get('text') or '')
    want, pool = _plain_words(line), {}
    for word in _plain_words(text):
        pool[word] = pool.get(word, 0) + 1
    matched = 0
    for word in want:
        if pool.get(word, 0) > 0:
            pool[word] -= 1
            matched += 1
    need = math.ceil(MOST * len(want))
    say(f'HEARD {text!r} for {line!r}: {matched} of its {len(want)} words (at least {need} must be)')
    say(f"  raw {results[0].get('raw_text')!r}")
    return 0 if want and matched >= need else 1


# ── the folder that is uploaded: nothing of hers in it ────────────────────────────────────────────────
AUDIO_SUFFIXES = ('.wav', '.mp3', '.ogg', '.oga', '.opus', '.flac', '.m4a', '.aac', '.weba', '.webm')
HERS_SUFFIXES = ('.ckpt', '.pth', '.pt', '.bin', '.safetensors', '.onnx', '.gguf', '.moc3', '.model3.json',
                 '.motion3.json', '.exp3.json', '.physics3.json', '.pose3.json', '.cdi3.json', '.userdata3.json',
                 '.png', '.jpg', '.jpeg', '.webp')


def _what_it_is(name, head):
    """Why a file (by its name and first bytes) must not leave the runner, or None: audio, a model or weights, a
    picture (her model's textures are pictures)."""
    low = name.lower()
    if low.endswith(AUDIO_SUFFIXES) or head[:4] in (b'OggS', b'fLaC') or head[:3] == b'ID3' or \
            (head[:4] == b'RIFF' and head[8:12] == b'WAVE') or head[4:8] == b'ftyp' or head[:4] == b'\x1aE\xdf\xa3':
        return 'audio'
    if low.endswith(HERS_SUFFIXES) or head[:4] == b'MOC3' or head[:8] == b'\x89PNG\r\n\x1a\n' or \
            head[:3] == b'\xff\xd8\xff':
        return 'a model, voice or picture file'
    if low.endswith('/data.pkl') or low == 'data.pkl':
        return 'model weights (a PyTorch checkpoint)'
    return None


def _the_quiet(path):
    """The check's own quiet.wav: one second of 16 kHz mono 16-bit zeros (probe.py wav), nothing else."""
    try:
        with wave.open(str(path), 'rb') as audio:
            return (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()) == \
                (1, 2, 16000, 16000) and not any(audio.readframes(16000))
    except (OSError, EOFError, wave.Error):
        return False


def _why_not(rel, path, limit, megabytes, token):
    """Why this file of the output folder may not be uploaded, or None."""
    size = path.stat().st_size
    if size > limit:
        return f'{_size(size)}, over {megabytes} MB'
    data = path.read_bytes()
    if token and token in data:
        return 'it holds the Hugging Face token'
    why = _what_it_is(rel, data[:16])
    if why == 'audio' and rel == 'quiet.wav' and _the_quiet(path):
        return None
    if why is None and (path.suffix.lower() == '.zip' or data[:4] == b'PK\x03\x04'):
        try:
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    if info.file_size > limit:
                        return f'{info.filename} in it: {_size(info.file_size)}, over {megabytes} MB'
                    inner = archive.read(info)
                    inside = 'it holds the Hugging Face token' if token and token in inner else \
                        _what_it_is(info.filename, inner[:16])
                    if inside:
                        return f'{info.filename} in it: {inside}'
        except (OSError, RuntimeError, ValueError, EOFError, NotImplementedError, zipfile.BadZipFile) as error:
            return f'a zip that cannot be read through ({type(error).__name__})'
    return why


def outgoing(folder, upload, megabytes):
    """What may leave the runner, copied from the output folder into <upload> (a new folder; the artifact is made from
    it): no file over <megabytes>, no audio but the check's own quiet.wav (a second of zeros), no model, voice, weights
    or picture file, no link, nothing that holds HF_TOKEN (from the environment), and the same for the members of each
    zip. A file that breaks this, or that cannot be read, is not copied (a zip as a whole) and is named in a GitHub
    error. <upload>/outgoing.txt lists every file with its size, and what was left out with why. 1 when anything was
    left out: a log that held her voice or her model fails the job, and still does not reach the artifact."""
    folder, upload, limit = Path(folder), Path(upload), float(megabytes) * 1048576
    token = os.environ.get('HF_TOKEN', '').encode()
    upload.mkdir(parents=True, exist_ok=False)
    kept, left = [], []
    for path in sorted(folder.rglob('*')) if folder.is_dir() else []:
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            left.append((rel, 'a link'))
            continue
        if not path.is_file():
            continue
        try:
            why = _why_not(rel, path, limit, megabytes, token)
        except OSError as error:
            why = f'it cannot be read ({error.strerror or error})'
        if why:
            left.append((rel, why))
            continue
        target = upload / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        kept.append((rel, path.stat().st_size))
    for path in [upload, *upload.rglob('*')]:            # the runner's own user uploads them
        os.chmod(path, 0o755 if path.is_dir() else 0o644)
    lines = [f'{_size(size):>9}  {rel}' for rel, size in kept]
    lines += [f'left out  {rel}: {why}' for rel, why in left]
    (upload / 'outgoing.txt').write_text('What this run uploads: no model, voice or audio of hers, no file over '
                                         f'{megabytes} MB.\n' + '\n'.join(lines) + '\n', 'utf-8')
    os.chmod(upload / 'outgoing.txt', 0o644)
    say(f'{len(kept)} files go up, {_size(sum(size for _, size in kept))} in all; {len(left)} left out')
    for rel, why in left:
        say(f'::error title=linux-check (what is uploaded)::{rel} was left out of the logs: {why}')
    return 1 if left else 0


def scrub(folder):
    """Every file under <folder> that holds the Hugging Face token (HF_TOKEN in the environment) is deleted, a zip
    whose members hold it too (the diagnose zip is deflated: grep cannot see into it), and a zip that cannot be read
    through. Nothing that holds it leaves the runner; each one is named in a GitHub warning."""
    token = os.environ.get('HF_TOKEN', '').encode()
    if not token:
        return 0
    for path in sorted(Path(folder).rglob('*')):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            held = token in path.read_bytes()
            if not held and zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    held = any(token in archive.read(info) for info in archive.infolist() if not info.is_dir())
            elif not held and path.suffix.lower() == '.zip':
                held = True                              # a zip cut short: its deflated part cannot be searched
        except (OSError, RuntimeError, ValueError, EOFError, NotImplementedError, zipfile.BadZipFile):
            held = True                                  # what cannot be read through is not kept
        if held:
            path.unlink(missing_ok=True)
            say(f'::warning::{path.relative_to(folder)} held the Hugging Face token (or could not be read through) '
                'and was left out of the logs')
    return 0


COMMANDS = {'settings': settings, 'preflight': preflight, 'port-row': port_row, 'hold': hold, 'wait-log': wait_log,
            'instance': lambda folder, launcher, *names: instance(folder, launcher, names), 'pids': pids,
            'gone': gone, 'pgid': pgid, 'leftovers': leftovers, 'listening': listening, 'json': json_has,
            'has': has, 'absent': absent, 'mode': mode, 'embedding': embedding, 'assets': assets, 'wav': wav, 'asr': asr, 'set-json': set_json, 'backup': backup,
            'terminal': terminal, 'tty': tty, 'dashboard': dashboard, 'versions': versions, 'base': base,
            'scrub': scrub, 'scripts-python': scripts_python, 'wait-up': wait_up, 'licensed': licensed,
            'stage': stage, 'wav-info': wav_info, 'said': said, 'heard': heard, 'outgoing': outgoing}

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    sys.exit(COMMANDS[sys.argv[1]](*sys.argv[2:]))
