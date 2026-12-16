"""Picks: which postings the user picked or skipped, saved in <data>/picks.json (core/paths.py).

State is read from disk on every call, so a restart (or a reloaded module) sees the same picks.
"""
import json
import os
import tempfile
from pathlib import Path

from . import paths

PICKED, SKIPPED = 'picked', 'skipped'


def path():
    return paths.data_dir() / 'picks.json'


def _load():
    try:
        data = json.loads(path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    st = data.get('state') if isinstance(data, dict) else None
    return {k: v for k, v in st.items() if v in (PICKED, SKIPPED)} if isinstance(st, dict) else {}


def _save(state):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.picks-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump({'schema': 1, 'state': state}, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _set(posting_id, value):
    pid = str(posting_id or '').strip()
    if not pid:
        raise ValueError('posting_id is required')
    state = _load()
    if value is None:
        state.pop(pid, None)
    else:
        state[pid] = value
    _save(state)
    return state.get(pid)


def pick(posting_id):
    return _set(posting_id, PICKED)


def skip(posting_id):
    return _set(posting_id, SKIPPED)


def unskip(posting_id):
    """Clear a skip. A picked posting stays picked; unpick is not offered by the slice."""
    if _load().get(str(posting_id).strip()) == SKIPPED:
        return _set(posting_id, None)
    return _load().get(str(posting_id).strip())


def list_state():
    """{posting_id: 'picked' | 'skipped'}."""
    return _load()


def visible(ranked, include_skipped=False):
    """Filter a list of match.Ranked: skipped postings are hidden by default."""
    state = _load()
    return [r for r in ranked if include_skipped or state.get(r.posting_id) != SKIPPED]
