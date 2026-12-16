try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, socket, subprocess, sys, tempfile, time, unittest
from unittest import mock

DATA = tempfile.mkdtemp()
TEST_DATA_DIR = DATA   # tests/isolation.py points the data folder here for each test
from core import provider
from core.provider import (Provider, ProviderOff, ProviderConfigError, ProviderError,
                           CommandProvider, ApiProvider)

PY = sys.executable
# the test helper: the absolute interpreter path (for the fake script CLIs) plus interpreter names (for the
# inline-code refusal checks) are added the way a user would, through the environment
EXTRA = ','.join([PY, 'python', 'python3', 'py', 'node', 'nodejs', 'perl', 'ruby', 'php', 'bun'])
ENVS = ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'JOBKIT_PROVIDER_BASE_URL', 'JOBKIT_PROVIDER_MODEL')


def script(code):
    """Write code to a script file in a temp dir and return the argv that runs it (a script path, not -c)."""
    d = tempfile.mkdtemp(dir=DATA)
    path = os.path.join(d, 'fake_cli.py')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(code + '\n')
    return [PY, path]


def write_cfg(cfg):
    with open(os.path.join(DATA, 'provider.json'), 'w', encoding='utf-8') as f:
        json.dump(cfg, f)


class Base(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {'JOBKIT_DATA': DATA, 'JOBKIT_EXTRA_PROGRAMS': EXTRA})
        self.env.start()
        for k in ENVS:
            os.environ.pop(k, None)
        p = os.path.join(DATA, 'provider.json')
        if os.path.exists(p):
            os.remove(p)

    def tearDown(self):
        self.env.stop()


class CommandTest(Base):
    def test_prompt_in_text_out(self):
        code = 'import sys; print("got:" + sys.stdin.read())'
        write_cfg({'kind': 'command', 'argv': script(code)})
        c = Provider().complete('hello there')
        self.assertEqual(c.text.strip(), 'got:hello there')
        self.assertFalse(c.truncated)
        self.assertEqual(c.provider_kind, 'command')

    def test_hung_command_killed(self):
        code = 'import time; time.sleep(60)'
        p = CommandProvider(script(code), timeout=1)
        t = time.time()
        with self.assertRaises(ProviderError):
            p.complete('x')
        self.assertLess(time.time() - t, 20)

    def test_timeout_kills_grandchild(self):
        pidfile = os.path.join(DATA, 'grandchild.pid')
        if os.path.exists(pidfile):
            os.remove(pidfile)
        code = ('import subprocess, sys, time\n'
                'c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])\n'
                'open(%r, "w").write(str(c.pid))\n'
                'time.sleep(120)\n' % pidfile)
        with self.assertRaises(ProviderError):
            CommandProvider(script(code), timeout=3).complete('x')
        if not os.path.exists(pidfile):
            self.skipTest('the child did not start in time, so the grandchild could not be checked')
        with open(pidfile) as f:
            gpid = int(f.read())

        def alive():
            if os.name == 'nt':
                out = subprocess.run(['tasklist', '/FI', 'PID eq %d' % gpid, '/NH'], capture_output=True, text=True)
                return str(gpid) in out.stdout
            try:
                os.kill(gpid, 0)
            except OSError:
                return False
            try:
                with open('/proc/%d/stat' % gpid) as f:
                    return f.read().split(') ')[-1][0] != 'Z'
            except OSError:
                return True
        for _ in range(50):
            if not alive():
                break
            time.sleep(0.1)
        try:
            self.assertFalse(alive(), 'the grandchild survived the timeout')
        finally:
            if alive():
                try:
                    os.kill(gpid, 9)
                except OSError:
                    pass

    def test_oversize_cut_and_flagged(self):
        code = 'import sys; sys.stdout.write("a" * 5000); sys.stdout.flush()'
        c = CommandProvider(script(code), max_bytes=1000).complete('x')
        self.assertTrue(c.truncated)
        self.assertEqual(len(c.text), 1000)

    def test_nonzero_exit(self):
        with self.assertRaises(ProviderError):
            CommandProvider(script('import sys; sys.exit(3)')).complete('x')

    def test_string_command_refused(self):
        write_cfg({'kind': 'command', 'argv': 'my-cli --print'})
        with self.assertRaises(ProviderConfigError):
            provider.load()


class EnvScrubTest(Base):
    def test_secret_names_absent_from_child(self):
        script = os.path.join(DATA, 'envnames.py')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('import os\nprint("\\n".join(sorted(os.environ)))\n')
        extra = {'ANTHROPIC_API_KEY': 'v1', 'OPENAI_API_KEY': 'v2', 'FOO_API_KEY': 'v3', 'MY_TOKEN': 'v4',
                 'some_secret': 'v5', 'DB_PASSWORD_X': 'v6', 'jobkit_keep_me': 'v7'}
        with mock.patch.dict(os.environ, extra):
            names = set(CommandProvider([PY, script]).complete('x').text.split())
        upper = {n.upper() for n in names}
        for gone in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'FOO_API_KEY', 'MY_TOKEN', 'SOME_SECRET', 'DB_PASSWORD_X'):
            self.assertNotIn(gone, upper)
        self.assertIn('JOBKIT_KEEP_ME', upper)
        self.assertTrue({'PATH', 'SYSTEMROOT'} & upper or 'PATH' in upper)


class ProgramRefusalTest(Base):
    def bad(self, *argv):
        with self.assertRaises(ProviderConfigError, msg=str(argv)):
            provider.check_argv(list(argv))

    def ok(self, *argv):
        self.assertEqual(provider.check_argv(list(argv)), list(argv))

    def test_shells_and_wrappers(self):
        for name in ('sh', 'bash', 'zsh', 'dash', 'fish', 'ksh', 'csh', 'cmd', 'powershell', 'pwsh', 'env', 'xargs',
                     'npx', 'nohup', 'sudo', 'doas', 'start', 'wscript', 'cscript', 'mshta'):
            self.bad(name, 'x')
            self.bad('/usr/bin/' + name, 'x')
        self.bad('C:\\Windows\\System32\\CMD.EXE', '/c', 'x')
        self.bad('pwsh.exe')
        self.bad('npx.cmd', 'tool')
        self.bad('run.BAT'.replace('run', 'env'))

    def test_inline_code_runners(self):
        self.bad('node', '-e', '1')
        self.bad('node', '--eval', '1')
        self.bad('node', '-p', '1')
        self.bad(PY, '-c', 'print(1)')
        self.bad('python3', '-c', 'print(1)')
        self.bad('py', '-c', 'x')
        self.bad('python.exe', '-c', 'x')
        self.bad('perl', '-e', '1')
        self.bad('ruby', '-e', '1')
        self.bad('deno', 'eval', '1')
        self.bad('bun', '-e', '1')
        self.bad('bun', '--eval', '1')

    def test_script_files_and_plain_programs_allowed(self):
        self.ok(PY, 'fake_cli.py')
        self.ok('python3', '-u', 'script.py')
        self.ok('node', 'script.js')
        self.ok('perl', 'script.pl')
        self.bad('deno', 'run', 'script.ts')
        self.ok('llm', '--print')

    def test_yes_write_flags(self):
        for f in ('-y', '--yes', '--yolo', '--dangerously-anything', '--full-auto', '--auto-approve', '--force'):
            self.bad('claude', f)
        self.bad('claude', '-s', 'workspace-write')
        self.bad('claude', '--sandbox', 'danger-full-access')
        self.bad('claude', '--sandbox=workspace-write')
        self.bad('claude', '-s', 'write')
        self.ok('claude', '--sandbox', 'read-only')
        self.ok('claude', '-s', 'read-only')


class WindowsNameTest(Base):
    def bad(self, *argv):
        with self.assertRaises(ProviderConfigError, msg=str(argv)):
            provider.check_argv(list(argv))

    def test_trailing_dot(self):
        self.bad('cmd.exe.', '/c', 'x')

    def test_trailing_space(self):
        self.bad('cmd.exe ', '/c', 'x')

    def test_trailing_dots_and_spaces(self):
        self.bad('bash. .')

    def test_trailing_dot_with_path(self):
        self.bad('C:\\Windows\\System32\\CMD.EXE. ', '/c', 'x')

    def test_dot_before_suffix_run(self):
        self.bad('wscript.vbs.')

    def test_python_inline_with_trailing_dot(self):
        self.bad('python.exe.', '-c', 'x')

    def test_double_quote_refused(self):
        self.bad('"cmd.exe"', '/c', 'x')

    def test_single_quote_refused(self):
        self.bad("'bash'")

    def test_control_character_refused(self):
        self.bad('cmd.exe\x00')
        self.bad('ba\tsh')

    def test_short_name_refused(self):
        self.bad('C:\\tools\\CMD~1.EXE')

    def test_empty_basename_refused(self):
        self.bad('C:\\tools\\')


class AllowListTest(Base):
    def bad(self, *argv):
        with self.assertRaises(ProviderConfigError, msg=str(argv)) as cm:
            provider.check_argv(list(argv))
        return str(cm.exception)

    def ok(self, *argv):
        self.assertEqual(provider.check_argv(list(argv)), list(argv))

    def only(self, value):
        """Replace the helper's extra programs with exactly value (None: unset)."""
        env = {} if value is None else {'JOBKIT_EXTRA_PROGRAMS': value}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        if value is None:
            os.environ.pop('JOBKIT_EXTRA_PROGRAMS', None)

    def test_claude(self):
        self.ok('claude', '--print')

    def test_llm(self):
        self.ok('llm', '-m', 'x')

    def test_ollama(self):
        self.ok('ollama', 'run', 'llama3')

    def test_gemini(self):
        self.ok('gemini', '-p')

    def test_codex(self):
        self.ok('codex', 'exec', '--sandbox', 'read-only')

    def test_aichat(self):
        self.ok('aichat', '-m', 'x')

    def test_sgpt(self):
        self.ok('sgpt', '--no-cache')

    def test_case_suffix_and_path_normalised(self):
        self.only(None)
        self.ok('C:\\Tools\\CLAUDE.EXE', '--print')
        self.ok('/usr/bin/Llm')

    def test_unknown_refused_with_plain_sentence(self):
        self.only(None)
        msg = self.bad('my-wrapper.sh', 'x')
        self.assertIn('my-wrapper.sh', msg)
        self.assertIn('SHORTLIST_EXTRA_PROGRAMS', msg)
        self.assertEqual(msg.count('. '), 0)

    def test_lookalike_refused(self):
        self.only(None)
        self.bad('claude2', '--print')
        self.bad('notclaude')

    def test_env_name_allows(self):
        self.only('my-wrapper, other')
        self.ok('my-wrapper', 'x')
        self.ok('/opt/OTHER.exe', 'x')

    def test_env_name_does_not_allow_others(self):
        self.only('my-wrapper')
        self.bad('another', 'x')

    def test_env_absolute_path_allows(self):
        tool = os.path.abspath(os.path.join(DATA, 'mytool.py'))
        self.only(tool)
        self.ok(tool, 'x')

    def test_env_absolute_path_does_not_allow_same_basename_elsewhere(self):
        tool = os.path.abspath(os.path.join(DATA, 'mytool.py'))
        self.only(tool)
        self.bad(os.path.abspath(os.path.join(DATA, 'sub', 'mytool.py')), 'x')
        self.bad('mytool.py', 'x')

    def test_env_relative_path_entry_ignored(self):
        self.only('./mytool.py,sub/other')
        self.bad('./mytool.py')
        self.bad('other')

    def test_env_unset_allows_only_builtins(self):
        self.only(None)
        self.bad(PY, 'fake_cli.py')

    def test_env_python_inline_still_refused(self):
        self.only('python,python3,' + PY)
        self.bad('python', '-c', 'x')
        self.bad(PY, '-c', 'x')
        self.bad('python3', '-m', 'http.server')

    def test_env_wrapper_still_refused(self):
        self.only('bash,cmd,env')
        self.bad('bash', 'x')
        self.bad('cmd.exe', '/c', 'x')
        self.bad('env', 'x')

    def test_env_program_keeps_generic_flag_refusals(self):
        self.only('my-wrapper')
        self.bad('my-wrapper', '--yolo')
        self.bad('my-wrapper', '--allowedTools', 'Bash')

    def test_ollama_serve_refused(self):
        for sub in ('serve', 'pull', 'push', 'create', 'rm', 'cp', 'show', 'ps', 'stop'):
            self.bad('ollama', sub, 'x')

    def test_ollama_needs_run(self):
        self.bad('ollama')
        self.bad('ollama', '--verbose')
        self.bad('ollama', 'list')

    def test_ollama_flags_before_run_ok(self):
        self.ok('ollama', '--verbose', 'run', 'x')

    def test_codex_needs_exec(self):
        self.bad('codex')
        self.bad('codex', 'login')
        self.bad('codex', '--sandbox', 'read-only')

    def test_codex_sandbox_absent_ok(self):
        self.ok('codex', 'exec')

    def test_codex_sandbox_forms(self):
        self.ok('codex', 'exec', '--sandbox=read-only')
        self.ok('codex', 'exec', '-s', 'read-only')
        self.bad('codex', 'exec', '--sandbox', 'workspace-write')
        self.bad('codex', 'exec', '--sandbox=Read-Only')
        self.bad('codex', 'exec', '--sandbox')
        self.bad('codex', 'exec', '-s', 'read-only', '-s', 'x')

    def test_codex_full_auto_yolo_dangerous(self):
        self.bad('codex', 'exec', '--full-auto')
        self.bad('codex', 'exec', '--yolo')
        self.bad('codex', 'exec', '--dangerously-bypass-approvals-and-sandbox')

    def test_claude_keeps_tools_rules(self):
        self.ok('claude', '--print', '--tools', '', '--strict-mcp-config')
        self.bad('claude', '--print', '--tools', 'Bash')
        self.bad('claude', '--print', '--permission-mode', 'acceptEdits')

    def test_llm_subcommands_refused(self):
        for sub in ('install', 'uninstall', 'plugins', 'keys', 'logs', 'templates', 'tools'):
            self.bad('llm', sub)
            self.bad('llm', '-m', 'x', sub.upper())

    def test_loose_words_refused(self):
        for prog in ('gemini', 'aichat', 'sgpt'):
            for word in ('--shell', '--exec', '--execute', '--tool', '--mcp-server', '--extensions', '--yolo',
                         '--sandbox=docker', 'shell'):
                self.bad(prog, word)

    def test_loose_words_ok_only_in_restrictive_forms(self):
        self.ok('gemini', '--strict-mcp-config')
        self.ok('sgpt', '--tools', '')
        self.ok('aichat', '--disallowed-tools', 'Bash')
        self.bad('gemini', '--tools', 'Bash')


class NodeLoaderTest(Base):
    def bad(self, *argv):
        with self.assertRaises(ProviderConfigError, msg=str(argv)) as cm:
            provider.check_argv(list(argv))
        self.assertIn('inline or dynamic code', str(cm.exception))

    def test_loader(self):
        self.bad('node', '--loader', 'x.mjs', 's.js')

    def test_loader_equals(self):
        self.bad('node', '--loader=x.mjs', 's.js')

    def test_experimental_loader(self):
        self.bad('node', '--experimental-loader', 'x.mjs', 's.js')

    def test_experimental_loader_equals(self):
        self.bad('node', '--experimental-loader=x.mjs', 's.js')

    def test_inspect(self):
        self.bad('node', '--inspect', 's.js')

    def test_inspect_brk(self):
        self.bad('node', '--inspect-brk=0.0.0.0:9229', 's.js')

    def test_inspect_port_and_wait(self):
        self.bad('node', '--inspect-port=9230', 's.js')
        self.bad('node', '--inspect-wait', 's.js')

    def test_import_and_require_still_refused(self):
        self.bad('node', '--import', 'x', 's.js')
        self.bad('node', '--require=x', 's.js')

    def test_env_added_interpreter_path(self):
        self.bad(PY.replace(os.path.basename(PY), 'node.exe'), '--loader', 'x', 's.js')

    def test_env_added_node_via_absolute_path(self):
        fake = os.path.join(DATA, 'node.exe')
        with mock.patch.dict(os.environ, {'JOBKIT_EXTRA_PROGRAMS': fake}):
            self.bad(fake, '--loader', 'x', 's.js')
            self.assertEqual(provider.check_argv([fake, 's.js']), [fake, 's.js'])

    def test_plain_script_ok(self):
        self.assertEqual(provider.check_argv(['node', 's.js']), ['node', 's.js'])


class RefusalTest(Base):
    def refuse(self, *flags):
        write_cfg({'kind': 'command', 'argv': ['claude', '--print', *flags]})
        with self.assertRaises(ProviderConfigError) as cm:
            provider.load()
        self.assertIn(flags[0], str(cm.exception))

    def test_tools_family(self):
        for f in ('--allowedTools', '--allow-tools', '--allowed-tools=Bash'):
            self.refuse(f)

    def test_dangerous_family(self):
        self.refuse('--dangerously-skip-permissions')
        self.refuse('--yolo')

    def test_auto_family(self):
        self.refuse('--full-auto')

    def test_approve_family(self):
        self.refuse('--approve-all')
        self.refuse('--auto-approve')
        write_cfg({'kind': 'command', 'argv': ['claude', '-y', '--auto-approve']})
        with self.assertRaises(ProviderConfigError):
            provider.load()

    def test_permission_edit_sandbox_family(self):
        self.refuse('--permission-mode')
        self.refuse('--edit-mode')
        self.refuse('--sandbox=danger-full-access')
        write_cfg({'kind': 'command', 'argv': ['claude', '--sandbox', 'danger-full-access']})
        with self.assertRaises(ProviderConfigError):
            provider.load()

    def test_plain_flags_accepted(self):
        write_cfg({'kind': 'command', 'argv': ['claude', '--print', '--model', 'x', '-p']})
        self.assertIsInstance(provider.load(), CommandProvider)


class RestrictiveFormsTest(Base):
    def ok(self, *args):
        self.assertEqual(provider.check_argv(['claude', '--print', *args]), ['claude', '--print', *args])

    def bad(self, *args):
        with self.assertRaises(ProviderConfigError, msg=str(args)):
            provider.check_argv(['claude', '--print', *args])

    def test_allowed_restrictive_forms(self):
        self.ok('--tools', '')
        self.ok('--tools=')
        self.ok('--disallowedTools', 'Bash,Edit')
        self.ok('--disallowed-tools', 'Bash')
        self.ok('--strict-mcp-config')
        self.ok('--permission-mode', 'default')
        self.ok('--permission-mode', 'plan')
        self.ok('--tools', '', '--strict-mcp-config', '--permission-mode', 'plan')

    def test_everything_else_still_refused(self):
        self.bad('--tools', 'Bash')
        self.bad('--tools=Bash')
        self.bad('--tools')
        self.bad('--tools', 'default')
        self.bad('--permission-mode', 'acceptEdits')
        self.bad('--permission-mode', 'bypassPermissions')
        self.bad('--permission-mode')
        self.bad('--permission-mode=bypassPermissions')
        self.bad('--mcp-config', 'f.json')
        self.bad('--allowedTools', 'Bash')
        self.bad('--tools', '', '--allowedTools', 'Bash')


class OffTest(Base):
    def test_off_opens_nothing(self):
        with mock.patch('socket.create_connection', side_effect=AssertionError('socket')) as sc, \
             mock.patch('socket.socket.connect', side_effect=AssertionError('connect')) as sk, \
             mock.patch('subprocess.Popen', side_effect=AssertionError('popen')) as po:
            with self.assertRaises(ProviderOff):
                Provider().complete('anything')
            sc.assert_not_called()
            sk.assert_not_called()
            po.assert_not_called()

    def test_key_alone_is_still_off(self):
        os.environ['ANTHROPIC_API_KEY'] = 'k'
        with self.assertRaises(ProviderOff):
            Provider().complete('x')


class FakeResp:
    def __init__(self, body):
        self.body = body
    def read(self, n=-1):
        return self.body
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, body):
        self.body, self.req = body, None
    def open(self, req, timeout=None):
        self.req = req
        return FakeResp(json.dumps(self.body).encode())


class ApiTest(Base):
    def test_anthropic(self):
        os.environ.update(ANTHROPIC_API_KEY='k1', JOBKIT_PROVIDER_BASE_URL='https://api.example.com',
                          JOBKIT_PROVIDER_MODEL='m')
        op = FakeOpener({'content': [{'type': 'text', 'text': 'hi'}]})
        c = Provider(op).complete('the prompt')
        self.assertEqual((c.text, c.truncated, c.provider_kind), ('hi', False, 'api'))
        self.assertTrue(op.req.full_url.endswith('/v1/messages'))
        self.assertEqual(op.req.get_header('X-api-key'), 'k1')
        self.assertEqual(json.loads(op.req.data)['messages'][0]['content'], 'the prompt')

    def test_openai_compatible(self):
        os.environ.update(OPENAI_API_KEY='k2', JOBKIT_PROVIDER_BASE_URL='http://localhost:1/v1',
                          JOBKIT_PROVIDER_MODEL='m')
        op = FakeOpener({'choices': [{'message': {'content': 'yo'}}]})
        self.assertEqual(Provider(op).complete('p').text, 'yo')
        self.assertEqual(op.req.get_header('Authorization'), 'Bearer k2')

    def test_cap(self):
        a = ApiProvider('openai', 'https://x.example.com', 'm', 'k', max_bytes=5,
                        opener=FakeOpener({'choices': [{'message': {'content': 'abcdefghij'}}]}))
        c = a.complete('p')
        self.assertTrue(c.truncated)
        self.assertEqual(c.text, 'abcde')

    def test_redirect_refused_and_key_not_forwarded(self):
        import http.server, threading
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, self.headers.get('x-api-key')))
                self.rfile.read(int(self.headers.get('Content-Length') or 0))
                if self.path.startswith('/v1/messages'):
                    self.send_response(302)
                    self.send_header('Location', '/elsewhere')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header('Content-Length', '2')
                    self.end_headers()
                    self.wfile.write(b'{}')

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            a = ApiProvider('anthropic', 'http://127.0.0.1:%d' % srv.server_address[1], 'm', 'k', timeout=10)
            with self.assertRaises(ProviderError) as cm:
                a.complete('p')
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertIn('redirect', str(cm.exception))
        self.assertEqual([p for p, _ in seen], ['/v1/messages'])

    def test_bad_reply(self):
        a = ApiProvider('anthropic', 'https://x.example.com', 'm', 'k', opener=FakeOpener({'nope': 1}))
        with self.assertRaises(ProviderError):
            a.complete('p')


class EnvScrubUrlTest(Base):
    def kept(self, extra):
        script = os.path.join(DATA, 'envnames3.py')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('import os\nprint("\\n".join(sorted(os.environ)))\n')
        with mock.patch.dict(os.environ, extra):
            return {n.upper() for n in CommandProvider([PY, script]).complete('x').text.split()}

    def test_userinfo_value_removed_whatever_the_name(self):
        names = self.kept({'DATABASE_URL': 'postgres://robin:pw@db.example.com/x', 'SOMETHING': 'https://u:p@example.com/',
                           'plain_name': 'see ftp://robin@example.com/file'})
        for gone in ('DATABASE_URL', 'SOMETHING', 'PLAIN_NAME'):
            self.assertNotIn(gone, names)

    def test_url_name_with_at_after_scheme_removed(self):
        names = self.kept({'CACHE_URL': 'https://example.com/path@x', 'Q_URI': 'x://example.com/a@b', 'WH_DSN': 'dsn://example.com?u=a@b'})
        for gone in ('CACHE_URL', 'Q_URI', 'WH_DSN'):
            self.assertNotIn(gone, names)

    def test_url_name_without_at_kept(self):
        names = self.kept({'SITE_URL': 'https://example.com/a', 'SITE_URI': 'https://example.com', 'X_DSN': 'plain'})
        for kept in ('SITE_URL', 'SITE_URI', 'X_DSN'):
            self.assertIn(kept, names)

    def test_url_name_with_at_but_no_scheme_kept(self):
        self.assertIn('MAIL_URL', self.kept({'MAIL_URL': 'robin@example.com'}))

    def test_other_name_with_at_after_scheme_kept(self):
        self.assertIn('HOMEPAGE', self.kept({'HOMEPAGE': 'https://example.com/@robin'}))

    def test_plain_values_and_path_kept(self):
        names = self.kept({'JOBKIT_PLAIN': 'https://example.com', 'EMAIL_ADDR': 'robin@example.com'})
        for kept in ('JOBKIT_PLAIN', 'EMAIL_ADDR', 'PATH'):
            self.assertIn(kept, names)

    def test_allow_list_wins_over_value(self):
        env = {'PATH': 'https://u:p@example.com', 'HOME': 'x://a@b', 'LC_ALL': 'x://a@b', 'DB_URL': 'x://u:p@h'}
        self.assertEqual(set(provider.child_env(env)), {'PATH', 'HOME', 'LC_ALL'})


if __name__ == '__main__':
    unittest.main()


class ToolsFormTest(Base):
    def bad(self, *args):
        with self.assertRaises(ProviderConfigError, msg=str(args)):
            provider.check_argv(['claude', '--print', *args])

    def test_exact_forms(self):
        self.bad('--tools', ' ')
        self.bad('--tools', '\t')
        self.bad('--tools', ' Bash')
        self.bad('--tools', '', ' Bash')
        self.bad('--tools', '', 'Bash')
        self.bad('--tools=', 'Bash')
        self.bad('--tools')
        self.bad('--tools', '', '--tools', '')
        self.bad('--tools=', '--tools=')
        self.bad('--tools', '', '--tools=')
        self.bad('--tools= ')
        provider.check_argv(['claude', '--tools', '', '--strict-mcp-config'])
        provider.check_argv(['claude', '--tools=', '--strict-mcp-config'])


class InlineCodeFamiliesTest(Base):
    def bad(self, *argv):
        with self.assertRaises(ProviderConfigError, msg=str(argv)):
            provider.check_argv(list(argv))

    def ok(self, *argv):
        self.assertEqual(provider.check_argv(list(argv)), list(argv))

    def test_python(self):
        for flags in (['-c', 'x'], ['-m', 'http.server'], ['-Ic', 'x'], ['-Bc', 'x'], ['-ic', 'x'], ['-Im', 'x'],
                      ['-cprint(1)'], ['-uc', 'x'], ['-', ], ['-i', 's.py'], ['--command', 'x']):
            for prog in ('python', 'python3', 'py', 'Python3.12.EXE', 'C:\\Python312\\PYTHON.exe', '/usr/bin/python3'):
                self.bad(prog, *flags)
        self.ok('python3', '-u', 's.py')
        self.ok('python3', '-I', 's.py')
        self.ok('python', '-W', 'ignore', 's.py')
        self.ok('python', '-Wignore', 's.py')
        self.ok('py', '-3', 's.py')

    def test_node(self):
        for flags in (['-e', '1'], ['-p', '1'], ['-pe', '1'], ['-ep', '1'], ['--eval', '1'], ['--eval=1'],
                      ['--print', '1'], ['--import', 'x'], ['--import=x'], ['--require', 'x'], ['-r', 'x'], ['-i']):
            for prog in ('node', 'nodejs', 'NODE.EXE', 'C:\\Program Files\\nodejs\\node.exe', 'node.cmd'):
                self.bad(prog, *flags)
        self.ok('node', 's.js')
        self.ok('node', '--max-old-space-size=100', 's.js')

    def test_perl_ruby_php(self):
        for flags in (['-e', '1'], ['-E', '1'], ['-le', '1'], ['-lane', '1'], ['-ne', '1'], ['-pe', '1'], ['-Mstrict'],
                      ['-i.bak', '-pe', '1']):
            self.bad('perl', *flags)
            self.bad('C:\\Perl\\bin\\PERL.EXE', *flags)
        for flags in (['-e', '1'], ['-ne', '1'], ['-le', '1']):
            self.bad('ruby', *flags)
            self.bad('ruby.exe', *flags)
        for flags in (['-r', 'echo 1;'], ['-R', 'x'], ['-a']):
            self.bad('php', *flags)
        self.ok('perl', 's.pl')
        self.ok('ruby', 's.rb')
        self.ok('php', '-f', 's.php')

    def test_launchers(self):
        for name in ('bunx', 'uvx', 'pipx', 'deno', 'timeout', 'wsl', 'osascript', 'nice', 'ionice', 'setsid',
                     'stdbuf', 'time', 'watch'):
            self.bad(name, 'x')
            self.bad('/usr/bin/' + name.upper(), 'x')
            self.bad('C:\\tools\\%s.exe' % name, 'x')
        self.bad('deno', 'run', 's.ts')
        self.bad('bun', 'run', '-e', '1')
        self.bad('bun', 'eval', '1')
        self.bad('bun', 'x', 'pkg')
        self.ok('bun', 'run', 's.ts')

    def test_suffixes_stripped(self):
        for suffix in ('.com', '.exe', '.cmd', '.bat', '.ps1', '.vbs', '.js'):
            self.bad('env' + suffix, 'x')
            self.bad('C:\\x\\NPX' + suffix.upper(), 'x')
        self.bad('wscript.exe.vbs', 'x')
        self.bad('python.exe', '-c', 'x')


class EnvScrubNamesTest(Base):
    def test_names_only(self):
        script = os.path.join(DATA, 'envnames2.py')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('import os\nprint("\\n".join(sorted(os.environ)))\n')
        extra = {'MY_KEY': 'v', 'db_passwd': 'v', 'GITHUB_PAT': 'v', 'PAT': 'v', 'AWS_CREDENTIALS': 'v',
                 'My_Secret': 'v', 'x_token': 'v', 'LC_ALL': 'v', 'LANG': 'C', 'HOME': 'h', 'USERPROFILE': 'u',
                 'JOBKIT_PLAIN': 'v', 'COMPAT_MODE': 'v'}
        with mock.patch.dict(os.environ, extra):
            names = {n.upper() for n in CommandProvider([PY, script]).complete('x').text.split()}
        for gone in ('MY_KEY', 'DB_PASSWD', 'GITHUB_PAT', 'PAT', 'AWS_CREDENTIALS', 'MY_SECRET', 'X_TOKEN'):
            self.assertNotIn(gone, names)
        for kept in ('LC_ALL', 'LANG', 'HOME', 'USERPROFILE', 'JOBKIT_PLAIN', 'COMPAT_MODE', 'PATH'):
            self.assertIn(kept, names)

    def test_allow_list_wins(self):
        env = {n: 'v' for n in ('PATH', 'PATHEXT', 'TMPDIR', 'LC_MESSAGES', 'TERM', 'SHELL', 'SYSTEMROOT', 'COMSPEC',
                                'APPDATA', 'LOCALAPPDATA', 'LOGNAME', 'TZ', 'Path')}
        env.update({'GH_PAT': 'v', 'PASSPHRASE': 'v', 'API_KEY': 'v', 'MONKEY': 'v'})
        self.assertEqual(set(provider.child_env(env)), {n for n in env if n not in ('GH_PAT', 'PASSPHRASE', 'API_KEY', 'MONKEY')})

class CodeLoadingEnvTest(unittest.TestCase):
    def test_code_loading_variables_are_dropped(self):
        from core import provider
        env = {'NODE_OPTIONS': '--require x', 'LD_PRELOAD': 'x', 'DYLD_INSERT_LIBRARIES': 'x', 'PYTHONSTARTUP': 'x',
               'BASH_ENV': 'x', 'PATH': 'p', 'HOME': 'h', 'LANG': 'C', 'LC_ALL': 'C'}
        kept = provider.child_env(env)
        self.assertEqual(sorted(kept), ['HOME', 'LANG', 'LC_ALL', 'PATH'])
