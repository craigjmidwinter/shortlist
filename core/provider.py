"""One interface, Provider.complete(prompt) -> Completion, with two adapters.

Both are off until configured. With nothing configured, complete() raises ProviderOff
before any socket is opened or any process is spawned.

Configuration comes from the environment and <data>/provider.json:
  {"kind": "command", "argv": ["my-cli", "--print"], "timeout": 120, "max_bytes": 200000}
  {"kind": "api", "api": "anthropic" | "openai", "base_url": "...", "model": "..."}
Environment (names only): ANTHROPIC_API_KEY or OPENAI_API_KEY (the key),
SHORTLIST_PROVIDER_BASE_URL (the API address) and SHORTLIST_PROVIDER_MODEL (the model name); the older JOBKIT_* names
still work.
"""
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from core import appinfo, paths

DEFAULT_TIMEOUT = 120
DEFAULT_MAX_BYTES = 200 * 1024


class ProviderOff(Exception):
    """No provider is configured."""


class ProviderConfigError(Exception):
    """The provider configuration is not acceptable."""


class ProviderError(Exception):
    """The provider call failed (timeout, bad status, bad reply)."""


@dataclass
class Completion:
    text: str
    truncated: bool
    provider_kind: str


def provider_path():
    return paths.data_dir() / 'provider.json'


# ---- command argv refusal -------------------------------------------------

_BAD_FLAG = re.compile(
    r'tool|dangerous|yolo|full-?auto|approv|permission|edit|bypass|sandbox=danger|trust-all|auto-?run'
    r'|mcp|add-dir|settings|allow-all|allow-?all|yes-always|skip-permissions|plugin-dir|agents',
    re.I)
_BAD_VALUES = {'danger-full-access', 'bypasspermissions', 'acceptedits', 'dontask'}
# Config keys that turn off the sandbox or approvals, whether given as -c key=value, key=value or a bare value.
_BAD_CONFIG = re.compile(r'approval|sandbox|permission|danger|bypass|skip-permissions|trust|yolo', re.I)


_WRAPPERS = frozenset('sh bash zsh dash fish ksh csh cmd powershell pwsh env xargs npx nohup sudo doas start '
                      'wscript cscript mshta bunx uvx pipx deno timeout wsl osascript nice ionice setsid stdbuf '
                      'time watch'.split())
_YES_FLAGS = ('-y', '--yes', '--yolo', '--full-auto', '--auto-approve', '--force')
_SUFFIX = re.compile(r'\.(com|exe|cmd|bat|ps1|vbs|js)$')
# single-dash flag letters that run code from the command line or from standard input (where the prompt arrives)
_INLINE_LETTERS = {'python': 'cmi', 'node': 'epri', 'perl': 'eEMm',
                   'ruby': 'e', 'php': 'rRBEa'}
_INLINE_LONG = {'node': ('--eval', '--print', '--import', '--require', '--interactive', '--loader',
                           '--experimental-loader', '--inspect', '--inspect-brk', '--inspect-wait', '--inspect-port')}
_VALUE_LETTERS = {'python': 'WXQ'}


def _program(argv0):
    """The program's basename, lower case, as Windows would resolve it: trailing dots and spaces dropped,
    then the launcher suffixes. Quotes, control characters and 8.3 short names are refused."""
    if re.search(r'["\'`\x00-\x1f\x7f]', argv0):
        raise ProviderConfigError('The provider command name must not contain quote or control characters.')
    base = re.split(r'[\\/:]', argv0)[-1]
    name = base.rstrip('. ').lower()
    if not name:
        raise ProviderConfigError('The provider command name is empty after its path; name the CLI itself.')
    if re.search(r'~\d', name):
        raise ProviderConfigError('The provider command uses a Windows short (8.3) name; write the full name.')
    while True:
        short = _SUFFIX.sub('', name).rstrip('. ')
        if short == name or not short:
            return name
        name = short


BUILTIN_PROGRAMS = ('claude', 'llm', 'ollama', 'gemini', 'codex', 'aichat', 'sgpt')
EXTRA_ENV = appinfo.env_name('EXTRA_PROGRAMS')
_OLLAMA_NO = ('serve', 'pull', 'push', 'create', 'rm', 'cp', 'show', 'ps', 'stop')
_LLM_NO = ('install', 'uninstall', 'plugins', 'keys', 'logs', 'templates', 'tools')
_LOOSE_WORDS = ('shell', 'exec', 'tool', 'mcp', 'extension', 'yolo', 'sandbox=')


def _extra_programs():
    """Entries of SHORTLIST_EXTRA_PROGRAMS (or JOBKIT_EXTRA_PROGRAMS): (names, absolute paths). Set in the shell
    that starts the app; the HTTP routes never read or write it."""
    names, paths_ = set(), set()
    for item in appinfo.env('EXTRA_PROGRAMS', '').split(','):
        item = item.strip()
        if not item:
            continue
        try:
            if os.path.isabs(item):
                paths_.add(os.path.normcase(os.path.abspath(item.rstrip('. '))))
            elif not re.search(r'[\\/:]', item):
                names.add(_program(item))
        except ProviderConfigError:
            continue
    return names, paths_


def _allowed(argv0, prog):
    if prog in BUILTIN_PROGRAMS:
        return True
    names, paths_ = _extra_programs()
    if prog in names:
        return True
    return os.path.isabs(argv0) and os.path.normcase(os.path.abspath(argv0.rstrip('. '))) in paths_


def _subcommand(rest):
    return next((a for a in rest if not a.startswith('-')), None)


def _sandbox_values(rest):
    vals = []
    for i, a in enumerate(rest):
        low = a.lower()
        if low in ('-s', '--sandbox'):
            vals.append(rest[i + 1] if i + 1 < len(rest) else '')
        elif low.startswith(('-s=', '--sandbox=')):
            vals.append(a.split('=', 1)[1])
    return vals


def _check_per_program(prog, rest):
    if prog == 'ollama':
        sub = _subcommand(rest)
        if sub != 'run':
            raise ProviderConfigError('The provider command ollama is only allowed with the subcommand run, not %s.'
                                      % (sub or 'none'))
    elif prog == 'codex':
        if _subcommand(rest) != 'exec':
            raise ProviderConfigError('The provider command codex is only allowed with the subcommand exec.')
        if any(v != 'read-only' for v in _sandbox_values(rest)):
            raise ProviderConfigError('codex must run with --sandbox read-only, or without --sandbox.')
        for a in rest:
            if a.lower() in ('--full-auto', '--yolo') or a.lower().startswith('--dangerously'):
                raise ProviderConfigError('The provider command carries the flag %s, which skips confirmation; remove it.' % a)
    elif prog == 'llm':
        for a in rest:
            if a.lower() in _LLM_NO:
                raise ProviderConfigError('The provider command llm may not run its %s subcommand.' % a)
    elif prog in ('gemini', 'aichat', 'sgpt'):
        for i, a in enumerate(rest):
            if _restrictive(rest, i):
                continue
            if any(w in a.lower() for w in _LOOSE_WORDS):
                raise ProviderConfigError(
                    'The provider command %s carries %s, which can run tools, shells or extensions; remove it.' % (prog, a))


def _family(prog):
    if re.fullmatch(r'(python|pypy)w?[\d.]*|py', prog):
        return 'python'
    if prog in ('node', 'nodejs'):
        return 'node'
    for fam in ('perl', 'ruby', 'php'):
        if re.fullmatch(fam + r'[\d.]*', prog):
            return fam
    return None


def _check_program(argv):
    prog, rest = _program(argv[0]), argv[1:]
    if prog in _WRAPPERS:
        raise ProviderConfigError(
            'The provider command starts %s, a shell or launcher that can run anything; name the CLI itself.' % prog)
    fam = _family(prog)
    inline = False
    if fam:
        letters, longs = _INLINE_LETTERS[fam], _INLINE_LONG.get(fam, ())
        for a in rest:
            if a == '-':
                inline = True  # reads the program from standard input, which is the prompt
            elif a.startswith('--'):
                if (a.split('=', 1)[0] in longs or (fam == 'python' and a == '--command')
                        or (fam == 'node' and a.startswith('--inspect'))):
                    inline = True
            elif a.startswith('-'):
                for ch in a[1:]:
                    if ch in letters:
                        inline = True
                    if ch in _VALUE_LETTERS.get(fam, '') or inline:
                        break
            if inline:
                break
    elif prog == 'bun':
        inline = any(a in ('eval', 'x') for a in rest) or any(
            a in ('-e', '--eval') or a.startswith('--eval=') for a in rest if a.startswith('-'))
    if inline:
        raise ProviderConfigError('The provider command runs inline or dynamic code with %s; use a script file instead.' % prog)
    if not _allowed(argv[0], prog):
        raise ProviderConfigError(
            'The program %s is not on the list of known LLM CLIs (%s); to allow it, start the app with %s set to its '
            'name or full path.' % (prog, ', '.join(BUILTIN_PROGRAMS), EXTRA_ENV))
    _check_per_program(prog, rest)
    for i, a in enumerate(rest):
        low = a.lower()
        if low in _YES_FLAGS or low.startswith(('--dangerously', '--yes=', '--force=')):
            raise ProviderConfigError('The provider command carries the flag %s, which skips confirmation; remove it.' % a)
        val = None
        if low in ('-s', '--sandbox'):
            val = rest[i + 1].lower() if i + 1 < len(rest) else ''
        elif low.startswith(('-s=', '--sandbox=')):
            val = low.split('=', 1)[1]
        if val and ('write' in val or 'danger' in val):
            raise ProviderConfigError('The provider command carries the sandbox setting %s, which allows writes; remove it.' % a)


def _restrictive(rest, i):
    """True for the few tool/permission/mcp flags that only narrow what the CLI may do."""
    a = rest[i]
    nxt = rest[i + 1] if i + 1 < len(rest) else None
    if a == '--tools=':
        return True
    if a == '--tools':
        return nxt == ''
    if a in ('--disallowedTools', '--disallowed-tools') or a.startswith(('--disallowedTools=', '--disallowed-tools=')):
        return True
    if a == '--strict-mcp-config':
        return True
    if a == '--permission-mode':
        return nxt in ('default', 'plan')
    if a.startswith('--permission-mode='):
        return a.split('=', 1)[1] in ('default', 'plan')
    return False


def _check_tools_form(rest):
    """--tools may appear once, as '--tools' plus exactly one empty argument or as '--tools=' alone, and no
    bare word may follow it (that would be a tool name)."""
    seen = [i for i, a in enumerate(rest) if a == '--tools' or a.startswith('--tools=')]
    if not seen:
        return
    if len(seen) > 1:
        raise ProviderConfigError('The provider command repeats --tools; use it once, with an empty value.')
    i = seen[0]
    if rest[i] == '--tools':
        if i + 1 >= len(rest):
            raise ProviderConfigError('--tools needs an empty value after it (or write --tools= on its own).')
        if rest[i + 1] != '':
            raise ProviderConfigError('--tools must be followed by an empty value, not "%s"; that would allow tools.'
                                      % rest[i + 1].strip())
        j = i + 2
    elif rest[i] == '--tools=':
        j = i + 1
    else:
        raise ProviderConfigError('--tools must be empty; "%s" would allow tools.' % rest[i])
    if j < len(rest) and not rest[j].startswith('-'):
        raise ProviderConfigError('"%s" after --tools looks like a tool name; remove it.' % rest[j].strip())


def check_argv(argv):
    """Raise ProviderConfigError if argv is not a clean list or carries a tool, edit or approve flag.
    Conservative and advisory: it cannot know what an arbitrary program does. The control that matters is
    that provider.json can only be changed from this page on this machine."""
    if (not isinstance(argv, list) or not argv or not argv[0]
            or not all(isinstance(a, str) for a in argv)):
        raise ProviderConfigError('The provider command must be a non-empty list of strings, not one string.')
    _check_program(argv)
    rest = argv[1:]
    _check_tools_form(rest)
    flags = [a for i, a in enumerate(rest) if a.startswith('-') and not _restrictive(rest, i)]
    for a in flags:
        if _BAD_FLAG.search(a.split('=', 1)[0]) or 'sandbox=danger' in a.lower():
            raise ProviderConfigError(
                'The provider command carries the flag %s, which allows tools, edits or approvals; remove it.' % a)
    for i, a in enumerate(rest):
        if a.lower() in _BAD_VALUES:
            raise ProviderConfigError(
                'The provider command carries the setting %s, which allows tools, edits or approvals; remove it.' % a)
        if 'danger' in a.lower():
            raise ProviderConfigError(
                'The provider command carries %s, which allows tools, edits or approvals; remove it.' % a)
        prev = rest[i - 1] if i else ''
        # a config assignment (key=value) anywhere, or the value after -c / --config / --settings-style flags
        if not a.startswith('-') and (prev in ('-c', '--config', '--set', '--option') or '=' in a) and _BAD_CONFIG.search(a):
            raise ProviderConfigError(
                'The provider command carries the setting %s, which allows tools, edits or approvals; remove it.' % a)
    if any(a in ('-y', '--yes') for a in flags) and any(re.search(r'auto|approv|accept', a, re.I) for a in rest):
        raise ProviderConfigError('The provider command carries the flag -y with approve semantics; remove it.')
    return list(argv)


def check_base_url(base):
    """None when the API base URL is usable, else a plain sentence. https only; http only for this machine."""
    u = urllib.parse.urlsplit(base or '')
    try:
        host = (u.hostname or '').lower()
        u.port
    except ValueError:
        return 'The provider base URL is not valid.'
    if u.scheme == 'https' and host and not u.username and not u.password:
        return None
    if u.scheme == 'http' and host in ('127.0.0.1', 'localhost') and not u.username and not u.password:
        return None
    return 'The provider base URL must start with https:// (http:// is allowed only for 127.0.0.1 or localhost).'


# ---- process tree kill ----------------------------------------------------

_SECRET_WORDS = ('KEY', 'SECRET', 'TOKEN', 'PASS', 'PASSWORD', 'CREDENTIAL')
_KEEP_ENV = frozenset('PATH PATHEXT HOME USERPROFILE HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA TEMP TMP TMPDIR '
                      'SYSTEMROOT WINDIR COMSPEC SHELL TERM USER USERNAME LOGNAME LANG LANGUAGE TZ'.split())


def _is_secret_name(name):
    up = name.upper()
    if up in _KEEP_ENV or up.startswith('LC_'):
        return False
    if any(w in up for w in _SECRET_WORDS):
        return True
    return 'PAT' in up.split('_') or up.endswith('_PAT')


_USERINFO_URL = re.compile(r'[A-Za-z][A-Za-z0-9+.\-]*://[^/?#\s@]*@')


# Variables that make a child process load or run code before its own program starts.
_CODE_LOADING_ENV = frozenset((
    'NODE_OPTIONS', 'NODE_PATH', 'PYTHONSTARTUP', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONINSPECT', 'PERL5OPT', 'PERL5LIB',
    'RUBYOPT', 'RUBYLIB', 'BASH_ENV', 'ENV', 'LD_PRELOAD', 'LD_LIBRARY_PATH', 'JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS',
    'JDK_JAVA_OPTIONS', 'DOTNET_STARTUP_HOOKS', 'GIT_SSH_COMMAND', 'GIT_ASKPASS', 'PROMPT_COMMAND'))


def _is_secret_pair(name, value):
    up = name.upper()
    if up in _CODE_LOADING_ENV or up.startswith('DYLD_'):
        return True
    if up in _KEEP_ENV or up.startswith('LC_'):
        return False
    if _is_secret_name(name):
        return True
    if _USERINFO_URL.search(value):
        return True  # scheme://user:pass@host, whatever the variable is called
    return up.endswith(('_URL', '_URI', '_DSN')) and '@' in value.split('://', 1)[-1] and '://' in value


def child_env(environ=None):
    """The environment for a provider command: the current one without variables whose names suggest a key,
    secret, token, password, credential or personal access token, or whose value is a URL with userinfo
    (user:pass@host), or whose name ends in _URL, _URI or _DSN and whose value has an @ after ://, or that make a
    program load code at start (NODE_OPTIONS, LD_PRELOAD, PYTHONSTARTUP and similar). A short list of system names is
    always kept."""
    return {k: v for k, v in (os.environ if environ is None else environ).items() if not _is_secret_pair(k, v)}


def _make_job():
    """A Windows Job Object that kills every process in it when closed. None on any failure."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)

        class BASIC(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                        ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD),
                        ('SchedulingClass', wintypes.DWORD)]

        class IOC(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ('r', 'w', 'o', 'rb', 'wb', 'ob')]

        class EXT(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', BASIC), ('IoInfo', IOC), ('ProcessMemoryLimit', ctypes.c_size_t),
                        ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                        ('PeakJobMemoryUsed', ctypes.c_size_t)]

        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.CreateJobObjectW(None, None)
        if not h:
            return None
        info = EXT()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):  # ExtendedLimitInformation
            k.CloseHandle(h)
            return None
        return k, h
    except Exception:
        return None


def _popen(argv):
    kw = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=child_env())
    if os.name == 'nt':
        kw['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw['start_new_session'] = True
    proc = subprocess.Popen(argv, **kw)
    proc._job = None
    if os.name == 'nt':
        job = _make_job()
        if job:
            try:
                if job[0].AssignProcessToJobObject(job[1], int(proc._handle)):
                    proc._job = job
                else:
                    job[0].CloseHandle(job[1])
            except Exception:
                try:
                    job[0].CloseHandle(job[1])
                except Exception:
                    pass
    return proc


def _close_job(proc):
    job, proc._job = getattr(proc, '_job', None), None
    if job:
        try:
            job[0].CloseHandle(job[1])  # KILL_ON_JOB_CLOSE ends anything left behind
        except Exception:
            pass


def _kill_tree(proc):
    try:
        if os.name == 'nt':
            job = getattr(proc, '_job', None)
            if not (job and job[0].TerminateJobObject(job[1], 1)):
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def _numbers(timeout, max_bytes):
    try:
        t, m = float(timeout), int(max_bytes)
    except (ValueError, TypeError, OverflowError):
        raise ProviderConfigError('provider.json timeout and max_bytes must be numbers.')
    if not (0 < t < 1e6) or m <= 0:
        raise ProviderConfigError('provider.json timeout and max_bytes must be above zero.')
    return t, m


# ---- adapters -------------------------------------------------------------

class CommandProvider:
    kind = 'command'

    def __init__(self, argv, timeout=DEFAULT_TIMEOUT, max_bytes=DEFAULT_MAX_BYTES):
        self.argv = check_argv(argv)
        self.timeout, self.max_bytes = _numbers(timeout, max_bytes)

    def complete(self, prompt):
        proc = _popen(self.argv)
        buf = bytearray()
        over = threading.Event()

        def pump_out():
            while True:
                chunk = proc.stdout.read(8192)
                if not chunk:
                    return
                room = self.max_bytes - len(buf)
                buf.extend(chunk[:max(room, 0)])
                if len(chunk) > room:
                    over.set()
                    _kill_tree(proc)
                    return

        def pump_in():
            try:
                proc.stdin.write(prompt.encode('utf-8'))
                proc.stdin.close()
            except (OSError, ValueError):
                pass

        threads = [threading.Thread(target=pump_out, daemon=True),
                   threading.Thread(target=pump_in, daemon=True)]
        for t in threads:
            t.start()
        try:
            try:
                proc.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                proc.wait()
                raise ProviderError('The provider command did not finish in %g seconds and was stopped.' % self.timeout)
            threads[0].join(5)
            if proc.returncode != 0 and not over.is_set():
                raise ProviderError('The provider command exited with status %s.' % proc.returncode)
            return Completion(bytes(buf).decode('utf-8', 'replace'), over.is_set(), self.kind)
        finally:
            _close_job(proc)
            for t in threads:
                t.join(1)
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except Exception:
                    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError('The provider answered with a redirect, which is refused so the key is not sent elsewhere.')


class ApiProvider:
    kind = 'api'

    def __init__(self, api, base_url, model, key, timeout=DEFAULT_TIMEOUT, max_bytes=DEFAULT_MAX_BYTES, opener=None):
        if api not in ('anthropic', 'openai'):
            raise ProviderConfigError('The api setting must be "anthropic" or "openai".')
        bad = check_base_url(base_url)
        if bad:
            raise ProviderConfigError(bad)
        if not model:
            raise ProviderConfigError('The provider model name is not set.')
        if not key:
            raise ProviderConfigError('The provider key is not set in the environment.')
        self.api, self.base, self.model, self.key = api, base_url.rstrip('/'), model, key
        self.timeout, self.max_bytes = _numbers(timeout, max_bytes)
        self.opener = opener or urllib.request.build_opener(_NoRedirect)

    def _request(self, prompt):
        if self.api == 'anthropic':
            url = self.base + '/v1/messages'
            body = {'model': self.model, 'max_tokens': 4096, 'messages': [{'role': 'user', 'content': prompt}]}
            headers = {'x-api-key': self.key, 'anthropic-version': '2023-06-01'}
        else:
            url = self.base + '/chat/completions'
            body = {'model': self.model, 'messages': [{'role': 'user', 'content': prompt}]}
            headers = {'Authorization': 'Bearer ' + self.key}
        headers['Content-Type'] = 'application/json'
        return urllib.request.Request(url, json.dumps(body).encode('utf-8'), headers)

    def complete(self, prompt):
        try:
            with self.opener.open(self._request(prompt), timeout=self.timeout) as r:
                raw = r.read(self.max_bytes * 4 + 1)
            data = json.loads(raw.decode('utf-8'))
            if self.api == 'anthropic':
                text = ''.join(b.get('text', '') for b in data['content'] if b.get('type') == 'text')
            else:
                text = data['choices'][0]['message']['content']
        except urllib.error.HTTPError as e:
            raise ProviderError('The provider answered with status %s.' % e.code)
        except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError):
            raise ProviderError('The provider call failed or returned an unexpected reply.')
        raw_text = text.encode('utf-8')
        if len(raw_text) > self.max_bytes:
            return Completion(raw_text[:self.max_bytes].decode('utf-8', 'ignore'), True, self.kind)
        return Completion(text, False, self.kind)


# ---- configuration --------------------------------------------------------

def _read_config():
    p = provider_path()
    if not p.exists():
        return {}
    try:
        cfg = json.loads(p.read_text('utf-8'))
    except (OSError, ValueError):
        raise ProviderConfigError('provider.json is not valid JSON.')
    if not isinstance(cfg, dict):
        raise ProviderConfigError('provider.json must hold one JSON object.')
    return cfg


def load(opener=None):
    """Return the configured provider, or None when nothing is set. Opens nothing."""
    cfg = _read_config()
    env = os.environ
    kind = cfg.get('kind')
    timeout = cfg.get('timeout', DEFAULT_TIMEOUT)
    cap = cfg.get('max_bytes', DEFAULT_MAX_BYTES)
    if kind == 'command':
        return CommandProvider(cfg.get('argv'), timeout, cap)
    if kind not in (None, 'api'):
        raise ProviderConfigError('provider.json kind must be "command" or "api".')
    base = cfg.get('base_url') or appinfo.env('PROVIDER_BASE_URL', environ=env)
    model = cfg.get('model') or appinfo.env('PROVIDER_MODEL', environ=env)
    api = cfg.get('api')
    if api not in ('anthropic', 'openai'):
        api = 'anthropic' if env.get('ANTHROPIC_API_KEY') else ('openai' if env.get('OPENAI_API_KEY') else None)
    key = env.get('ANTHROPIC_API_KEY' if api == 'anthropic' else 'OPENAI_API_KEY') if api else None
    if not (key and base):
        if kind == 'api':
            raise ProviderConfigError('The api provider needs a key in the environment and a base URL.')
        return None
    return ApiProvider(api, base, model, key, timeout, cap, opener)


class Provider:
    """The one interface. Provider().complete(prompt) -> Completion."""

    def __init__(self, opener=None):
        self._opener = opener

    def configured(self):
        return load(self._opener) is not None

    def complete(self, prompt):
        adapter = load(self._opener)
        if adapter is None:
            raise ProviderOff('No provider is configured; set one in provider.json or the environment.')
        return adapter.complete(prompt)
