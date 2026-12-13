"""Exercise the Linux launcher with disposable processes and loopback sockets."""
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('openamika_launch_linux', ROOT / 'launch.py')
launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launch)

linux_only = pytest.mark.skipif(sys.platform != 'linux', reason='requires Linux procfs and signals')


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    root = tmp_path / 'Amika 空 folder'
    root.mkdir()
    monkeypatch.setattr(launch, 'ROOT', root)
    monkeypatch.setattr(launch, 'LOGS', root / 'logs')
    monkeypatch.setattr(launch, 'INSTANCE', root / 'logs' / 'instance.json')
    return root


def _setup_launcher_checkout(checkout):
    shutil.copyfile(ROOT / 'launch.py', checkout / 'launch.py')
    brain = checkout / 'brain'
    brain.mkdir()
    (brain / 'webui.py').write_text(
        'import signal, sys, time\n'
        'from pathlib import Path\n'
        'signal.signal(signal.SIGTERM, lambda *_: (Path("stopped").touch(), sys.exit(0)))\n'
        'Path("ready").touch()\n'
        'time.sleep(30)\n', 'utf-8')
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(4)]
        for sock in sockets:
            sock.bind(('127.0.0.1', 0))
        hane, web, messages, tts = [sock.getsockname()[1] for sock in sockets]
    (checkout / 'settings.json').write_text(json.dumps({
        'brain_python': sys.executable, 'speech_python': sys.executable,
        'brain_port': hane, 'chat_port': web, 'messengers_port': messages, 'speech_device': 'cpu',
        'local_model_url': 'http://127.0.0.1:11434', 'tts_url': f'http://127.0.0.1:{tts}', 'tts_character': 'test',
    }), 'utf-8')
    return brain


@linux_only
def test_grace_identifies_the_checkout_of_a_relative_launcher(checkout):
    with ExitStack() as stack:
        processes = []
        for root in (checkout, checkout.with_name(checkout.name + ' 2')):
            root.mkdir(exist_ok=True)
            (root / 'launch.py').write_text('import time\ntime.sleep(30)\n', 'utf-8')
            proc = stack.enter_context(subprocess.Popen([sys.executable, '-B', './launch.py'], cwd=root))
            stack.callback(proc.kill)
            processes.append(proc)
        ours, other = processes
        procs = launch.list_processes()
        assert launch.own_pids(procs) == {ours.pid}
        assert set(launch.grace_cleanup(procs)) == {ours.pid}
        assert ours.wait(timeout=5) == -signal.SIGTERM
        assert other.poll() is None


@linux_only
def test_listener_reports_the_socket_owner():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        assert launch.listeners()[sock.getsockname()[1]] == os.getpid()


@linux_only
def test_listener_ignores_a_different_interface():
    with socket.socket() as sock:
        sock.bind(('127.0.0.2', 0))
        sock.listen()
        port = sock.getsockname()[1]
        assert port not in launch.listeners()
        assert launch.bind_state(port) == ''


@linux_only
def test_instance_record_rejects_a_reused_pid(checkout):
    svc = launch.Service('helper', [sys.executable, '-c', 'import time; time.sleep(30)'])
    svc.start()
    try:
        launch.write_instance([svc])
        assert svc.proc.pid in launch.own_pids(launch.list_processes())
        record = json.loads(launch.INSTANCE.read_text('utf-8'))
        record['processes'][0]['start'] -= 1
        launch.INSTANCE.write_text(json.dumps(record), 'utf-8')
        procs = launch.list_processes()
        assert svc.proc.pid not in launch.own_pids(procs)
        assert launch.grace_cleanup(procs) == {}
        assert svc.proc.poll() is None
    finally:
        svc.stop()
        svc.proc.wait(timeout=5)


@linux_only
def test_service_stop_signals_its_descendants(checkout):
    stopped = checkout / 'child-stopped'
    child = (
        'import signal, sys, time; from pathlib import Path; '
        'signal.signal(signal.SIGTERM, lambda *_: (Path(sys.argv[1]).touch(), sys.exit(0))); '
        'Path(sys.argv[1] + "-ready").write_text(str(__import__("os").getpid())); time.sleep(30)'
    )
    parent = 'import subprocess, sys; subprocess.Popen([sys.executable, "-c", *sys.argv[1:]]).wait()'
    svc = launch.Service('helper', [sys.executable, '-c', parent, child, str(stopped)], kind='core')
    ready = stopped.with_name('child-stopped-ready')
    svc.start()
    try:
        deadline = time.monotonic() + 5
        while (not ready.exists() or not ready.stat().st_size) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.is_file()
        svc.stop()
        assert stopped.is_file()
    finally:
        svc.stop()
        if ready.is_file() and not stopped.exists():
            try:
                os.kill(int(ready.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


@linux_only
def test_autostart_uses_posix_quoting():
    spec = launch.autostart_spec(r"hermes gateway --label 'two words' --config some\ path.toml")
    assert spec['args'] == ['gateway', '--label', 'two words', '--config', 'some path.toml']


@linux_only
@pytest.mark.parametrize('signal_number', [signal.SIGTERM, getattr(signal, 'SIGHUP', signal.SIGTERM)])
def test_signal_stops_a_launcher_during_startup(signal_number, checkout):
    brain = _setup_launcher_checkout(checkout)
    with subprocess.Popen([sys.executable, '-B', str(checkout / 'launch.py'), '--no-browser'],
                          cwd=checkout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        try:
            deadline = time.monotonic() + 10
            while not (brain / 'ready').exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (brain / 'ready').is_file()
            proc.send_signal(signal_number)
            output, _ = proc.communicate(timeout=10)
            assert proc.returncode == 0, output
            assert (brain / 'stopped').is_file()
            assert not launch.INSTANCE.exists()
            name = signal.Signals(signal_number).name       # the launcher's log says what stopped it
            assert f'{name}: stopping everything started here' in (checkout / 'logs' / 'launcher.log').read_text('utf-8')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)


@linux_only
def test_a_terminal_that_closes_stops_her_and_says_why(checkout):
    """Her terminal window closes: the kernel hangs up the terminal and sends SIGHUP to her launcher, the leader of
    its session (here a pseudo-terminal, as a terminal window gives her). Every part stops, logs/instance.json goes,
    and the log says why. The lines it would still print have nowhere to go: they used to fail with EIO, and the
    launcher logged "could not start: OSError" with a traceback and ended with 1."""
    import fcntl
    import select
    import struct
    import termios
    brain = _setup_launcher_checkout(checkout)
    master, slave = os.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 60, 120, 0, 0))
    proc = subprocess.Popen([sys.executable, '-B', str(checkout / 'launch.py'), '--no-browser'], cwd=checkout,
                            stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))   # its controlling terminal
    os.close(slave)
    shown = bytearray()

    def read_until(done, seconds):          # what it draws is read, so it never waits on the terminal
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline:
            if select.select([master], [], [], 0.05)[0]:
                try:
                    shown.extend(os.read(master, 65536))
                except OSError:
                    return

    try:
        read_until(lambda: (brain / 'ready').exists() or proc.poll() is not None, 10)
        assert (brain / 'ready').is_file(), shown.decode('utf-8', 'replace')
        read_until(lambda: b'\x1b[2J' in shown, 5)
        assert b'\x1b[2J' in shown                                  # her dashboard runs: its output is a terminal
        os.close(master)                                            # the window closes
        master = None
        assert proc.wait(timeout=20) == 0
        assert (brain / 'stopped').is_file() and not launch.INSTANCE.exists()
        log = (checkout / 'logs' / 'launcher.log').read_text('utf-8')
        assert 'SIGHUP: stopping everything started here' in log and 'could not start' not in log, log
    finally:
        if master is not None:
            os.close(master)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_browser_failure_keeps_the_launcher_running(monkeypatch, checkout):
    called = []

    def missing_browser(url):
        called.append(url)
        raise launch.webbrowser.Error('no browser found')

    monkeypatch.setenv('DISPLAY', ':0')
    monkeypatch.setattr(launch.webbrowser, 'open', missing_browser)
    page = launch.PageOpener('http://localhost:53000', SimpleNamespace(state='up'))
    assert not page.check()
    assert page.done
    assert called == ['http://localhost:53000']


@linux_only
def test_headless_linux_skips_webbrowser_open(monkeypatch, checkout):
    called = []
    for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'BROWSER'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(launch.webbrowser, 'open', lambda url: called.append(url) or True)
    page = launch.PageOpener('http://localhost:53000', SimpleNamespace(state='up'))
    assert not page.check()
    assert page.done
    assert called == []
    assert 'http://localhost:53000' in (checkout / 'logs' / 'launcher.log').read_text('utf-8')
    # Explicit opener callbacks (like PetWindow.open or test hooks) still run.
    custom = []
    assert launch.PageOpener('http://localhost:53000', SimpleNamespace(state='up'), opener=custom.append).check()
    assert custom == ['http://localhost:53000']


@linux_only
def test_messages_name_a_venv_python_as_it_is_written(checkout):
    """A venv's bin/python is a link to an interpreter outside the folder. The launcher's messages name the link, as
    the README writes it (envs/brain/bin/python), so the command they give can be pasted as it is."""
    link = checkout / 'envs' / 'brain' / 'bin' / 'python'
    link.parent.mkdir(parents=True)
    link.symlink_to(sys.executable)
    assert launch.shown(link) == 'envs/brain/bin/python'
    assert launch.setup_tts_command({'brain_python': str(link)}) == 'envs/brain/bin/python scripts/setup_tts.py'
    assert launch.shown(sys.executable) == sys.executable                 # outside her folder: as it is
    assert launch.shown(checkout / 'logs' / 'brain.log') == 'logs/brain.log'


def test_model_services_find_the_xdg_cache(monkeypatch, tmp_path):
    from brain.embed_server import cached_snapshot
    from vision.vlm_service import SmallVLM

    for key in ('HF_HOME', 'HF_HUB_CACHE', 'HUGGINGFACE_HUB_CACHE'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path))
    snapshot = tmp_path / 'huggingface' / 'hub' / 'models--fake--model' / 'snapshots' / 'revision'
    snapshot.mkdir(parents=True)
    (snapshot / 'config.json').write_text('{}', 'utf-8')
    assert cached_snapshot('fake/model')
    assert SmallVLM._cached_snapshot('fake/model')


def test_core_service_stop_passes_ten_second_timeout(monkeypatch):
    seen = []

    def fake_kill(pid, **kwargs):
        seen.append((pid, kwargs))

    monkeypatch.setattr(launch, 'kill_tree', fake_kill)
    core = launch.Service('brain', [sys.executable, '-c', 'pass'], kind='core')
    helper = launch.Service('tts', [sys.executable, '-c', 'pass'], kind='service')
    for svc, pid in ((core, 11111), (helper, 22222)):
        svc.process_group = pid
        svc.process_start = 42
        svc.proc = SimpleNamespace(pid=pid, wait=lambda timeout=None: 0)
        svc.stop()
        assert svc.process_group is None
        assert svc.process_start is None
    assert seen == [
        (11111, {'group': True, 'start': 42, 'proc': core.proc, 'timeout': 10.0}),
        (22222, {'group': True, 'start': 42, 'proc': helper.proc, 'timeout': 2.0}),
    ]


@linux_only
def test_poll_clears_process_group_on_early_exit(checkout):
    svc = launch.Service('short', [sys.executable, '-c', 'import sys; sys.exit(3)'])
    svc.start()
    assert svc.process_group == svc.proc.pid
    svc.proc.wait(timeout=5)
    svc.poll()
    assert svc.state == 'failed'
    assert svc.process_group is None
    assert svc.process_start is None


def _gone(pid, timeout=5.0):
    """True once process `pid` has ended (no /proc entry, or a zombie its new parent has not reaped yet)."""
    deadline = time.monotonic() + timeout
    while True:
        current = launch.proc_stat(launch.PROC / str(pid))
        if current is None or current['state'] == b'Z':
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


@linux_only
@pytest.mark.parametrize('how', ['closes by itself', 'stopped with the rest'])
def test_the_pet_window_row_takes_what_her_window_started_with_it(checkout, tmp_path, how):
    """launch.py --pet: PetWindow starts pet.py in a process group of its own. Whether her window closes by itself
    (the row turns grey) or is stopped with the rest, nothing it started is left behind: Qt WebEngine's helper
    processes, played here by a grandchild that would sleep on."""
    stub, pidfile = tmp_path / 'pet_stub.py', tmp_path / 'helper.pid'
    stub.write_text(
        'import subprocess, sys, time\n'
        'from pathlib import Path\n'
        'helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])\n'
        'Path(sys.argv[1] + ".tmp").write_text(str(helper.pid))\n'
        'Path(sys.argv[1] + ".tmp").rename(sys.argv[1])\n'
        'if sys.argv[2] == "closes by itself":\n'
        '    sys.exit(0)\n'
        'time.sleep(120)\n', 'utf-8')
    window = launch.PetWindow('http://localhost:53999')
    window.cmd = [sys.executable, str(stub), str(pidfile), how]
    window.start()
    try:
        assert window.state == 'starting'
        assert window.process_group == window.proc.pid
        deadline = time.monotonic() + 10
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        helper = int(pidfile.read_text())
        if how == 'closes by itself':
            window.proc.wait(timeout=10)
            window.poll()
            assert window.state == 'off'
            assert 'she keeps running' in window.detail
        else:
            window.poll()
            assert window.state == 'up'
            window.stop()
            assert window.proc.poll() is not None
        assert window.process_group is None
        assert _gone(helper), f'her window\'s helper {helper} is still running'
    finally:
        if window.proc is not None and window.proc.poll() is None:
            window.proc.kill()
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass


@linux_only
def test_ignored_sighup_is_preserved_by_launcher(checkout):
    brain = _setup_launcher_checkout(checkout)
    trampoline = (
        'import os, signal, sys; '
        'signal.signal(signal.SIGHUP, signal.SIG_IGN); '
        'os.execv(sys.executable, [sys.executable, "-B", sys.argv[1], "--no-browser"])'
    )
    with subprocess.Popen([sys.executable, '-c', trampoline, str(checkout / 'launch.py')],
                          cwd=checkout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        try:
            deadline = time.monotonic() + 10
            while not (brain / 'ready').exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (brain / 'ready').is_file()
            proc.send_signal(signal.SIGHUP)
            time.sleep(0.3)
            assert proc.poll() is None
            proc.send_signal(signal.SIGTERM)
            output, _ = proc.communicate(timeout=10)
            assert proc.returncode == 0, output
            assert (brain / 'stopped').is_file()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)


@linux_only
def test_instance_record_rejects_boolean_pid(checkout):
    launch.LOGS.mkdir(exist_ok=True)
    launch.INSTANCE.write_text(json.dumps({
        'app': 'OpenAmika',
        'boot_id': launch.linux_boot_id(),
        'processes': [
            {'name': 'init-trick', 'pid': True, 'start': 123},
            {'name': 'start-trick', 'pid': 4242, 'start': True},
        ],
    }), 'utf-8')
    procs = [
        {'pid': 1, 'ppid': 0, 'start': 123, 'exe': '/sbin/init', 'argv': ['/sbin/init'], 'cwd': '/'},
        {'pid': 4242, 'ppid': 1, 'start': 1, 'exe': '/bin/sleep', 'argv': ['sleep', '1'], 'cwd': '/'},
    ]
    assert launch.linux_owned(procs) == {}


@linux_only
def test_stop_and_is_running_stop_launcher_and_isolate_other_checkout(checkout):
    brain = _setup_launcher_checkout(checkout)
    other = checkout.with_name(checkout.name + ' other')
    other.mkdir()
    (other / 'launch.py').write_text('import time\ntime.sleep(30)\n', 'utf-8')

    idle_check = subprocess.run([sys.executable, '-B', str(checkout / 'launch.py'), '--is-running'],
                                cwd=checkout, capture_output=True, text=True, timeout=15)
    assert idle_check.returncode == 0 and idle_check.stdout == ''
    idle_stop = subprocess.run([sys.executable, '-B', str(checkout / 'launch.py'), '--stop'],
                               cwd=checkout, capture_output=True, text=True, timeout=15)
    assert idle_stop.returncode == 0 and 'not running' in idle_stop.stdout

    with ExitStack() as stack:
        ours = stack.enter_context(subprocess.Popen(
            [sys.executable, '-B', str(checkout / 'launch.py'), '--no-browser'],
            cwd=checkout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        stack.callback(lambda: ours.poll() is None and ours.kill())
        foreign = stack.enter_context(subprocess.Popen([sys.executable, '-B', './launch.py'], cwd=other))
        stack.callback(foreign.kill)

        deadline = time.monotonic() + 10
        while not (brain / 'ready').exists() and ours.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert (brain / 'ready').is_file()

        running = subprocess.run([sys.executable, '-B', str(checkout / 'launch.py'), '--is-running'],
                                 cwd=checkout, capture_output=True, text=True, timeout=15)
        assert running.returncode == 1
        assert str(ours.pid) in running.stdout
        assert str(foreign.pid) not in running.stdout

        stopped = subprocess.run([sys.executable, '-B', str(checkout / 'launch.py'), '--stop'],
                                 cwd=checkout, capture_output=True, text=True, timeout=20)
        assert stopped.returncode == 0, stopped.stderr
        assert 'stopped' in stopped.stdout
        assert ours.wait(timeout=5) == 0
        assert (brain / 'stopped').is_file()
        assert not launch.INSTANCE.exists()
        assert foreign.poll() is None

        after = subprocess.run([sys.executable, '-B', str(checkout / 'launch.py'), '--is-running'],
                               cwd=checkout, capture_output=True, text=True, timeout=15)
        assert after.returncode == 0


def test_her_window_is_found_on_its_way_under_her_apparmor_profile(checkout):
    """On Linux pet.py may execute scripts/pet_apparmor.sh with its own command line for her AppArmor profile (pet.py
    through_script): for a moment her window's process is /bin/sh running that script ("sh <her folder>/scripts/
    pet_apparmor.sh <python> -X utf8 <her folder>/pet.py <arguments>", /proc/<pid>/exe the shell), then that Python
    with the same command line, its first word sys.executable. The pid and start time stay. --stop, --is-running and
    a new start's cleanup find her window in each; another folder's script, or the script running no Python, is not
    hers."""
    script = checkout / 'pet.py'
    python = str(checkout / 'envs' / 'brain' / 'bin' / 'python')
    wrapper = str(checkout / 'scripts' / 'pet_apparmor.sh')
    button = [python, '-X', 'utf8', str(script), '--url', 'http://localhost:53000', '--close-with', '4242']
    for exe, argv in (('/usr/bin/python3.12', button),                                # the button's, before and after
                      ('/usr/bin/dash', ['/bin/sh', wrapper, *button]),                # on the way
                      ('/usr/bin/dash', ['/bin/sh', wrapper, python, 'pet.py', '--url', 'x']),   # by hand, her folder
                      ('/usr/bin/python3.12', [python, 'pet.py', '--url', 'x'])):
        proc = {'pid': 4242, 'exe': exe, 'argv': argv, 'cwd': str(checkout), 'start': 7}
        assert launch.linux_core_script(proc) == str(script.resolve()), argv
        assert launch.linux_owned([proc]) == {4242: 'core'}, argv
    other = str(checkout.parent / 'other' / 'scripts' / 'pet_apparmor.sh')
    for argv in (['/bin/sh', other, *button], ['/bin/sh', wrapper, '/usr/bin/true', str(script)],
                 ['/bin/sh', '-c', 'exec "$@"', 'sh', *button]):
        proc = {'pid': 4242, 'exe': '/usr/bin/dash', 'argv': argv, 'cwd': str(checkout), 'start': 7}
        assert launch.linux_core_script(proc) == '', argv
        assert launch.linux_owned([proc]) == {}, argv


@linux_only
def test_stop_signals_session_leader_group_and_excludes_one_shot_runs(checkout):
    for flag in ('--stop', '--is-running', '--wipe-memory', '--check', '--diagnose', '-h', '--help'):
        proc = {'exe': sys.executable, 'argv': [sys.executable, str(checkout / 'launch.py'), flag], 'cwd': str(checkout)}
        assert launch.linux_core_script(proc) == ''
    for flag in ('--no-browser', '--pet'):
        proc = {'exe': sys.executable, 'argv': [sys.executable, str(checkout / 'launch.py'), flag], 'cwd': str(checkout)}
        assert launch.linux_core_script(proc) == str((checkout / 'launch.py').resolve())

    stopped = checkout / 'child-stopped'
    ready = checkout / 'child-stopped-ready'
    child = (
        'import os, signal, sys, time; from pathlib import Path; '
        'signal.signal(signal.SIGTERM, lambda *_: (Path(sys.argv[1]).touch(), sys.exit(0))); '
        'Path(sys.argv[2]).write_text(str(os.getpid())); time.sleep(30)'
    )
    parent = 'import subprocess, sys; subprocess.Popen([sys.executable, "-c", *sys.argv[1:]]).wait()'
    svc = launch.Service('hermes', [sys.executable, '-c', parent, child, str(stopped), str(ready)], kind='agent')
    svc.start()
    try:
        deadline = time.monotonic() + 5
        while (not ready.exists() or not ready.stat().st_size) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.is_file()
        launch.write_instance([svc])
        lines = []
        assert launch.is_running(out=lines.append) == 1
        assert str(svc.proc.pid) in lines[-1]
        lines.clear()
        assert launch.stop_stack(out=lines.append) == 0
        assert svc.proc.wait(timeout=5) is not None
        assert stopped.is_file()
        assert not launch.INSTANCE.exists()
        assert launch.is_running(out=lines.append) == 0
    finally:
        svc.stop()
        if ready.is_file() and not stopped.exists():
            try:
                os.kill(int(ready.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


@linux_only
@pytest.mark.parametrize('helpers', ['complete', 'missing', 'damaged'])
def test_stop_wrapper_delegates_to_launcher(checkout, tmp_path, helpers):
    """./stop_openamika.sh runs launch.py --stop (--check: --is-running) with the Python that scripts/setup_linux.sh's
    helpers find. A stop must work in a folder where that file is missing or damaged (a copy or an update that did not
    finish): it says so and takes the first of envs/brain/bin/python, python3 and python that is Python 3.9+. It used
    to end with bash's "No such file or directory" and exit 1, which for --check means "she is running". Missing: no
    python3 on PATH either, so her brain python is the one it can find; damaged: cut off inside a function."""
    shutil.copyfile(ROOT / 'launch.py', checkout / 'launch.py')
    shutil.copy2(ROOT / 'stop_openamika.sh', checkout / 'stop_openamika.sh')
    env = dict(os.environ)
    if helpers == 'missing':
        python = checkout / 'envs' / 'brain' / 'bin' / 'python'
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        tools = tmp_path / 'path'
        tools.mkdir()
        for name in ('bash', 'dirname', 'readlink'):
            (tools / name).symlink_to(shutil.which(name))
        env['PATH'] = str(tools)
    else:
        (checkout / 'scripts').mkdir()
        helper = checkout / 'scripts' / 'setup_linux.sh'
        shutil.copy2(ROOT / 'scripts' / 'setup_linux.sh', helper)
        if helpers == 'damaged':
            text, cut = helper.read_text('utf-8'), 'openamika_tool_python() {'
            helper.write_text(text[:text.index(cut) + len(cut)], 'utf-8')
    brain = checkout / 'brain'
    brain.mkdir()
    (brain / 'webui.py').write_text('import time\ntime.sleep(30)\n', 'utf-8')

    def stop(*args):
        return subprocess.run([str(checkout / 'stop_openamika.sh'), *args], cwd=checkout, env=env,
                              capture_output=True, text=True, timeout=15)

    idle = stop('--check')
    assert idle.returncode == 0, idle.stdout + idle.stderr
    assert ('scripts/setup_linux.sh is missing or damaged' in idle.stderr) == (helpers != 'complete'), idle.stderr
    assert 'No such file' not in idle.stderr and 'syntax error' not in idle.stderr
    assert stop('--invalid').returncode == 2
    with subprocess.Popen([sys.executable, '-B', str(brain / 'webui.py')], cwd=checkout) as proc:
        try:
            checked = stop('--check')
            assert checked.returncode == 1 and str(proc.pid) in checked.stdout, checked.stdout + checked.stderr
            stopped = stop()
            assert stopped.returncode == 0, stopped.stderr
            assert proc.wait(timeout=5) == -signal.SIGTERM
            assert stop('--check').returncode == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


@linux_only
def test_grace_skips_stale_snapshot_entries_stopped_by_launcher(checkout):
    brain = _setup_launcher_checkout(checkout)
    with subprocess.Popen([sys.executable, '-B', str(checkout / 'launch.py'), '--no-browser'],
                          cwd=checkout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        try:
            deadline = time.monotonic() + 10
            while not (brain / 'ready').exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (brain / 'ready').is_file()
            procs = launch.list_processes()
            owned = launch.linux_owned(procs)
            assert len(owned) >= 2 and owned[proc.pid] == 'launcher'
            victims = launch.grace_cleanup(procs)
            assert victims == {proc.pid: 'launcher'}
            assert proc.wait(timeout=5) == 0
            assert (brain / 'stopped').is_file()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)
