"""Interview rounds: a list per posting in <data>/interviews.json (core/paths.py).

Local only. Nothing here reads mail or a calendar, and nothing is sent: the user types the rounds in by hand.
Rounds are appended and edited in place; a round only goes away through an explicit delete_round call.
'upcoming', 'days_until' and 'overdue_debrief' are computed when listing and never stored.
"""
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import date
from pathlib import Path

from . import paths, postings, track

KINDS = ('phone screen', 'technical', 'onsite', 'take-home', 'other')
OUTCOMES = ('pending', 'passed', 'rejected', 'no-news')
MAX_WITH = 200
MAX_TEXT = 4000      # prep notes and debrief
MAX_QUESTIONS = 20
MAX_QUESTION = 200
_TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
_lock = threading.Lock()


class InterviewError(ValueError):
    """A plain-English problem with what was asked for. `code` is 404 for something unknown, else 422."""
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def path():
    return paths.data_dir() / 'interviews.json'


def _load():
    try:
        data = json.loads(path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    recs = data.get('postings') if isinstance(data, dict) else None
    if not isinstance(recs, dict):
        return {}
    return {k: [r for r in v if isinstance(r, dict)] for k, v in recs.items() if isinstance(v, list)}


def _save(recs):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.interviews-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump({'schema': 1, 'postings': recs}, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _today(today):
    return today if isinstance(today, date) else date.today()


def _known(posting_id):
    pid = str(posting_id or '').strip()
    if not pid or pid not in {p.id for p in postings.load_all()}:
        raise InterviewError('No posting with that id.', 404)
    return pid


def _text(value, what, limit):
    s = str(value or '').strip()
    if len(s) > limit:
        raise InterviewError('%s is too long (at most %d characters).' % (what, limit))
    return s


def _fields(body, partial):
    """Validated fields from a request body; with partial=True only the keys that were sent."""
    if not isinstance(body, dict):
        raise InterviewError('The request body must be a JSON object.')
    out = {}

    def sent(k):
        return k in body or not partial

    if sent('kind'):
        kind = str(body.get('kind') or '').strip().lower()
        if kind not in KINDS:
            raise InterviewError('The kind must be one of: %s.' % ', '.join(KINDS))
        out['kind'] = kind
    if sent('scheduled_on'):
        s = str(body.get('scheduled_on') or '').strip()
        try:
            out['scheduled_on'] = date.fromisoformat(s).isoformat() if len(s) == 10 else None
        except ValueError:
            out['scheduled_on'] = None
        if out['scheduled_on'] is None:
            raise InterviewError('The interview date must be a date written like 2026-12-31.')
    if 'scheduled_time' in body or not partial:
        t = str(body.get('scheduled_time') or '').strip()
        if t and not _TIME.match(t):
            raise InterviewError('The time must be written like 14:30, or left empty.')
        out['scheduled_time'] = t
    if sent('with'):
        out['with'] = _text(body.get('with'), 'The "with" text', MAX_WITH)
    if sent('prep'):
        out['prep'] = _text(body.get('prep'), 'The prep notes', MAX_TEXT)
    if sent('debrief'):
        out['debrief'] = _text(body.get('debrief'), 'The debrief note', MAX_TEXT)
    if sent('outcome'):
        o = str(body.get('outcome') or 'pending').strip().lower()
        if o not in OUTCOMES:
            raise InterviewError('The outcome must be one of: %s.' % ', '.join(OUTCOMES))
        out['outcome'] = o
    if sent('questions'):
        qs = body.get('questions') or []
        if not isinstance(qs, list):
            raise InterviewError('The questions must be a list of short strings.')
        clean = [str(q).strip() for q in qs if str(q).strip()]
        if len(clean) > MAX_QUESTIONS:
            raise InterviewError('Too many questions (at most %d per round).' % MAX_QUESTIONS)
        if any(len(q) > MAX_QUESTION for q in clean):
            raise InterviewError('Each question must be at most %d characters.' % MAX_QUESTION)
        out['questions'] = clean
    return out


def _view(r, pid, now):
    day = r.get('scheduled_on', '')
    try:
        delta = (date.fromisoformat(day) - now).days
    except ValueError:
        delta = None
    upcoming = delta is not None and delta >= 0 and r.get('outcome', 'pending') == 'pending'
    v = dict(r)
    v['posting_id'] = pid
    v['upcoming'] = upcoming
    v['days_until'] = delta if upcoming else None
    v['overdue_debrief'] = delta is not None and delta < 0 and not str(r.get('debrief') or '').strip()
    return v


def add_round(posting_id, body, today=None):
    """Append a round. Returns {'round': ..., 'suggested_status': 'interviewing' or None}; never changes the status."""
    pid = _known(posting_id)
    f = _fields(body, partial=False)
    now = _today(today).isoformat()
    r = {'id': 'iv-' + uuid.uuid4().hex[:10], 'outcome': 'pending', 'questions': [], 'debrief': '', 'prep': '',
         'with': '', 'scheduled_time': '', 'created_on': now, 'updated_on': now}
    r.update(f)
    with _lock:
        recs = _load()
        recs.setdefault(pid, []).append(r)
        _save(recs)
    status = (track._load().get(pid) or {}).get('status')
    return {'round': _view(r, pid, _today(today)), 'suggested_status': 'interviewing' if status == 'applied' else None}


def edit_round(round_id, body, today=None):
    f = _fields(body, partial=True)
    now = _today(today)
    with _lock:
        recs = _load()
        for pid, rounds in recs.items():
            for r in rounds:
                if r.get('id') == round_id:
                    r.update(f)
                    r['updated_on'] = now.isoformat()
                    _save(recs)
                    return _view(r, pid, now)
    raise InterviewError('No interview round with that id.', 404)


def delete_round(round_id):
    with _lock:
        recs = _load()
        for pid, rounds in recs.items():
            for i, r in enumerate(rounds):
                if r.get('id') == round_id:
                    del rounds[i]
                    if not rounds:
                        del recs[pid]
                    _save(recs)
                    return True
    raise InterviewError('No interview round with that id.', 404)


def listing(today=None):
    """Every round for postings that still exist, sorted by date then time, with the posting title and company."""
    now = _today(today)
    by_id = {p.id: p for p in postings.load_all()}
    out = []
    for pid, rounds in _load().items():
        p = by_id.get(pid)
        if p is None:
            continue
        for r in rounds:
            v = _view(r, pid, now)
            v['title'], v['company'] = p.title, p.company
            out.append(v)
    out.sort(key=lambda v: (v.get('scheduled_on', ''), v.get('scheduled_time', ''), v['id']))
    return out
