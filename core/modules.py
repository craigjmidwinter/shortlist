"""Optional modules: a registry, a default-off config and the one switch module code must ask.

Every module is OFF until the user turns it on through the Modules screen. Turning one on needs BOTH the
config key and a recorded confirmation: the confirm screen asks for the exact text (`confirm_text`), the
user ticks 'I understand', and `enable` stores the module id, the time and a hash of the text they saw.
Changing a module's text later makes the old confirmation stale, so the module is off until confirmed again.
Module code decides whether to run ONLY with `is_enabled(id)` and guards every entry point with
`require_enabled(id)`. Nothing else here starts a module, opens a mailbox or makes a network call.
"""
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import paths

NONCE_TTL = 15 * 60  # seconds a confirm screen's nonce stays good
_lock = threading.Lock()
_nonces = {}  # nonce -> (module id, text hash, issued monotonic time); in memory only, single use

NOT_BUILT = 'Not yet available in this build: turning it on records your choice, but nothing runs yet.'

REGISTRY = {
    'mail-triage': {
        'title': 'Mail triage',
        'description': 'Reads a mail folder on this computer (a folder of .eml files, a Maildir or an mbox) and proposes a '
                       'status change for postings you are tracking, for example a rejection or an interview invite. '
                       'You confirm each proposal in the app.',
        'risk': 'It reads your saved mail on disk, so message text is processed locally. It never sends, deletes, '
                'moves or marks mail, and it holds no mail password. Text in a message is untrusted: it is shown '
                'escaped and cut short, and it is never followed as an instruction.',
        'needs_confirm': True,
        'available': True,
    },
    'scraper-indeed': {
        'title': 'Scraper: Indeed',
        'description': 'Searches the Indeed job pages for postings that match your searches and adds them to your '
                       'shortlist like any other source, at a slow pace and without logging in.',
        'risk': 'The terms of this site forbid automated access. If you turn this on, you take on that risk for your own '
                'account and your own network address, and you are responsible for the site terms. The site may '
                'block you. A block or CAPTCHA page stops the run.',
        'needs_confirm': True,
        'available': True,
    },
    'interview-prep': {
        'title': 'Interview prep',
        'description': 'Makes a prep session for one interview from a posting you track, the rounds you recorded '
                       'for it, and a recruiter email or format notes you paste. Your provider proposes likely '
                       'questions, each with an answer to study, why it is likely, the concepts it needs and a '
                       'diagram outline. Sessions are saved in your data folder, readable only by you.',
        'risk': 'The posting, the rounds and the text you paste are sent to the provider you set, like a tailored '
                'resume is; nothing else is called and no audio is used. Pasted text is untrusted: it is sent as '
                'data and shown back as plain text. Answers are about the topic, not about you: anything written '
                'as your own experience is dropped and marked as needing a real example.',
        'needs_confirm': True,
        'available': True,
    },
}


class ModuleError(ValueError):
    """A plain-English problem with a modules request. `code` is 404 for an unknown module, else 422."""
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


class ModuleOff(RuntimeError):
    """Raised by require_enabled when a module is not turned on."""


def path():
    return paths.data_dir() / 'modules.json'


def _check(module_id):
    if not isinstance(module_id, str) or module_id not in REGISTRY:
        raise ModuleError('Unknown module. Known modules: %s.' % ', '.join(REGISTRY), 404)
    return module_id


def confirm_text(module_id):
    """The exact text the confirm screen shows for this module."""
    m = REGISTRY[_check(module_id)]
    parts = ['%s: %s' % (m['title'], m['description']), 'Risk: %s' % m['risk']]
    if not m['available']:
        parts.append(NOT_BUILT)
    parts.append('It stays off until you turn it on here, and you can turn it off at any time.')
    return '\n\n'.join(parts)


def text_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _load():
    try:
        data = json.loads(path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    mods = data.get('modules') if isinstance(data, dict) else None
    if not isinstance(mods, dict):
        return {}
    return {k: v for k, v in mods.items() if k in REGISTRY and isinstance(v, dict)}


def _save(mods):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.modules-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump({'schema': 1, 'modules': mods}, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _on(rec, module_id):
    """True only with the config key set AND a confirmation made against the text as it reads now."""
    conf = rec.get('confirmation') if isinstance(rec, dict) else None
    return (isinstance(rec, dict) and rec.get('enabled') is True and isinstance(conf, dict)
            and bool(conf.get('confirmed_at'))
            and conf.get('text_sha256') == text_hash(confirm_text(module_id)))


def is_enabled(module_id):
    """The only check module code may use to decide whether to run. Unknown ids are off."""
    if not isinstance(module_id, str) or module_id not in REGISTRY:
        return False
    with _lock:
        return _on(_load().get(module_id), module_id)


def require_enabled(module_id):
    """Guard for every module entry point: raises ModuleOff, in plain English, unless the module is on."""
    if not is_enabled(module_id):
        title = REGISTRY[module_id]['title'] if module_id in REGISTRY else str(module_id)
        raise ModuleOff('The "%s" module is off, so nothing was done. Turn it on in the Modules settings if you want it.' % title)


def listing():
    from sources.scrapers import status
    with _lock:
        mods = _load()
    out = []
    for mid, m in REGISTRY.items():
        rec = mods.get(mid, {})
        on = _on(rec, mid)
        conf = rec.get('confirmation') if on else None
        out.append({'id': mid, 'title': m['title'], 'description': m['description'], 'risk': m['risk'],
                    'needs_confirm': m['needs_confirm'], 'available': m['available'],
                    'note': status(mid[8:]) if on and mid.startswith('scraper-') else None,
                    'enabled': on, 'confirmed_at': conf.get('confirmed_at') if conf else None})
    return out


def start_confirm(module_id):
    """Return the text to show and a single-use nonce. The nonce is how enable() knows the text was shown."""
    text = confirm_text(module_id)
    nonce = secrets.token_urlsafe(24)
    with _lock:
        now = time.monotonic()
        for k in [k for k, v in _nonces.items() if now - v[2] > NONCE_TTL]:
            del _nonces[k]
        _nonces[nonce] = (module_id, text_hash(text), now)
    return {'id': module_id, 'text': text, 'nonce': nonce}


def enable(module_id, nonce, understood=False):
    """Turn a module on. Needs the nonce from start_confirm for this module and the 'I understand' tick."""
    _check(module_id)
    if understood is not True:
        raise ModuleError('Tick "I understand" on the confirm screen before turning this module on.')
    with _lock:
        entry = _nonces.pop(nonce, None) if isinstance(nonce, str) else None
        if entry is None or entry[0] != module_id or time.monotonic() - entry[2] > NONCE_TTL:
            raise ModuleError('This module was not turned on: open the confirm screen and read it first.')
        if entry[1] != text_hash(confirm_text(module_id)):
            raise ModuleError('The confirm text changed. Open the confirm screen again.')
        mods = _load()
        mods[module_id] = {'enabled': True, 'confirmation': {
            'confirmed_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'text_sha256': entry[1]}}
        _save(mods)
    return next(m for m in listing() if m['id'] == module_id)


def disable(module_id):
    """Turn a module off and clear its confirmation, so turning it on again needs the confirm screen again."""
    _check(module_id)
    with _lock:
        mods = _load()
        mods[module_id] = {'enabled': False}
        _save(mods)
        for k in [k for k, v in _nonces.items() if v[0] == module_id]:
            del _nonces[k]
    return next(m for m in listing() if m['id'] == module_id)
