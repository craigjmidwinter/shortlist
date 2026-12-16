"""Lists the person still has to work through, kept in the data folder (review-lists.json, 0600) so a reload or a
second browser shows the same lists:

- unplaced: resume or knowledge-base lines that were not placed in the profile ({section, text, over_cap?});
- over_cap: imported written answers that are over the length cap and need shortening
  ({key, text, file, question, reason}).

Local only; nothing here is sent anywhere.
"""
import json
import os
import tempfile
import threading

from . import paths

KINDS = ('unplaced', 'over_cap')
MAX_ITEMS = 2000
MAX_TEXT = 20000
_FIELDS = {'unplaced': ('section', 'text'), 'over_cap': ('key', 'text', 'file', 'question', 'reason')}
_lock = threading.Lock()


class ReviewError(ValueError):
    pass


def path():
    return paths.data_dir() / 'review-lists.json'


def _clean(kind, items):
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ReviewError('Expected a list of at most %d items for %s.' % (MAX_ITEMS, kind))
    out, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise ReviewError('Each %s item must be an object.' % kind)
        row = {}
        for f in _FIELDS[kind]:
            v = item.get(f, '')
            if not isinstance(v, str) or len(v) > MAX_TEXT:
                raise ReviewError('%s.%s must be text of at most %d characters.' % (kind, f, MAX_TEXT))
            row[f] = v
        if kind == 'unplaced' and item.get('over_cap') is True:
            row['over_cap'] = True
        if not row['text'].strip():
            continue
        k = (row.get('section') or row.get('question') or '', row['text'])
        if k not in seen:
            seen.add(k)
            out.append(row)
    return out


def load():
    """{unplaced: [...], over_cap: [...]}; an unreadable file reads as empty lists, with 'error' set."""
    try:
        data = json.loads(path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {k: [] for k in KINDS}
    except (OSError, ValueError, UnicodeError):
        return dict({k: [] for k in KINDS}, error='The saved review lists could not be read, so they are shown as empty.')
    out = {}
    for k in KINDS:
        try:
            out[k] = _clean(k, data.get(k, []) if isinstance(data, dict) else [])
        except ReviewError:
            out[k] = []
    return out


def _save(data):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix='.review-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def put(changes):
    """Replace the lists named in changes ({kind: [items]}); the others are kept. Returns the saved lists."""
    if not isinstance(changes, dict) or not any(k in changes for k in KINDS):
        raise ReviewError('Send unplaced and/or over_cap.')
    clean = {k: _clean(k, changes[k]) for k in KINDS if k in changes}
    with _lock:
        data = load()
        data.pop('error', None)
        data.update(clean)
        _save(data)
        return data


def add(kind, items):
    """Add items to one list, each once."""
    with _lock:
        data = load()
        data.pop('error', None)
        data[kind] = _clean(kind, data[kind] + list(items))
        _save(data)
        return data
