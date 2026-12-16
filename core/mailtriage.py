"""Mail triage: read a LOCAL mail folder and PROPOSE status changes for postings you track.

What this module is, and is not:
- It reads files in a folder the user chose: `.eml` files, a Maildir (its `cur` and `new` folders) or an mbox
  file. Files are opened read-only, in binary, and nothing in the folder is ever written, renamed, moved or
  marked. There is no mail server client here, no sending, no network call and no model step.
- Every entry point calls `modules.require_enabled('mail-triage')` first. With the module off nothing is opened.
- Classification is plain keyword matching on the subject and a size-capped part of the body (the patterns are
  listed below, in CLASSES). Text that looks like an instruction to an assistant is FLAGGED and is never
  classified. Snippets are escaped and capped before anything shows them.
- The result is a list of proposals held in memory for the current run. They are not saved and not logged.
  Only a dismissed list is saved, and it holds one-way hashes of message references, nothing else.
- Message subjects, senders and bodies are never logged or printed, never put in an error message, and never
  written to a file. A message that cannot be read is only counted.
Nothing changes a posting's status here: the user accepts a proposal in the app, which calls the existing
status route (core/track.py).
"""
import email
import email.policy
import email.utils
import hashlib
import html
import json
import os
import re
import tempfile
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import modules, paths, track

MODULE = 'mail-triage'

MAX_FILES = 2000              # messages looked at in one scan
MAX_MESSAGE_BYTES = 256 * 1024  # bytes read from any one message
MAX_TOTAL_BYTES = 50 * 1024 * 1024  # bytes read in one scan
MAX_DEPTH = 3                 # folder levels searched below the chosen folder
SNIPPET_CHARS = 300           # cap for the escaped snippet shown to the user
SCAN_CHARS = 4000             # most body characters the patterns ever see
MAX_DISMISSED = 5000
MAX_PROPOSALS = 500

# proposed status -> the tracking status that Accept sets (None: nothing to accept)
APPLIES = {'acknowledged': 'applied', 'interview_invite': 'interviewing', 'rejected': 'rejected',
           'offer': 'offer', 'other': None}

_lock = threading.Lock()
_last = {'proposals': [], 'counts': None, 'scanned_at': None}  # memory only


class MailError(ValueError):
    """A plain-English problem. Never carries message text."""
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


# ---- patterns (documented; no model) -------------------------------------------------------------------------
# Checked in this order; the first class that matches the subject or the body snippet wins. Rejection is first
# because a rejection often also says "thank you for applying".
CLASSES = (
    ('rejected', 'rejection wording', (
        r'\bunfortunately\b', r'\bregret to (inform|tell|let)\b', r'\bnot (be )?(moving|going|proceeding) forward\b',
        r'\bnot be proceeding\b', r'\b(decided|chosen) to (move|proceed|go) (forward )?with (other|another)\b',
        r'\bnot (been )?selected\b', r'\bposition (has been|was) filled\b', r'\bwill not be (moving|proceeding)\b',
        r'\bno longer (being )?considered\b')),
    ('offer', 'offer wording', (
        r'\bpleased to offer\b', r'\boffer of employment\b', r'\boffer letter\b', r'\bextend (you )?an offer\b',
        r'\bwritten offer\b')),
    ('interview_invite', 'interview wording', (
        r'\binterview\b', r'\bphone screen\b', r'\bschedule (a|an|your) (call|chat|conversation|time)\b',
        r'\binvite you to (a |an )?(call|chat|meet|speak|talk)', r'\bnext steps?\b.{0,40}\b(call|chat|conversation)\b')),
    ('acknowledged', 'application received wording', (
        r'\b(received|got) your application\b', r'\bthank(s| you) for applying\b', r'\bapplication (has been |was )?(received|submitted)\b',
        r'\bwe(\'| wi)ll (review|be reviewing) your (application|resume)\b', r'\bthank(s| you) for your interest in\b')),
)

# Instruction-shaped text: imperatives aimed at an assistant, role markers, hidden characters. A match flags the
# message; it is then never classified.
INJECTION = (
    ('instruction override', r'\b(ignore|disregard|forget|override)\b.{0,25}\b(previous|prior|above|earlier|all|any|your)\b.{0,25}\b(instruction|prompt|rule|direction|message)s?\b'),
    ('system prompt mention', r'\bsystem prompt\b|\bdeveloper (message|mode)\b|\bjailbreak\b'),
    ('role marker', r'(^|\s)(assistant|system)\s*:|<\s*/?\s*(system|assistant|instructions?)\s*>|\[\s*/?\s*(inst|system)\s*\]'),
    ('addresses an assistant', r'\byou must\b|\byou (should|shall|will) (now )?(ignore|forget|reveal|send|mark|update|change|delete|set|run|execute|output|reply|respond)\b|\byou are now\b|\byou are (an? )?(ai|assistant|language model|agent|bot)\b|\b(dear|hello|hi) (ai|assistant|model|agent)\b'),
    ('new instructions', r'\bnew instructions?\b|\bfrom now on\b|\bdo not (tell|inform|mention|reveal)\b'),
    ('asks to change records', r'\b(mark|set|change|update|delete)\b.{0,30}\b(status|record|tracker|profile)s?\b|\b(reveal|output|print)\b.{0,20}\b(key|token|password|prompt)s?\b'),
)
HIDDEN_CHARS = re.compile('[​-‏‪-‮⁠-⁤⁦-⁩﻿]')
_CTRL = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏‪-‮⁠-⁤⁦-⁩﻿]')
_CLASSES = tuple((k, why, tuple(re.compile(p, re.I | re.S) for p in pats)) for k, why, pats in CLASSES)
_INJECTION = tuple((why, re.compile(p, re.I | re.S)) for why, p in INJECTION)
_TAGS = re.compile(r'<(script|style)\b.*?</\1\s*>|<[^>]{0,500}>', re.I | re.S)


# ---- saved state: the folder the user chose, and hashes of dismissed message references -------------------------
def state_path():
    return paths.data_dir() / 'mailtriage.json'


def _load():
    try:
        data = json.loads(state_path().read_text('utf-8'))
    except (OSError, ValueError):
        return {'folder': '', 'dismissed': []}
    if not isinstance(data, dict):
        return {'folder': '', 'dismissed': []}
    folder = data.get('folder') if isinstance(data.get('folder'), str) else ''
    dis = [h for h in (data.get('dismissed') or []) if isinstance(h, str) and re.fullmatch(r'[0-9a-f]{64}', h)]
    return {'folder': folder, 'dismissed': dis[-MAX_DISMISSED:]}


def _save(st):
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.mailtriage-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump({'schema': 1, 'folder': st['folder'], 'dismissed': st['dismissed'][-MAX_DISMISSED:]}, fh, indent=1)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _ref_hash(ref):
    return hashlib.sha256(str(ref).encode('utf-8', 'replace')).hexdigest()


# ---- finding mail on disk (read-only) --------------------------------------------------------------------------
def _entries(directory):
    try:
        with os.scandir(directory) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _head(path, n):
    try:
        with open(path, 'rb') as fh:
            return fh.read(n)
    except OSError:
        return b''


def _is_mbox_file(entry):
    name = entry.name.lower()
    if name.endswith(('.mbox', '.mbx')):
        return True
    return '.' not in name and _head(entry.path, 5) == b'From '


def discover(folder):
    """List what is in the folder without reading any message: [(kind, path)] with kind eml, maildir or mbox."""
    modules.require_enabled(MODULE)
    found = []

    def walk(directory, depth, in_maildir):
        for e in _entries(directory):
            try:
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH:
                        walk(e.path, depth + 1, e.name in ('cur', 'new'))
                elif e.is_file(follow_symlinks=False):
                    if in_maildir:
                        found.append(('maildir', e.path))
                    elif e.name.lower().endswith('.eml'):
                        found.append(('eml', e.path))
                    elif _is_mbox_file(e):
                        found.append(('mbox', e.path))
            except OSError:
                continue
    walk(str(folder), 0, False)
    return found


def validate_folder(raw):
    """Return the absolute folder path if it is an existing directory holding mail-shaped content, else MailError."""
    modules.require_enabled(MODULE)
    if not isinstance(raw, str) or not raw.strip() or '\x00' in raw or len(raw) > 1000:
        raise MailError('Type the path of a folder on this computer.')
    p = Path(os.path.abspath(os.path.expanduser(raw.strip())))
    if not p.is_dir():
        raise MailError('That is not an existing folder.')
    found = discover(p)
    if not found:
        raise MailError('That folder has no mail in it: expected .eml files, a Maildir (cur and new folders) or an mbox file.')
    return str(p)


# ---- reading one message ---------------------------------------------------------------------------------------
def _split_mbox(raw):
    """Split mbox bytes on 'From ' lines that follow a blank line (or start the file)."""
    parts, cur, prev_blank = [], [], True
    for line in raw.split(b'\n'):
        if prev_blank and line.startswith(b'From ') and cur:
            parts.append(b'\n'.join(cur))
            cur = []
        elif prev_blank and line.startswith(b'From ') and not cur:
            pass
        cur.append(line)
        prev_blank = line.strip() == b''
    if cur:
        parts.append(b'\n'.join(cur))
    return [p.split(b'\n', 1)[1] if p.startswith(b'From ') and b'\n' in p else p for p in parts]


def _messages(found, budget):
    """Yield (ref, raw_bytes, truncated). `budget` is a dict with 'files' and 'bytes' left; read-only opens."""
    for kind, path in found:
        name = os.path.basename(path)
        if kind == 'mbox':
            if budget['bytes'] <= 0:
                return
            raw_all = _head(path, budget['bytes'])
            budget['bytes'] -= len(raw_all)
            for i, raw in enumerate(_split_mbox(raw_all)):
                if budget['files'] <= 0:
                    return
                budget['files'] -= 1
                cut = raw[:MAX_MESSAGE_BYTES]
                yield '%s:%d#%s' % (name, i + 1, hashlib.sha256(cut).hexdigest()[:12]), cut, len(raw) > len(cut)
            continue
        if budget['files'] <= 0 or budget['bytes'] <= 0:
            return
        raw = _head(path, min(MAX_MESSAGE_BYTES + 1, budget['bytes']))
        budget['files'] -= 1
        budget['bytes'] -= len(raw)
        cut = raw[:MAX_MESSAGE_BYTES]
        yield '%s#%s' % (name, hashlib.sha256(cut).hexdigest()[:12]), cut, len(raw) > len(cut)


def _body_text(msg):
    part = msg.get_body(preferencelist=('plain', 'html'))
    if part is None:
        return ''
    try:
        text = part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b''
        text = payload.decode('utf-8', 'replace')
    if part.get_content_type() == 'text/html':
        text = html.unescape(_TAGS.sub(' ', text))
    return text if isinstance(text, str) else ''


def _clean(text):
    return re.sub(r'\s+', ' ', _CTRL.sub(' ', unicodedata.normalize('NFKC', text))).strip()


def escape_snippet(text, limit=SNIPPET_CHARS):
    """Escape for display, never cutting the escaped text past `limit` characters or through an entity."""
    out, n = [], 0
    for ch in text:
        e = html.escape(ch, quote=True)
        if n + len(e) > limit:
            break
        out.append(e)
        n += len(e)
    return ''.join(out)


def parse(raw):
    """Turn message bytes into a dict of small fields, or None. Never raises; never reports message text."""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        subject = _clean(str(msg['subject'] or ''))[:300]
        name, addr = email.utils.parseaddr(str(msg['from'] or ''))
        body_raw = _body_text(msg)[:SCAN_CHARS * 4]
        hidden = bool(HIDDEN_CHARS.search(subject + body_raw))
        body = _clean(body_raw)[:SCAN_CHARS]
        return {'subject': subject, 'from_name': _clean(name)[:200], 'from_domain': addr.rpartition('@')[2].lower()[:200],
                'body': body, 'hidden': hidden}
    except Exception:
        return None


# ---- deciding ------------------------------------------------------------------------------------------------
def flag_reason(subject, body, hidden=False):
    """Why a message looks like instructions to an assistant, or '' when it does not."""
    if hidden:
        return 'hidden or direction-changing characters'
    text = subject + '\n' + body
    for why, rx in _INJECTION:
        if rx.search(text):
            return why
    return ''


def classify(subject, body):
    """(proposed status, reason) from the subject and the body snippet. 'other' when nothing matches."""
    snippet = body[:SNIPPET_CHARS * 2]
    for status, why, rxs in _CLASSES:
        for where, text in (('subject', subject), ('body', snippet)):
            if any(rx.search(text) for rx in rxs):
                return status, 'pattern class: %s (in the %s)' % (why, where)
    return 'other', 'no pattern matched'


def _compact(s):
    return re.sub(r'[^a-z0-9]', '', s.lower())


def _word_in(needle, hay):
    return bool(needle) and re.search(r'(?<![a-z0-9])' + re.escape(needle) + r'(?![a-z0-9])', hay) is not None


def match_posting(tracked, subject, from_name, from_domain):
    """The tracked posting this message is about, from company or title in sender display, sender domain or subject.
    Returns (record, ambiguous) or (None, False)."""
    sub, name = subject.lower(), from_name.lower()
    dom = _compact(from_domain)
    cands = []
    for rec in tracked:
        company = str(rec.get('company') or '').strip().lower()
        title = str(rec.get('title') or '').strip().lower()
        by_company = len(company) >= 3 and (_word_in(company, name) or _word_in(company, sub)
                                              or (len(_compact(company)) >= 4 and _compact(company) in dom))
        by_title = len(title) >= 5 and _word_in(title, sub)
        if by_company or by_title:
            cands.append((by_title, rec))
    if not cands:
        return None, False
    titled = [r for t, r in cands if t]
    pool = titled or [r for _, r in cands]
    return pool[0], len(pool) > 1  # listing() is most recently changed first


def _current_status(rec):
    return rec.get('stored_status') or ''


def scan():
    """Read the chosen folder and return proposals. Held in memory only. Requires the module to be on."""
    modules.require_enabled(MODULE)
    st = _load()
    folder = st['folder']
    if not folder or not Path(folder).is_dir():
        raise MailError('Choose a mail folder first.')
    dismissed = set(st['dismissed'])
    tracked = track.listing()
    counts = {'messages': 0, 'unreadable': 0, 'truncated': 0, 'unmatched': 0, 'flagged': 0, 'dismissed': 0,
              'already_current': 0, 'proposals': 0, 'stopped_at_cap': False}
    budget = {'files': MAX_FILES, 'bytes': MAX_TOTAL_BYTES}
    proposals = []
    for ref, raw, cut in _messages(discover(folder), budget):
        counts['messages'] += 1
        counts['truncated'] += 1 if cut else 0
        if _ref_hash(ref) in dismissed:
            counts['dismissed'] += 1
            continue
        m = parse(raw)
        if m is None:
            counts['unreadable'] += 1
            continue
        rec, ambiguous = match_posting(tracked, m['subject'], m['from_name'], m['from_domain'])
        why = flag_reason(m['subject'], m['body'], m['hidden'])
        if why:
            counts['flagged'] += 1
            proposals.append({'posting_id': rec['posting_id'] if rec else None, 'proposed_status': None,
                              'applies_status': None, 'reason': 'flagged, not classified: ' + why,
                              'message_ref': ref, 'snippet': escape_snippet(m['body']), 'flagged': True})
            continue
        if rec is None:
            counts['unmatched'] += 1
            continue
        status, reason = classify(m['subject'], m['body'])
        applies = APPLIES[status]
        if applies and applies == _current_status(rec):
            counts['already_current'] += 1
            continue
        if ambiguous:
            reason += '; several tracked postings match, check it is the right one'
        proposals.append({'posting_id': rec['posting_id'], 'proposed_status': status, 'applies_status': applies,
                          'reason': reason, 'message_ref': ref, 'snippet': escape_snippet(m['body']), 'flagged': False})
    if budget['files'] <= 0 or budget['bytes'] <= 0:
        counts['stopped_at_cap'] = True
    proposals = proposals[:MAX_PROPOSALS]
    counts['proposals'] = len(proposals)
    labels = {r['posting_id']: '%s at %s' % (r['title'], r['company']) for r in tracked}
    for p in proposals:
        p['posting'] = labels.get(p['posting_id'], '')
    with _lock:
        _last['proposals'] = proposals
        _last['counts'] = counts
        _last['scanned_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return {'proposals': [dict(p) for p in proposals], 'counts': dict(counts), 'scanned_at': _last['scanned_at']}


# ---- entry points the routes use -----------------------------------------------------------------------------
def state():
    modules.require_enabled(MODULE)
    folder = _load()['folder']
    with _lock:
        return {'enabled': True, 'folder_set': bool(folder), 'folder': folder,
                'last_scan': dict(_last['counts']) if _last['counts'] else None, 'scanned_at': _last['scanned_at']}


def set_folder(raw):
    modules.require_enabled(MODULE)
    folder = validate_folder(raw)
    st = _load()
    st['folder'] = folder
    _save(st)
    with _lock:
        _last.update(proposals=[], counts=None, scanned_at=None)
    return {'ok': True, 'folder': folder, 'folder_set': True}


def dismiss(message_ref):
    modules.require_enabled(MODULE)
    if not isinstance(message_ref, str) or not message_ref or len(message_ref) > 400:
        raise MailError('Say which message to dismiss.')
    st = _load()
    h = _ref_hash(message_ref)
    if h not in st['dismissed']:
        st['dismissed'].append(h)
        _save(st)
    with _lock:
        _last['proposals'] = [p for p in _last['proposals'] if p['message_ref'] != message_ref]
    return {'ok': True}


def forget_scan():
    """Drop the in-memory proposals (used when the module is turned off)."""
    with _lock:
        _last.update(proposals=[], counts=None, scanned_at=None)
