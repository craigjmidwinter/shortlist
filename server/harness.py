"""Find the person's own agent CLI and offer the safe preset the provider rules already allow; test the saved provider.

Detection runs `<cli> --help` and nothing else: no model call, no login check. No configuration or credential file
of any CLI is opened here. The preset is only offered: the page saves it through PUT /api/provider, so
core.provider.check_argv stays the one place that decides what may run.
"""
import shutil
import subprocess
import time

from core import provider as provider_mod

HELP_TIMEOUT = 8      # seconds for `<cli> --help`
HELP_BYTES = 200_000
TEST_TIMEOUT = 60     # seconds for the one tiny test prompt
TEST_PROMPT = 'Reply with the single word OK and nothing else.'
REPLY_CHARS = 300

# `needs`: words the CLI's own --help must list for the preset to be expected to work.
CLIS = (
    {'id': 'claude', 'label': 'Claude Code', 'program': 'claude',
     'args': ['-p', '--tools', '', '--strict-mcp-config'], 'needs': ('--tools', '--strict-mcp-config')},
    {'id': 'codex', 'label': 'Codex', 'program': 'codex',
     'args': ['exec', '--sandbox', 'read-only'], 'needs': ('exec', '--sandbox')},
)


def _help(path):
    """(ran, text) of `<path> --help`. Standard input is closed; the environment carries no key-like variable."""
    try:
        r = subprocess.run([path, '--help'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=HELP_TIMEOUT, env=provider_mod.child_env())
    except (OSError, subprocess.SubprocessError):
        return False, ''
    return r.returncode == 0, r.stdout[:HELP_BYTES].decode('utf-8', 'replace')


def detect(which=shutil.which, run_help=_help):
    """One entry per known CLI: {id, label, found, path, runs, argv, usable, note}."""
    out = []
    for c in CLIS:
        path = which(c['program'])
        row = {'id': c['id'], 'label': c['label'], 'found': bool(path), 'path': path or '', 'runs': False,
               'argv': [], 'usable': False, 'note': ''}
        if not path:
            row['note'] = '%s was not found on the PATH.' % c['program']
            out.append(row)
            continue
        ran, text = run_help(path)
        row['runs'] = ran
        argv = [path] + list(c['args'])
        try:
            provider_mod.check_argv(argv)
        except provider_mod.ProviderConfigError as e:
            row['note'] = str(e)
            out.append(row)
            continue
        row['argv'] = argv
        if not ran:
            row['note'] = '%s was found but its --help did not run.' % c['program']
        else:
            row['usable'] = True
            missing = [n for n in c['needs'] if n not in text]
            if missing:
                row['note'] = 'Its --help does not list %s, so check it with Test connection.' % ', '.join(missing)
        out.append(row)
    return out


def test_connection():
    """(status code, body). Sends one tiny prompt through the saved provider and reports the reply or the error."""
    try:
        ad = provider_mod.load()
    except provider_mod.ProviderConfigError as e:
        return 409, {'ok': False, 'error': str(e), 'settings': 'provider'}
    if ad is None:
        return 409, {'ok': False, 'error': 'No provider is set.', 'settings': 'provider'}
    ad.timeout = min(ad.timeout, TEST_TIMEOUT)
    t0 = time.monotonic()
    try:
        done = ad.complete(TEST_PROMPT)
    except provider_mod.ProviderOff:
        return 409, {'ok': False, 'error': 'No provider is set.', 'settings': 'provider'}
    except provider_mod.ProviderError as e:
        return 200, {'ok': False, 'kind': ad.kind, 'error': str(e)}
    except OSError:
        return 200, {'ok': False, 'kind': ad.kind,
                     'error': 'The provider command could not be started. Check that the program is installed.'}
    reply = done.text.strip()
    if not reply:
        return 200, {'ok': False, 'kind': ad.kind, 'error': 'The provider ran but sent back an empty reply.'}
    return 200, {'ok': True, 'kind': ad.kind, 'reply': reply[:REPLY_CHARS],
                 'seconds': round(time.monotonic() - t0, 1)}
