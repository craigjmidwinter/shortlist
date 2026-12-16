"""Application tracking: one record per posting in <data>/track.json (core/paths.py).

Local only. Nothing here sends anything: the user applies by hand with the exported PDFs and tells the app so.
Each record: status, applied_on, resume, cover (the exported file's path under out/: "<posting folder>/<file name>"), notes, follow_up_on, updated_on, and a
history list of {status, on, note} that is only ever appended to. 'archived' is computed when listing
(a picked or applied record with no change for archive_after_days quiet days), never stored.
"""
import json
import os
import tempfile
import threading
from datetime import date
from pathlib import Path

from . import paths, postings

STATUSES = ('picked', 'applied', 'interviewing', 'offer', 'rejected', 'withdrawn', 'closed', 'dismissed', 'other')
QUIET_STATUSES = ('picked', 'applied')  # only these can become 'archived'
ACTIVE = ('picked', 'applied', 'interviewing', 'offer')  # follow-ups matter for these
DEFAULT_ARCHIVE_DAYS = 21
MAX_NOTES = 4000
MAX_NOTE = 300
MAX_NAME = 200
_lock = threading.Lock()


class TrackError(ValueError):
    """A plain-English problem with what was asked for. `code` is 404 for an unknown posting, else 422."""
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def path():
    return paths.data_dir() / 'track.json'


def settings_path():
    return paths.data_dir() / 'settings.json'


def archive_after_days():
    try:
        v = json.loads(settings_path().read_text('utf-8')).get('archive_after_days')
    except (OSError, ValueError, AttributeError):
        return DEFAULT_ARCHIVE_DAYS
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 3650 else DEFAULT_ARCHIVE_DAYS


def _load():
    try:
        data = json.loads(path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    recs = data.get('records') if isinstance(data, dict) else None
    return {k: v for k, v in recs.items() if isinstance(v, dict)} if isinstance(recs, dict) else {}


def _save(records):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.track-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump({'schema': 1, 'records': records}, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _today(today):
    return today if isinstance(today, date) else date.today()


def _date(value, what):
    s = str(value or '').strip()
    try:
        return date.fromisoformat(s).isoformat() if len(s) == 10 else _bad(what)
    except ValueError:
        return _bad(what)


def _bad(what):
    raise TrackError('%s must be a date written like 2026-12-31.' % what)


def _known(posting_id):
    pid = str(posting_id or '').strip()
    if not pid or pid not in {p.id for p in postings.load_all()}:
        raise TrackError('No posting with that id.', 404)
    return pid


def _name(value, what, pid=''):
    """A plain file name, or "<folder>/<file name>" where the folder is this posting's export folder
    (paths.out_folder): a record never points at another posting's file."""
    s = str(value or '').strip()
    if not s:
        return ''
    folder, _, base = s.rpartition('/')
    if (len(s) > MAX_NAME or not base or any(c in base for c in '\\\x00') or '..' in s
            or (folder and folder != paths.out_folder(pid))):
        raise TrackError('%s must be a plain file name, or a file exported for this posting.' % what)
    return s


def _new(today):
    return {'status': '', 'applied_on': '', 'resume': '', 'cover': '', 'notes': '', 'follow_up_on': '',
            'updated_on': today, 'history': []}


def set_status(posting_id, status, applied_on=None, note='', resume=None, cover=None, today=None):
    """Move a posting to a status. Appends to history; touching a record also un-archives it."""
    pid = _known(posting_id)
    status = str(status or '').strip().lower()
    if status not in STATUSES:
        raise TrackError('The status must be one of: %s.' % ', '.join(STATUSES))
    now = _today(today).isoformat()
    note = str(note or '').strip()
    if len(note) > MAX_NOTE:
        raise TrackError('The note is too long (at most %d characters).' % MAX_NOTE)
    when = _date(applied_on, 'The applied date') if applied_on else None
    rn, cn = _name(resume, 'The resume file name', pid), _name(cover, 'The cover note file name', pid)
    with _lock:
        recs = _load()
        rec = recs.get(pid) or _new(now)
        rec['status'] = status
        if status == 'applied':
            rec['applied_on'] = when or rec.get('applied_on') or now
        elif when:
            rec['applied_on'] = when
        if rn:
            rec['resume'] = rn
        if cn:
            rec['cover'] = cn
        rec['updated_on'] = now
        rec.setdefault('history', []).append({'status': status, 'on': now, 'note': note})
        recs[pid] = rec
        _save(recs)
        return dict(rec)


def mark_picked(posting_id, today=None):
    """Record a pick once; an existing record is left alone."""
    pid = _known(posting_id)
    if pid in _load():
        return None
    return set_status(pid, 'picked', today=today)


def set_note(posting_id, notes, today=None):
    pid = _known(posting_id)
    notes = str(notes or '')
    if len(notes) > MAX_NOTES:
        raise TrackError('The notes are too long (at most %d characters).' % MAX_NOTES)
    now = _today(today).isoformat()
    with _lock:
        recs = _load()
        if pid not in recs:
            raise TrackError('That posting is not tracked yet. Mark it picked or applied first.', 404)
        recs[pid]['notes'] = notes
        recs[pid]['updated_on'] = now
        _save(recs)
        return dict(recs[pid])


def set_follow_up(posting_id, follow_up_on, today=None):
    """Set a follow-up date, or clear it with an empty value. Appended to history."""
    pid = _known(posting_id)
    due = _date(follow_up_on, 'The follow-up date') if str(follow_up_on or '').strip() else ''
    now = _today(today).isoformat()
    with _lock:
        recs = _load()
        if pid not in recs:
            raise TrackError('That posting is not tracked yet. Mark it picked or applied first.', 404)
        rec = recs[pid]
        rec['follow_up_on'] = due
        rec['updated_on'] = now
        rec.setdefault('history', []).append({'status': rec.get('status', ''), 'on': now,
                                              'note': ('follow-up set for ' + due) if due else 'follow-up cleared'})
        _save(recs)
        return dict(rec)


def _days(since, now):
    try:
        return max(0, (now - date.fromisoformat(since)).days)
    except ValueError:
        return 0


def listing(today=None):
    """Tracked postings that still exist, most recently changed first, with computed archived/follow-up flags."""
    now = _today(today)
    quiet = archive_after_days()
    by_id = {p.id: p for p in postings.load_all()}
    out = []
    for pid, rec in _load().items():
        p = by_id.get(pid)
        if p is None:
            continue
        stored = rec.get('status', '')
        days = _days(rec.get('updated_on', ''), now)
        archived = stored in QUIET_STATUSES and days >= quiet
        fu = rec.get('follow_up_on') or ''
        out.append({
            'posting_id': pid, 'title': p.title, 'company': p.company, 'url': p.url,
            'imported_status': rec.get('imported_status'), 'discovered': p.discovered,
            'status': 'archived' if archived else stored, 'stored_status': stored, 'archived': archived,
            'applied_on': rec.get('applied_on', ''), 'resume': rec.get('resume', ''), 'cover': rec.get('cover', ''),
            'notes': rec.get('notes', ''), 'follow_up_on': fu, 'updated_on': rec.get('updated_on', ''),
            'days_since_change': days,
            'follow_up_due': bool(fu) and fu <= now.isoformat() and stored in ACTIVE and not archived,
            'history': list(rec.get('history') or []),
        })
    out.sort(key=lambda r: (r['updated_on'], r['posting_id']), reverse=True)
    return out
