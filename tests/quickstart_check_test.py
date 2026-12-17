"""tools/quickstart_check.py stops the server it started, and the server's children, on every exit path: a pass, a
failed check, an exception, a signal to the checker, a second TERM during cleanup and a signal right after launch. A stand-in server (a shell that starts a child, like
`npm start` -> sh -> python3 server/app.py) records its child's pid; each test then asserts no process is left."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import quickstart_check as qc  # noqa: E402

CHILD = ('import os, sys, time, subprocess; '
         'c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"]); '
         'open(sys.argv[1], "w").write("%d %d" % (os.getpid(), c.pid)); time.sleep(120)')


def gone(pid, wait=10):
    """True once the process has ended (a zombie waiting for its reaper counts as ended)."""
    end = time.time() + wait
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        try:
            if Path('/proc/%d/stat' % pid).read_text().split(')')[-1].split()[0] == 'Z':
                return True
        except OSError:
            return True
        time.sleep(0.1)
    return False


@unittest.skipIf(os.name == 'nt', 'process groups are POSIX')
class StopsEverything(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.pids = Path(d.name) / 'pids'
        self.cmd = '%s -c %s %s' % (sys.executable, _q(CHILD), self.pids)
        self.leftover = []
        self.addCleanup(self.kill_leftovers)

    def kill_leftovers(self):
        for pid in self.leftover:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def started(self):
        end = time.time() + 20
        while time.time() < end:
            if self.pids.exists() and len(self.pids.read_text().split()) == 2:
                pids = [int(x) for x in self.pids.read_text().split()]
                self.leftover += pids
                return pids
            time.sleep(0.05)
        self.fail('the stand-in server never started')

    def assert_all_gone(self, pids):
        for pid in pids:
            self.assertTrue(gone(pid), 'process %d was left running' % pid)

    def test_stop_ends_the_shell_the_server_and_its_child(self):
        proc = qc.launch(self.cmd, None, dict(os.environ))
        pids = self.started() + [proc.pid]
        qc.stop(proc)
        self.assert_all_gone(pids)
        qc.stop(proc)   # twice is harmless

    def test_a_child_that_ignores_term_is_killed(self):
        stubborn = CHILD.replace('time.sleep(120)"]', 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"]')
        proc = qc.launch('%s -c %s %s' % (sys.executable, _q(stubborn), self.pids), None, dict(os.environ))
        pids = self.started()
        time.sleep(0.3)
        qc.stop(proc, grace=1)
        self.assert_all_gone(pids)

    def run_check(self, fake_get):
        real = qc.launch
        with mock.patch.object(qc, 'launch', lambda cmd, cwd, env: real(self.cmd, cwd, env)), \
                mock.patch.object(qc, 'get', fake_get):
            return qc.check(False)

    def test_a_failed_check_stops_the_server(self):
        why = self.run_check(lambda url, headers=None: (self.started(), (500, ''))[1])
        self.assertIn('/api/health did not answer ok', why)
        self.assert_all_gone(self.leftover)

    def test_an_exception_stops_the_server(self):
        def boom(url, headers=None):
            self.started()
            raise RuntimeError('the check broke')
        with self.assertRaises(RuntimeError):
            self.run_check(boom)
        self.assert_all_gone(self.leftover)

    def test_a_signal_to_the_checker_stops_the_server(self):
        script = textwrap.dedent('''
            import sys, time
            sys.path.insert(0, %r)
            import quickstart_check as qc
            from unittest import mock
            real = qc.launch
            for name in ('SIGTERM', 'SIGHUP', 'SIGINT'):
                qc.signal.signal(getattr(qc.signal, name), qc._exit_on_signal)
            def slow(url, headers=None):
                time.sleep(120)
            with mock.patch.object(qc, 'launch', lambda cmd, cwd, env: real(%r, cwd, env)), mock.patch.object(qc, 'get', slow):
                qc.check(False)
        ''') % (str(ROOT / 'tools'), self.cmd)
        checker = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.leftover.append(checker.pid)
        pids = self.started()
        time.sleep(0.5)   # the checker is now waiting on the stand-in server
        checker.send_signal(signal.SIGTERM)
        self.assertEqual(checker.wait(30), 128 + signal.SIGTERM)
        self.assert_all_gone(pids)

    def checker(self, body):
        """A checker process with main's signal handlers, running check() against the stand-in server; `body` is
        extra setup run before check()."""
        script = textwrap.dedent('''
            import os, sys, time
            sys.path.insert(0, %r)
            import quickstart_check as qc
            from unittest import mock
            real = qc.launch
            for name in qc.EXIT_SIGNALS:
                qc.signal.signal(getattr(qc.signal, name), qc._exit_on_signal)
            def slow(url, headers=None):
                time.sleep(120)
            launch = lambda cmd, cwd, env: real(%r, cwd, env)
        ''') % (str(ROOT / 'tools'), self.cmd) + textwrap.dedent(body) + textwrap.dedent('''
            with mock.patch.object(qc, 'launch', launch), mock.patch.object(qc, 'get', slow):
                qc.check(False)
        ''')
        proc = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.leftover.append(proc.pid)
        return proc

    def test_a_second_term_during_cleanup_still_stops_everything(self):
        # the child ignores TERM, so cleanup waits out the grace and then KILLs: the second TERM lands in that wait
        stubborn = CHILD.replace('time.sleep(120)"]', 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"]')
        self.cmd = '%s -c %s %s' % (sys.executable, _q(stubborn), self.pids)
        mark = self.pids.with_name('stopping')
        proc = self.checker('''
            orig = qc.stop
            def stop(p, grace=3):
                open(%r, 'w').write('1')
                return orig(p, grace)
            qc.stop = stop
        ''' % str(mark))
        pids = self.started()
        time.sleep(0.5)
        proc.send_signal(signal.SIGTERM)
        end = time.time() + 20
        while not mark.exists() and time.time() < end:
            time.sleep(0.05)
        self.assertTrue(mark.exists(), 'cleanup never started')
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)   # the second TERM, while the group is being stopped
        self.assertEqual(proc.wait(30), 128 + signal.SIGTERM)
        self.assert_all_gone(pids)

    def test_a_signal_right_after_launch_still_stops_everything(self):
        # the signal arrives the moment the server is up, before check() has kept its handle
        proc = self.checker('''
            def launch(cmd, cwd, env):
                p = real(%r, cwd, env)
                end = time.time() + 20
                while time.time() < end and not (os.path.exists(%r) and len(open(%r).read().split()) == 2):
                    time.sleep(0.05)
                os.kill(os.getpid(), qc.signal.SIGTERM)
                return p
        ''' % (self.cmd, str(self.pids), str(self.pids)))
        pids = self.started()
        self.assertEqual(proc.wait(30), 128 + signal.SIGTERM)
        self.assert_all_gone(pids)


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


if __name__ == '__main__':
    unittest.main()
