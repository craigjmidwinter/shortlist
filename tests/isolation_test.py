"""tests/isolation.py: every test module loads it first, and a data folder exported under either name is never
touched by a test."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, subprocess, sys, tempfile, textwrap, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class EveryModuleLoadsIt(unittest.TestCase):
    def test_every_test_module_loads_the_isolation_before_anything_else(self):
        import ast
        for path in sorted((ROOT / 'tests').glob('*_test.py')):
            with self.subTest(module=path.name):
                body = ast.parse(path.read_text('utf-8')).body
                if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant):
                    body = body[1:]
                first = body[0]
                self.assertIsInstance(first, ast.Try, 'the isolation import must come first')
                self.assertEqual(ast.unparse(first.body[0]), 'from tests import isolation')
                self.assertEqual(ast.unparse(first.handlers[0].body[0]), 'import isolation')


class Isolation(unittest.TestCase):
    def test_no_setting_reaches_a_test_and_the_data_folder_is_temporary(self):
        left = [k for k in os.environ if k.upper().startswith(('SHORTLIST_', 'JOBKIT_')) and k not in isolation.PASS_THROUGH]
        self.assertEqual(left, ['JOBKIT_DATA'])
        from core import paths
        here = paths.data_dir()
        self.assertTrue(here.parent.name.startswith('shortlist-test-'), here)
        self.assertTrue(str(here).startswith(tempfile.gettempdir()))

    def test_each_test_gets_a_fresh_folder(self):
        from core import paths
        (paths.data_dir() / 'left-over').write_text('x', 'utf-8')
        os.environ['SHORTLIST_LEAK'] = '1'   # put back after this test

    def test_each_test_gets_a_fresh_folder_2(self):
        from core import paths
        self.assertFalse((paths.data_dir() / 'left-over').exists())
        self.assertNotIn('SHORTLIST_LEAK', os.environ)

    def test_with_no_data_setting_the_default_is_under_a_temporary_home(self):
        from core import paths
        os.environ.pop('JOBKIT_DATA', None)
        os.environ.pop('SHORTLIST_DATA', None)
        got = paths.data_dir()
        self.assertTrue(str(got).startswith(tempfile.gettempdir()), got)
        test_root = Path(os.environ['HOME']).parent   # this test's own temporary folder
        self.assertTrue(test_root.name.startswith('shortlist-test-'), test_root)
        self.assertIn(test_root, got.parents)
        self.assertFalse(str(got).startswith(str(ROOT)))   # never the checkout's own data folder
        self.assertEqual(got.name, 'shortlist')
        for name in ('HOME', 'XDG_DATA_HOME'):
            self.assertTrue(os.environ[name].startswith(tempfile.gettempdir()), name)

    def test_the_sandbox_switch_survives_and_a_data_setting_does_not(self):
        """Export both sandbox names, SHORTLIST_DATA and another setting, then look from inside a test."""
        with tempfile.TemporaryDirectory() as root:
            probe_dir = Path(root) / 'probe'
            probe_dir.mkdir()
            (probe_dir / 'envprobe_test.py').write_text(textwrap.dedent('''
                import json, os, sys, unittest
                sys.path.insert(0, %r)
                from tests import isolation
                from core import appinfo, paths

                class Probe(unittest.TestCase):
                    def test_env(self):
                        print('ENV ' + json.dumps({
                            'names': sorted(k for k in os.environ if k.startswith(('SHORTLIST_', 'JOBKIT_'))),
                            'sandbox': appinfo.env('BROWSER_NO_SANDBOX'),
                            'data': str(paths.data_dir())}))
            ''' % str(ROOT)), 'utf-8')
            real = str(Path(root) / 'real-data')
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('SHORTLIST_', 'JOBKIT_'))}
            env.update(SHORTLIST_BROWSER_NO_SANDBOX='1', JOBKIT_BROWSER_NO_SANDBOX='1', SHORTLIST_DATA=real,
                       SHORTLIST_TOKEN='t', PYTHONPATH=str(probe_dir))
            out = subprocess.run([sys.executable, '-m', 'unittest', 'envprobe_test'], cwd=str(ROOT), env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            seen = json.loads(next(l for l in out.stdout.splitlines() if l.startswith('ENV '))[4:])
            self.assertEqual(seen['names'], ['JOBKIT_BROWSER_NO_SANDBOX', 'JOBKIT_DATA', 'SHORTLIST_BROWSER_NO_SANDBOX'])
            self.assertEqual(seen['sandbox'], '1')
            self.assertNotEqual(seen['data'], real)
            self.assertFalse(Path(real).exists())

    def test_scrub_keeps_only_the_pass_through_names(self):
        env = {'SHORTLIST_BROWSER_NO_SANDBOX': '1', 'JOBKIT_BROWSER_NO_SANDBOX': '1', 'SHORTLIST_DATA': 'x',
               'JOBKIT_DATA': 'y', 'JOBKIT_TOKEN': 't', 'shortlist_port': '1', 'PATH': '/bin'}
        isolation.scrub(env)
        self.assertEqual(sorted(env), ['JOBKIT_BROWSER_NO_SANDBOX', 'PATH', 'SHORTLIST_BROWSER_NO_SANDBOX'])

    def test_an_exported_data_folder_is_never_touched(self):
        """Export SHORTLIST_DATA (then JOBKIT_DATA) to a stand-in for a real folder and run data-writing tests: one
        of the suite's own that pins only JOBKIT_DATA, one that uses TEST_DATA_DIR, and one that pins nothing. The
        stand-in must be unchanged."""
        with tempfile.TemporaryDirectory() as real_root:
            real = Path(real_root) / 'real-data'
            real.mkdir()
            (real / 'profile.json').write_text('{"keep": true}', 'utf-8')
            before = sorted(p.name for p in real.iterdir())
            probe_dir = Path(real_root) / 'probe'
            probe_dir.mkdir()
            (probe_dir / 'probe_test.py').write_text(textwrap.dedent('''
                import sys, unittest
                sys.path.insert(0, %r)
                from tests import isolation
                from core import paths, postings
                from sources.base import Posting

                class Probe(unittest.TestCase):
                    def test_writes_through_the_app_with_nothing_pinned(self):
                        postings.add(Posting('paste', 'a', 'Example Corp', 'Engineer', '', '', 'Build things', ''), 'paste')
                        print('WROTE', paths.data_dir())
            ''' % str(ROOT)), 'utf-8')
            for name in ('SHORTLIST_DATA', 'JOBKIT_DATA'):
                with self.subTest(exported=name):
                    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('SHORTLIST_', 'JOBKIT_'))}
                    env[name] = str(real)
                    env['PYTHONPATH'] = str(probe_dir)
                    out = subprocess.run([sys.executable, '-m', 'unittest', 'probe_test', 'tests.track_test',
                                          'tests.server_test'], cwd=str(ROOT), env=env, capture_output=True,
                                         text=True, timeout=300)
                    self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                    wrote = [l for l in out.stdout.splitlines() if l.startswith('WROTE ')]
                    self.assertTrue(wrote, out.stdout + out.stderr)
                    self.assertNotIn(str(real), wrote[0])
                    self.assertEqual(sorted(p.name for p in real.iterdir()), before)
                    self.assertEqual(json.loads((real / 'profile.json').read_text('utf-8')), {'keep': True})



if __name__ == '__main__':
    unittest.main()
