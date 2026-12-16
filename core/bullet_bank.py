"""Unassigned KB bullets, separate from the import review and confirmed profile.

The bank is written only when an import is confirmed: reading a knowledge base stages its bank lines in a pending file
(stage), and the confirm adds them to the bank (commit). Lines are kept once each (dedupe on save). A bank file that
cannot be read is treated as empty, with a note for the screen, and is kept aside (bullet-bank.corrupt.json) before
anything is written over it.
"""
import json
import os
import re
import secrets
import tempfile
import threading

from . import paths

PAGE_SIZE = 50
UNREADABLE = 'The bullet bank file could not be read, so the bank is shown as empty. Import your knowledge base again to refill it.'
lock = threading.RLock()


def _pending_path():
    return paths.data_dir() / 'bullet-bank.pending.json'


def _key(line):
    return re.sub(r'\s+', ' ', line).strip().casefold()


def dedupe(lines):
    """The lines that are text, each once (the first copy kept, compared without case or extra spaces), in order."""
    seen, out = set(), []
    for line in lines:
        if not isinstance(line, str) or not line.strip():
            continue
        k = _key(line)
        if k not in seen:
            seen.add(k)
            out.append(line)
    return out


def _read_state():
    """(lines, error): error is UNREADABLE when the file is there but is not a JSON list of text, else ''."""
    try:
        data = json.loads(paths.bullet_bank_path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        return [], ''
    except (OSError, ValueError, UnicodeError):
        return [], UNREADABLE
    if not isinstance(data, list):
        return [], UNREADABLE
    return dedupe(data), ''


def read():
    return _read_state()[0]


def page(offset=0):
    lines, error = _read_state()
    out = dict(lines=lines[offset:offset + PAGE_SIZE], offset=offset, total=len(lines))
    if error:
        out['error'] = error
    return out


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.bank-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def save(lines):
    path = paths.bullet_bank_path()
    with lock:
        if _read_state()[1]:
            # keep what could not be read, rather than write over it
            os.replace(path, path.with_name('bullet-bank.corrupt.json'))
        _write(path, dedupe(lines))


def stage(lines):
    """Hold an import's bank lines until the import is confirmed. Returns {token, count} for the draft, or None
    when there is nothing to hold. The bank itself is not touched."""
    lines = dedupe(lines)
    with lock:
        if not lines:
            discard()
            return None
        token = secrets.token_urlsafe(16)
        _write(_pending_path(), {'token': token, 'lines': lines})
    return {'token': token, 'count': len(lines)}


def discard():
    with lock:
        try:
            _pending_path().unlink()
        except FileNotFoundError:
            pass


def commit(token):
    """Add the staged lines for this token to the bank (deduped); the number of lines in the bank after, or None
    when the token is not the one staged (a newer upload, or none)."""
    if not isinstance(token, str) or not token:
        return None
    with lock:
        try:
            held = json.loads(_pending_path().read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            return None
        if not isinstance(held, dict) or not isinstance(held.get('token'), str) or not secrets.compare_digest(held['token'], token):
            return None
        lines = dedupe(read() + [x for x in held.get('lines') or [] if isinstance(x, str)])
        save(lines)
        discard()
        return len(lines)
