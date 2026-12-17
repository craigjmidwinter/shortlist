"""Interview prep (optional module 'interview-prep', off by default): prep sessions (R1), the study view (R2) and
practice (R3).

A session is made from a posting the kit already stores, the interview rounds recorded for it (core/interviews.py),
and text the person pastes (a recruiter email, format notes). The configured provider (core/provider.py, the one
adapter; nothing else is called) proposes likely questions; each keeps an answer to study, why it is likely, the
concepts it needs and a diagram spec (data only, drawn later by the study view, never markup).

Nothing here speaks for the person: an answer is about the topic, never about their past. A sentence in the first
person, or one that matches their "Not true of me" list, is dropped and the question is marked `needs_example`,
because stories come only from the knowledge base. A generated question that matches the deny list is dropped.

Study view (R2), per question: the person's own notes; a concept drill-down ("explain simpler", "go deeper") made on
demand through the provider and cached in the session; a diagram layout computed here from the spec (boxes, lines
and text only; the page draws it as inline SVG with text nodes, never markup); and stories drawn only from the
knowledge base: each cites profile item ids and passes the tailoring fact check (tailor.check_line) and the deny
list, both at the time it is made and again every time it is shown. With nothing that passes, the page says a real
example is needed.

Viewing a saved session runs the deny list (fact_guard.deny_list) again over everything generated in it, because the
list can grow after saving: a question that now matches is hidden whole; a matching sentence of an answer or a why,
a concept, or a diagram label is left out; each such question carries `withheld` (which parts) and the session a
count. The file is not changed, so taking a phrase off the list brings the text back.

Practice (R3), per question: the person answers (typed by default; the page may use the browser's on-device speech
only, never a network voice or recognizer, and only when the person opts in; the server only ever sees text). The
provider then asks up to MAX_FOLLOWUPS follow-ups that probe what was said, and on Finish gives feedback against the
answer to study, the concepts and the person's own notes, a short debrief, and a weak/ok rating per listed concept.
A feedback sentence with a number found in none of those sources is dropped, as is one on the deny list. Weak
concepts are counted across every saved session from those ratings (nothing is stored apart from the sessions, so
deleting a session takes its ratings with it). The practice page shows the interview round the session is for (or
the next one recorded for the posting) and the application's status from the tracker.

Storage: one JSON file per session in <data>/coach/ (folder 0700, files 0600). Every public function that reads or
writes starts with modules.require_enabled(MODULE); with the module off nothing is opened and the provider is not
called. Pasted text is untrusted: it goes to the provider fenced as data and is shown back only as plain text.
"""
import json
import os
import re
import string
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import fact_guard, interviews, match, modules, paths, postings, profile as profile_mod, tailor, track
from .provider import Provider, ProviderError, ProviderOff

MODULE = 'interview-prep'
PROMPT_PATH = Path(__file__).resolve().parent / 'prompts' / 'coach_session.md'
_PROMPT = string.Template(PROMPT_PATH.read_text('utf-8'))  # read once at import, from the checkout
_CONCEPT_PROMPT = string.Template((PROMPT_PATH.parent / 'coach_concept.md').read_text('utf-8'))
_STORY_PROMPT = string.Template((PROMPT_PATH.parent / 'coach_story.md').read_text('utf-8'))
_FOLLOWUP_PROMPT = string.Template((PROMPT_PATH.parent / 'coach_followup.md').read_text('utf-8'))
_FEEDBACK_PROMPT = string.Template((PROMPT_PATH.parent / 'coach_feedback.md').read_text('utf-8'))
MAX_EMAIL = 20000
MAX_NOTES = 4000
MAX_POSTING = 12000
MAX_QUESTIONS = 12
MAX_FIELD = 4000      # one question's answer
MAX_SHORT = 600       # question and why
MAX_CONCEPTS = 8
MAX_CONCEPT = 80
MAX_NODES = 12
MAX_EDGES = 24
MAX_LABEL = 60
DIAGRAM_KINDS = ('flow', 'sequence', 'layers')
MAX_USER_NOTES = 8000   # the person's own notes on one question
DRILL_MODES = {'simpler': 'Explain it more simply', 'deeper': 'Go deeper'}
MAX_EXPLAIN = 3000
MAX_STORIES = 2
MAX_STORY = 1500
MAX_KB_ITEMS = 150
MAX_KB_ITEM = 400
STORY_KINDS = ('story', 'bullet', 'answer', 'project-bullet')
GAP = 'You need a real example here.'
NEEDS_EXAMPLE = 'Use a real example from your own work here.'
MAX_FOLLOWUPS = 2       # follow-ups per practice run
MAX_ANSWER = 6000       # one spoken or typed answer
MAX_ASK = 300           # one follow-up question
MAX_FEEDBACK = 3000
MAX_DEBRIEF = 1000
MAX_RATING_NOTE = 200
MAX_RUNS = 40           # practice runs kept per session; the oldest finished ones go first
RATINGS = ('weak', 'ok')
_RUN_ID = re.compile(r'pr-[0-9a-f]{10}')
_NUM = re.compile(r'\d+(?:[.,]\d+)*')
_ID = re.compile(r'ps-[0-9a-f]{12}')          # always used with fullmatch: no '$', which allows a trailing newline
_NODE_ID = re.compile(r'[A-Za-z0-9_-]{1,24}')
_QID = re.compile(r'q[0-9]{1,2}')
_FIRST_PERSON = re.compile(r"\b(I|I'm|I've|I'd|I'll|I’m|I’ve|I’d|I’ll)\b|\b(?i:my|me|mine|myself)\b")
_CTRL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]')
_lock = threading.Lock()


class CoachError(ValueError):
    """A plain-English problem with a request. `code` is 404 for something unknown, else 422 (502 for the provider)."""
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def sessions_dir():
    return paths.data_dir() / 'coach'


# ---- pure: prompt and reply -----------------------------------------------

def _plain(value, limit):
    s = _CTRL.sub('', value if isinstance(value, str) else '')
    s = re.sub(r'[ \t]+', ' ', s.replace('\r\n', '\n').replace('\r', '\n'))
    return re.sub(r'\n{3,}', '\n\n', s).strip()[:limit]


def _one_line(value, limit):
    return re.sub(r'\s+', ' ', _CTRL.sub('', value if isinstance(value, str) else '')).strip()[:limit]


def rounds_text(rounds):
    lines = []
    for r in rounds or []:
        bits = [r.get('kind') or 'interview', r.get('scheduled_on') or 'date not set']
        if r.get('with'):
            bits.append('with ' + _one_line(r['with'], 200))
        lines.append('- ' + ', '.join(bits) + (' (this session)' if r.get('this') else ''))
        if r.get('prep'):
            lines.append('  notes: ' + _one_line(r['prep'], 1000))
    return '\n'.join(lines) or '(none recorded)'


def build_prompt(posting, rounds, recruiter_email, format_notes):
    p = match.posting_dict(posting)
    head = '%s at %s' % (p['title'], p['company']) if p['company'] else p['title']
    return _PROMPT.substitute(MAX_QUESTIONS=MAX_QUESTIONS, POSTING=(head + '\n\n' + p['description'])[:MAX_POSTING],
                          ROUNDS=rounds_text(rounds), NOTES=_plain(format_notes, MAX_NOTES) or '(none)',
                          EMAIL=_plain(recruiter_email, MAX_EMAIL) or '(none)')


def _find_json(text):
    dec = json.JSONDecoder()
    s = text or ''
    for m in re.finditer(r'\{', s):
        try:
            obj, _end = dec.raw_decode(s[m.start():])
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get('questions'), list):
            return obj
    raise CoachError('The provider did not return usable questions (no JSON object with a questions list was '
                     'found). Try again.', 502)


def _denied(text, deny):
    return bool(deny) and bool(text) and bool(fact_guard.deny_match(text, deny))


def clean_diagram(spec, deny=()):
    """A diagram spec reduced to known keys and short plain labels, or None. Never markup: the study view draws it.
    A node whose label is on the deny list is dropped with its edges; a denied edge label is blanked."""
    if not isinstance(spec, dict) or spec.get('kind') not in DIAGRAM_KINDS:
        return None
    nodes, seen = [], set()
    for n in spec.get('nodes') or []:
        if not isinstance(n, dict) or len(nodes) >= MAX_NODES:
            continue
        nid, label = str(n.get('id') or ''), _one_line(n.get('label'), MAX_LABEL)
        if _NODE_ID.fullmatch(nid) and nid not in seen and label and not _denied(label, deny):
            seen.add(nid)
            nodes.append({'id': nid, 'label': label})
    edges = []
    for e in spec.get('edges') or []:
        if not isinstance(e, dict) or len(edges) >= MAX_EDGES:
            continue
        a, b = str(e.get('from') or ''), str(e.get('to') or '')
        if a in seen and b in seen:
            label = _one_line(e.get('label'), MAX_LABEL)
            edges.append({'from': a, 'to': b, 'label': '' if _denied(label, deny) else label})
    return {'kind': spec['kind'], 'nodes': nodes, 'edges': edges} if len(nodes) >= 2 else None


def _sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+|\n+', text) if s.strip()]


def _scrub(text, deny):
    """(text without first-person or denied sentences, how many were dropped)."""
    kept, dropped = [], 0
    for s in _sentences(text):
        if s.strip() == NEEDS_EXAMPLE:
            continue
        if _FIRST_PERSON.search(s) or _denied(s, deny):
            dropped += 1
        else:
            kept.append(s.strip())
    return ' '.join(kept), dropped


def parse_reply(text, deny=()):
    """Questions from a provider reply. Each is {id, question, answer, why, concepts, diagram, needs_example}.
    `deny` is fact_guard.deny_list(profile): a question whose own text is denied is dropped whole; denied text is
    dropped from the answer, the why, the concepts and the diagram labels.
    Raises CoachError when nothing usable is there."""
    obj = _find_json(text)
    out = []
    for q in obj['questions']:
        if not isinstance(q, dict) or len(out) >= MAX_QUESTIONS:
            continue
        question = _one_line(q.get('question'), MAX_SHORT)
        if not question or _denied(question, deny):
            continue
        raw = _plain(q.get('answer'), MAX_FIELD)
        answer, dropped = _scrub(raw, deny)
        why, _ = _scrub(_plain(q.get('why'), MAX_SHORT), deny)
        needs = q.get('needs_example') is True or dropped > 0 or NEEDS_EXAMPLE in raw
        concepts = []
        for c in q.get('concepts') or []:
            c = _one_line(c, MAX_CONCEPT)
            if c and not _denied(c, deny) and c.lower() not in (x.lower() for x in concepts) and len(concepts) < MAX_CONCEPTS:
                concepts.append(c)
        out.append({'id': 'q%d' % (len(out) + 1), 'question': question, 'answer': answer, 'why': why,
                    'concepts': concepts, 'diagram': clean_diagram(q.get('diagram'), deny), 'needs_example': needs})
    if not out:
        raise CoachError('The provider reply had no usable questions. Try again.', 502)
    return out


# ---- pure: the study view (R2) ------------------------------------------------

BOX_W, LINE_H, PAD, MARGIN, WRAP = 150, 16, 10, 20, 20


def _wrap(label, width=WRAP, max_lines=3):
    lines, cur = [], ''
    for w in label.split():
        while len(w) > width:
            if cur:
                lines.append(cur)
                cur = ''
            lines.append(w[:width])
            w = w[width:]
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= width:
            cur += ' ' + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:width - 1].rstrip() + '…'
    return lines or ['']


def _edge_point(box, tx, ty):
    """Where the line from the centre of box toward (tx, ty) leaves the box."""
    cx, cy = box['x'] + box['w'] / 2, box['y'] + box['h'] / 2
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    t = min((box['w'] / 2) / abs(dx) if dx else float('inf'), (box['h'] / 2) / abs(dy) if dy else float('inf'))
    return cx + dx * t, cy + dy * t


def _arrow(a, b, label, shift=None):
    """A line between two boxes with its label point. With shift (layers), the line runs straight up or down at the
    box centre moved sideways by shift, from one box's edge to the other's."""
    ax, ay = a['x'] + a['w'] / 2, a['y'] + a['h'] / 2
    bx, by = b['x'] + b['w'] / 2, b['y'] + b['h'] / 2
    if shift is None:
        x1, y1 = _edge_point(a, bx, by)
        x2, y2 = _edge_point(b, ax, ay)
    else:
        x1 = x2 = ax + shift
        y1, y2 = (a['y'] + a['h'], b['y']) if by > ay else (a['y'], b['y'] + b['h'])
    return {'x1': round(x1, 1), 'y1': round(y1, 1), 'x2': round(x2, 1), 'y2': round(y2, 1), 'label': label,
            'lx': round((x1 + x2) / 2, 1), 'ly': round((y1 + y2) / 2 - 4, 1)}


def diagram_layout(spec):
    """Geometry for a cleaned diagram spec (clean_diagram), or None: {kind, width, height, boxes [{id, lines, x, y,
    w, h}], arrows [{x1, y1, x2, y2, label, lx, ly}], lifelines [{x, y1, y2}]}. Numbers and plain text only: the page
    draws it with SVG elements and text nodes. Deterministic, so the same spec always draws the same picture."""
    spec = clean_diagram(spec)
    if spec is None:
        return None
    nodes, edges, kind = spec['nodes'], spec['edges'], spec['kind']
    wrapped = {n['id']: _wrap(n['label']) for n in nodes}
    h = PAD * 2 + LINE_H * max(len(v) for v in wrapped.values())
    boxes, arrows, lifelines = {}, [], []
    if kind == 'flow':
        depth = {n['id']: 0 for n in nodes}
        for _ in range(len(nodes)):          # longest path from a start, capped so a cycle cannot run away
            changed = False
            for e in edges:
                d = depth[e['from']] + 1
                if d < len(nodes) and d > depth[e['to']] and e['from'] != e['to']:
                    depth[e['to']], changed = d, True
            if not changed:
                break
        rows = {}
        for n in nodes:
            col = depth[n['id']]
            row = rows.get(col, 0)
            rows[col] = row + 1
            boxes[n['id']] = {'x': MARGIN + col * (BOX_W + 70), 'y': MARGIN + row * (h + 30), 'w': BOX_W, 'h': h}
        for e in edges:
            if e['from'] != e['to']:
                arrows.append(_arrow(boxes[e['from']], boxes[e['to']], e['label']))
    elif kind == 'sequence':
        for i, n in enumerate(nodes):
            boxes[n['id']] = {'x': MARGIN + i * (BOX_W + 40), 'y': MARGIN, 'w': BOX_W, 'h': h}
        top = MARGIN + h + 30
        for i, e in enumerate(edges):
            a, b = boxes[e['from']], boxes[e['to']]
            y = top + i * 40
            x1 = a['x'] + BOX_W / 2
            x2 = b['x'] + BOX_W / 2 if a is not b else x1 + 40
            arrows.append({'x1': x1, 'y1': y, 'x2': x2, 'y2': y if a is not b else y + 14, 'label': e['label'],
                           'lx': round((x1 + x2) / 2, 1), 'ly': y - 6})
        bottom = top + max(len(edges) - 1, 0) * 40 + 30
        lifelines = [{'x': b['x'] + BOX_W / 2, 'y1': b['y'] + h, 'y2': bottom} for b in boxes.values()]
    else:  # layers: bands stacked top to bottom in the order given
        wide = BOX_W * 2 + 60
        for i, n in enumerate(nodes):
            boxes[n['id']] = {'x': MARGIN, 'y': MARGIN + i * (h + 30), 'w': wide, 'h': h}
        for i, e in enumerate(edges):
            if e['from'] != e['to']:
                arrows.append(_arrow(boxes[e['from']], boxes[e['to']], e['label'], (i % 5 - 2) * 18))
    out_boxes = [dict(boxes[n['id']], id=n['id'], lines=wrapped[n['id']]) for n in nodes]
    width = max(b['x'] + b['w'] for b in out_boxes) + MARGIN
    height = max([b['y'] + b['h'] for b in out_boxes] + [l['y2'] for l in lifelines]) + MARGIN
    return {'kind': kind, 'width': width, 'height': height, 'boxes': out_boxes, 'arrows': arrows,
            'lifelines': lifelines}


def _find_key(text, key, error):
    dec = json.JSONDecoder()
    s = text or ''
    for m in re.finditer(r'\{', s):
        try:
            obj, _end = dec.raw_decode(s[m.start():])
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and key in obj:
            return obj
    raise CoachError(error, 502)


def build_concept_prompt(concept, mode, question):
    return _CONCEPT_PROMPT.substitute(CONCEPT=_one_line(concept, MAX_CONCEPT), MODE=DRILL_MODES[mode],
                                      QUESTION=_one_line(question, MAX_SHORT), MAX_EXPLAIN=MAX_EXPLAIN)


def parse_concept_reply(text, deny=()):
    """The explanation from a provider reply, without first-person or denied sentences. Raises CoachError (502)."""
    obj = _find_key(text, 'explanation', 'The provider did not return an explanation. Try again.')
    out, _dropped = _scrub(_plain(obj.get('explanation'), MAX_EXPLAIN), deny)
    if not out:
        raise CoachError('The provider reply had no usable explanation. Try again.', 502)
    return out


def kb_items(profile):
    """The knowledge-base items a story may cite: [{id, kind, text}] (stories, role bullets, the person's answers,
    project bullets), each text with its role for context, capped in number and length."""
    idx = tailor._item_index(profile or {})
    out = []
    for iid, it in idx.items():
        if it['kind'] in STORY_KINDS and len(out) < MAX_KB_ITEMS:
            t = _one_line(it['text'], MAX_KB_ITEM)
            if t:
                out.append({'id': iid, 'kind': it['kind'], 'text': t})
    return out


def build_story_prompt(question, items, posting):
    head = '%s at %s' % (posting.get('title') or '', posting.get('company') or '') if posting.get('company') else (posting.get('title') or '')
    kb = '\n'.join('- [%s] (%s) %s' % (i['id'], i['kind'], i['text']) for i in items) or '(empty)'
    return _STORY_PROMPT.substitute(QUESTION=_one_line(question, MAX_SHORT), POSTING=_one_line(head, 300), KB=kb,
                                    MAX_STORIES=MAX_STORIES, MAX_STORY=MAX_STORY)


def parse_story_reply(text):
    """[(text, cites)] proposed by the provider, not yet checked. Raises CoachError (502) with no stories list."""
    obj = _find_key(text, 'stories', 'The provider did not return a stories list. Try again.')
    out = []
    for st in obj.get('stories') if isinstance(obj.get('stories'), list) else []:
        if len(out) >= MAX_STORIES:
            break
        t, cites = tailor._line(st)
        t = _plain(t, MAX_STORY)
        if t:
            out.append((t, cites))
    return out


def check_story(text, cites, profile, deny, posting):
    """'' when a story is backed by the knowledge base, else the plain reason it is not: it must cite profile items
    that exist, bring in no number, name, credential, skill or employer its cited items do not hold
    (tailor.check_line, the tailoring fact check), and match nothing on the deny list."""
    why = tailor.check_line(text, cites, profile or {}, tailor._item_index(profile or {}), tailor._vocab(profile or {}),
                            {'company': posting.get('company') or '', 'title': posting.get('title') or ''},
                            evidence_ok=True)   # a practice story is spoken, never printed: it may rest on an answer
    if why:
        return why
    if _denied(text, deny):
        return 'it matches your "Not true of me" list'
    return ''


def cite_labels(cites, profile):
    """A short label for each cited item, for the page: [{id, label}]."""
    idx = tailor._item_index(profile or {})
    return [{'id': c, 'label': _one_line(idx[c]['text'], 140) if c in idx else c} for c in cites]


# ---- pure: what a saved session may show now ------------------------------------

def _drop_denied(text, deny):
    """(text without sentences on the deny list, how many were dropped)."""
    kept, dropped = [], 0
    for sen in _sentences(text if isinstance(text, str) else ''):
        if _denied(sen, deny):
            dropped += 1
        else:
            kept.append(sen.strip())
    return ' '.join(kept), dropped


def screen_question(q, deny):
    """A saved question as it may be shown with today's deny list. Unchanged (the same keys) when nothing matches;
    else a copy with the matching parts left out and `withheld` naming them. A question whose own text matches is
    hidden whole: {id, hidden: True, withheld: ['question'], ...empty fields}."""
    if not deny:
        return q
    if _denied(q.get('question') or '', deny):
        return {'id': q.get('id'), 'hidden': True, 'question': '', 'answer': '', 'why': '', 'concepts': [],
                'diagram': None, 'needs_example': False, 'withheld': ['question']}
    out, marks = dict(q), []
    answer, n = _drop_denied(q.get('answer') or '', deny)
    if n:
        out['answer'], out['needs_example'] = answer, True
        marks.append('answer')
    why, n = _drop_denied(q.get('why') or '', deny)
    if n:
        out['why'] = why
        marks.append('why')
    concepts = [c for c in q.get('concepts') or [] if isinstance(c, str) and not _denied(c, deny)]
    if len(concepts) != len(q.get('concepts') or []):
        out['concepts'] = concepts
        marks.append('concepts')
    if q.get('diagram') is not None:
        d = clean_diagram(q.get('diagram'), deny)
        if d != clean_diagram(q.get('diagram')):
            out['diagram'] = d
            marks.append('diagram')
    if not marks:
        return q
    out['withheld'] = marks
    return out


def screen_run(run, deny):
    """A saved practice run as it may be shown with today's deny list: a matching interviewer question is hidden
    (ask '' and hidden: True), matching sentences of the feedback, the debrief and the rating notes are left out, and
    a rating of a matching concept is dropped. The person's own answers are shown as typed. Unchanged when nothing
    matches; else a copy with `withheld` set to how many parts were left out."""
    if not deny or not isinstance(run, dict):
        return run
    out, hits = dict(run), 0
    turns = []
    for t in run.get('turns') or []:
        if isinstance(t, dict) and _denied(t.get('ask') or '', deny):
            t, hits = dict(t, ask='', hidden=True), hits + 1
        turns.append(t)
    out['turns'] = turns
    for key in ('feedback', 'debrief'):
        text, n = _drop_denied(run.get(key) or '', deny)
        if n:
            out[key], hits = text, hits + n
    rates = []
    for c in run.get('concepts') or []:
        if not isinstance(c, dict) or _denied(c.get('concept') or '', deny):
            hits += 1
            continue
        note, n = _drop_denied(c.get('note') or '', deny)
        rates.append(dict(c, note=note) if n else c)
        hits += n
    out['concepts'] = rates
    if not hits:
        return run
    out['withheld'] = hits
    return out


def screen_session(rec, deny):
    """A copy of a saved session as it may be shown with today's deny list (see screen_question and screen_run).
    Equal to the record when nothing matches; else `withheld` counts the questions with something left out."""
    if not deny:
        return rec
    out = dict(rec)
    qs = [screen_question(q, deny) for q in rec.get('questions') or [] if isinstance(q, dict)]
    out['questions'] = qs
    if 'practice' in rec:
        out['practice'] = [screen_run(r, deny) for r in rec.get('practice') or [] if isinstance(r, dict)]
    n = sum(1 for q in qs if q.get('withheld'))
    if n:
        out['withheld'] = n
    elif out == rec:
        return rec
    return out


# ---- pure: practice (R3) -------------------------------------------------------

def transcript_text(turns):
    lines = []
    for t in turns or []:
        if not isinstance(t, dict) or t.get('hidden'):
            continue
        lines.append('Interviewer: ' + _one_line(t.get('ask'), MAX_SHORT))
        if t.get('answer'):
            lines.append('Candidate: ' + _one_line(t.get('answer'), MAX_ANSWER))
        elif t.get('skipped'):
            lines.append('Candidate: (skipped)')
    return '\n'.join(lines) or '(none)'


def build_followup_prompt(question, turns):
    return _FOLLOWUP_PROMPT.substitute(QUESTION=_one_line(question, MAX_SHORT), TRANSCRIPT=transcript_text(turns),
                                       MAX_ASK=MAX_ASK)


def parse_followup_reply(text, deny=()):
    """The follow-up question from a provider reply, or None when the provider asks nothing more (or the question it
    asks is on the deny list). Raises CoachError (502) with no follow_up key."""
    obj = _find_key(text, 'follow_up', 'The provider did not say whether to follow up. Try again.')
    ask = _one_line(obj.get('follow_up'), MAX_ASK) if isinstance(obj.get('follow_up'), str) else ''
    return ask if ask and not _denied(ask, deny) else None


def build_feedback_prompt(q, notes, turns):
    return _FEEDBACK_PROMPT.substitute(
        QUESTION=_one_line(q.get('question'), MAX_SHORT), ANSWER=_plain(q.get('answer'), MAX_FIELD) or '(none)',
        CONCEPTS='\n'.join('- ' + c for c in q.get('concepts') or []) or '(none)',
        NOTES=_plain(notes, MAX_USER_NOTES) or '(none)', TRANSCRIPT=transcript_text(turns),
        MAX_FEEDBACK=MAX_FEEDBACK, MAX_DEBRIEF=MAX_DEBRIEF)


def _check_sentences(text, deny, nums):
    """Sentences kept: none on the deny list, none with a number found in no source."""
    kept = []
    for sen in _sentences(text):
        if _denied(sen, deny) or any(n not in nums for n in _NUM.findall(sen)):
            continue
        kept.append(sen.strip())
    return ' '.join(kept)


def parse_feedback_reply(text, concepts, sources, deny=()):
    """{feedback, debrief, concepts: [{concept, rating, note}]} from a provider reply. A sentence on the deny list,
    or one with a number that appears in none of `sources` (the answers, the notes, the answer to study), is dropped.
    Only the question's own `concepts` may be rated, spelled as the session spells them. Raises CoachError (502)."""
    obj = _find_key(text, 'feedback', 'The provider did not return feedback. Try again.')
    nums = set(_NUM.findall(' '.join(s for s in sources if isinstance(s, str))))
    feedback = _check_sentences(_plain(obj.get('feedback'), MAX_FEEDBACK), deny, nums)
    debrief = _check_sentences(_plain(obj.get('debrief'), MAX_DEBRIEF), deny, nums)
    if not feedback and not debrief:
        raise CoachError('The provider reply had no usable feedback. Try again.', 502)
    known = {c.lower(): c for c in concepts or [] if isinstance(c, str)}
    rates, seen = [], set()
    for c in obj.get('concepts') if isinstance(obj.get('concepts'), list) else []:
        if not isinstance(c, dict) or not isinstance(c.get('concept'), str):
            continue
        name = known.get(c['concept'].strip().lower())
        if not name or name in seen or c.get('rating') not in RATINGS or _denied(name, deny):
            continue
        seen.add(name)
        rates.append({'concept': name, 'rating': c['rating'],
                      'note': _check_sentences(_one_line(c.get('note'), MAX_RATING_NOTE), deny, nums)})
    return {'feedback': feedback, 'debrief': debrief, 'concepts': rates}


def tally_weak(sessions):
    """Weak concepts across sessions, from the ratings of finished practice runs: [{concept, weak, ok, last_rating,
    last_at, sessions}] for each concept rated weak at least once, the ones still weak (last rated weak) first, then
    by how often. `sessions` is a list of records already screened against the deny list."""
    acc = {}
    for rec in sessions:
        for run in rec.get('practice') or []:
            if not isinstance(run, dict) or run.get('status') != 'done':
                continue
            at = run.get('finished_at') or ''
            for c in run.get('concepts') or []:
                if not isinstance(c, dict) or c.get('rating') not in RATINGS or not isinstance(c.get('concept'), str):
                    continue
                key = c['concept'].lower()
                e = acc.setdefault(key, {'concept': c['concept'], 'weak': 0, 'ok': 0, 'last_rating': '', 'last_at': '',
                                         'sessions': set()})
                e[c['rating']] += 1
                e['sessions'].add(rec.get('id'))
                if at >= e['last_at']:
                    e['last_rating'], e['last_at'], e['concept'] = c['rating'], at, c['concept']
    out = [dict(e, sessions=len(e['sessions'])) for e in acc.values() if e['weak']]
    out.sort(key=lambda e: (e['last_rating'] != 'weak', -e['weak'], e['concept'].lower()))
    return out


# ---- storage ---------------------------------------------------------------

def _dir():
    d = sessions_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _file(session_id):
    if not isinstance(session_id, str) or not _ID.fullmatch(session_id):
        raise CoachError('No prep session with that id.', 404)
    return sessions_dir() / (session_id + '.json')


def _write(rec):
    d = _dir()
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix='.ps-', suffix='.tmp')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write('\n')
        os.replace(tmp, d / (rec['id'] + '.json'))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read(f):
    try:
        rec = json.loads(f.read_text('utf-8'))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and rec.get('id') == f.stem else None


def _profile_and_deny():
    """(profile, deny list). The deny list is the profile's deny phrases plus the claims.json deny patterns. An
    unreadable profile refuses rather than checking nothing."""
    try:
        prof = profile_mod.load() if profile_mod.exists() else {}
    except profile_mod.ProfileError:
        raise CoachError('The saved profile is not valid, so its "Not true of me" list cannot be checked. Fix it first.')
    return prof, fact_guard.deny_list(prof)


def _complete(prompt, provider):
    try:
        comp = (provider or Provider()).complete(prompt)
    except ProviderOff:
        raise CoachError('No provider is set. Set one first.', 409)
    except ProviderError as e:
        raise CoachError('The provider failed: %s' % e, 502)
    if getattr(comp, 'truncated', False):
        raise CoachError('The provider reply was cut off before it finished. Try again.', 502)
    return getattr(comp, 'text', '')


def _question(rec, qid):
    if isinstance(qid, str) and _QID.fullmatch(qid):
        for i, q in enumerate(rec.get('questions') or []):
            if q.get('id') == qid:
                return i, q
    raise CoachError('No question with that id in this session.', 404)


def _update(session_id, change):
    """Re-read the session under the lock, apply change(rec) and save it. Returns the saved record."""
    f = _file(session_id)
    with _lock:
        rec = _read(f)
        if rec is None:
            raise CoachError('No prep session with that id.', 404)
        change(rec)
        _write(rec)
    return rec


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _summary(rec):
    return {k: rec.get(k) for k in ('id', 'posting_id', 'title', 'company', 'round_id', 'created_at')} | {
        'questions': len(rec.get('questions') or [])}


# ---- entry points (each guarded) -------------------------------------------

def new_session(posting_id, body, provider=None):
    """Make and save a session. body: {recruiter_email, format_notes, round_id}. Returns the saved session."""
    modules.require_enabled(MODULE)
    if not isinstance(body, dict):
        raise CoachError('The request body must be a JSON object.')
    email, notes = body.get('recruiter_email') or '', body.get('format_notes') or ''
    if not isinstance(email, str) or not isinstance(notes, str):
        raise CoachError('The recruiter email and format notes must be text.')
    if len(email) > MAX_EMAIL:
        raise CoachError('The recruiter email is too long (at most %d characters).' % MAX_EMAIL)
    if len(notes) > MAX_NOTES:
        raise CoachError('The format notes are too long (at most %d characters).' % MAX_NOTES)
    pid = str(posting_id or '').strip()
    posting = next((p for p in postings.load_all() if p.id == pid), None) if pid else None
    if posting is None:
        raise CoachError('No posting with that id.', 404)
    round_id = str(body.get('round_id') or '').strip()
    rounds = [dict(r, this=r['id'] == round_id) for r in interviews.listing() if r.get('posting_id') == pid]
    if round_id and not any(r['this'] for r in rounds):
        raise CoachError('That interview round is not recorded for this posting.', 404)
    _prof, deny = _profile_and_deny()
    prompt = build_prompt(posting, rounds, email, notes)
    try:
        comp = (provider or Provider()).complete(prompt)
    except ProviderOff:
        raise CoachError('No provider is set, so no questions can be made. Set one first.', 409)
    except ProviderError as e:
        raise CoachError('The provider failed: %s' % e, 502)
    if getattr(comp, 'truncated', False):
        raise CoachError('The provider reply was cut off before it finished. Try again.', 502)
    qs = parse_reply(getattr(comp, 'text', ''), deny)
    rec = {'schema': 1, 'id': 'ps-' + uuid.uuid4().hex[:12], 'posting_id': pid, 'title': posting.title,
           'company': posting.company, 'round_id': round_id or None,
           'created_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
           'inputs': {'recruiter_email': _plain(email, MAX_EMAIL), 'format_notes': _plain(notes, MAX_NOTES)},
           'questions': qs}
    with _lock:
        _write(rec)
    return rec


def list_sessions():
    """Saved sessions, newest first, as summaries (no answers or pasted text)."""
    modules.require_enabled(MODULE)
    d = sessions_dir()
    if not d.is_dir():
        return []
    out = [_summary(r) for r in (_read(f) for f in d.glob('ps-*.json') if _ID.fullmatch(f.stem)) if r]
    out.sort(key=lambda s: (s.get('created_at') or '', s['id']), reverse=True)
    return out


def _load(session_id):
    rec = _read(_file(session_id))
    if rec is None:
        raise CoachError('No prep session with that id.', 404)
    return rec


def _screened(session_id):
    """(profile, deny list, the session as it may be shown now)."""
    prof, deny = _profile_and_deny()
    return prof, deny, screen_session(_load(session_id), deny)


def get_session(session_id):
    """A saved session as it may be shown now: the current deny list is run again over its generated text."""
    modules.require_enabled(MODULE)
    return _screened(session_id)[2]


def delete_session(session_id):
    modules.require_enabled(MODULE)
    f = _file(session_id)
    with _lock:
        try:
            f.unlink()
        except FileNotFoundError:
            raise CoachError('No prep session with that id.', 404)
    return True


# ---- the study view (R2), each guarded ---------------------------------------------

def _not_hidden(q):
    if q.get('hidden'):
        raise CoachError('This question is hidden because it now matches your "Not true of me" list.')


def _drill_key(mode, concept):
    return mode + ':' + concept.lower()


def _verified_stories(entry, prof, deny, rec):
    """The cached stories that still pass check_story against the profile as it is now, with labels for their cites."""
    out = []
    for st in (entry or {}).get('items') or []:
        if not isinstance(st, dict) or not isinstance(st.get('text'), str):
            continue
        cites = tailor._cites(st.get('cites'))
        if not check_story(st['text'], cites, prof, deny, rec):
            out.append({'text': st['text'], 'cites': cites, 'items': cite_labels(cites, prof)})
    return out


def study_question(session_id, qid):
    """Everything the study page shows for one question: the question, where it sits in the session, the diagram
    layout, the person's notes, the cached concept explanations, and the cached stories that still pass the fact
    check and the deny list (re-checked now against the current profile). `story_gap` is true when none does."""
    modules.require_enabled(MODULE)
    prof, deny, rec = _screened(session_id)
    i, q = _question(rec, qid)
    qs = rec['questions']
    drills = {}
    for key, d in (rec.get('drills') or {}).items():
        if isinstance(d, dict) and str(d.get('concept') or '').lower() in (c.lower() for c in q.get('concepts') or []):
            text, _ = _scrub(_plain(d.get('text'), MAX_EXPLAIN), deny)   # the deny list may have grown since
            if text:
                drills[key] = {'concept': d['concept'], 'mode': d.get('mode'), 'text': text, 'made_at': d.get('made_at')}
    entry = (rec.get('stories') or {}).get(qid)
    stories = _verified_stories(entry, prof, deny, rec)
    return {'session': _summary(rec), 'index': i, 'count': len(qs),
            'prev': qs[i - 1]['id'] if i > 0 else None, 'next': qs[i + 1]['id'] if i + 1 < len(qs) else None,
            'question': q, 'layout': diagram_layout(q.get('diagram')),
            'notes': (rec.get('notes') or {}).get(qid) or '', 'drills': drills,
            'stories': stories, 'story_tried': entry is not None, 'story_gap': not stories,
            'story_set_aside': ((entry or {}).get('set_aside') or []) if not stories else [],
            'gap_text': GAP}


def save_notes(session_id, qid, body):
    """Save the person's own notes on one question (plain text, at most MAX_USER_NOTES). Returns the saved text."""
    modules.require_enabled(MODULE)
    if not isinstance(body, dict) or not isinstance(body.get('notes'), str):
        raise CoachError('The notes must be text.')
    if len(body['notes']) > MAX_USER_NOTES:
        raise CoachError('The notes are too long (at most %d characters).' % MAX_USER_NOTES)
    text = _plain(body['notes'], MAX_USER_NOTES)

    def change(rec):
        _question(rec, qid)
        notes = rec.setdefault('notes', {})
        if text:
            notes[qid] = text
        else:
            notes.pop(qid, None)
    _update(session_id, change)
    return text


def drill_concept(session_id, body, provider=None):
    """An explanation of one of the session's concepts, made on demand and cached in the session.
    body: {concept, mode: 'simpler' | 'deeper', refresh: bool}. Only a concept the session already lists is
    accepted, so no free text reaches the provider here. Returns {concept, mode, text, made_at, cached}."""
    modules.require_enabled(MODULE)
    if not isinstance(body, dict):
        raise CoachError('The request body must be a JSON object.')
    mode, want = body.get('mode'), body.get('concept')
    if mode not in DRILL_MODES:
        raise CoachError('The mode must be simpler or deeper.')
    if not isinstance(want, str) or not want.strip():
        raise CoachError('Name the concept to explain.')
    _prof, deny, rec = _screened(session_id)   # a concept now on the deny list is not offered
    concept, question = None, ''
    for q in rec.get('questions') or []:
        for c in q.get('concepts') or []:
            if c.lower() == want.strip().lower():
                concept, question = c, q.get('question') or ''
                break
        if concept:
            break
    if concept is None:
        raise CoachError('That concept is not in this session.', 404)
    key = _drill_key(mode, concept)
    cached = (rec.get('drills') or {}).get(key)
    if isinstance(cached, dict) and cached.get('text') and body.get('refresh') is not True:
        text, _ = _scrub(_plain(cached['text'], MAX_EXPLAIN), deny)
        if text:
            return {'concept': concept, 'mode': mode, 'text': text, 'made_at': cached.get('made_at'), 'cached': True}
    text = parse_concept_reply(_complete(build_concept_prompt(concept, mode, question), provider), deny)
    entry = {'concept': concept, 'mode': mode, 'text': text, 'made_at': _now()}
    _update(session_id, lambda r: r.setdefault('drills', {}).__setitem__(key, entry))
    return dict(entry, cached=False)


def make_story(session_id, qid, provider=None):
    """Ask the provider for up to MAX_STORIES stories for one question, told only from the knowledge base. Each must
    pass check_story; the rest are set aside with their reason. With an empty knowledge base the provider is not
    called. Saved in the session, then returned as study_question shows it."""
    modules.require_enabled(MODULE)
    prof, deny, rec = _screened(session_id)
    _i, q = _question(rec, qid)
    _not_hidden(q)
    items = kb_items(prof)
    kept, set_aside = [], []
    if items:
        reply = _complete(build_story_prompt(q['question'], items, rec), provider)
        for text, cites in parse_story_reply(reply):
            why = check_story(text, cites, prof, deny, rec)
            if why:
                set_aside.append(why)
            else:
                kept.append({'text': text, 'cites': cites})
    else:
        set_aside.append('your knowledge base has no stories, bullets or answers yet')
    entry = {'items': kept, 'set_aside': set_aside, 'made_at': _now()}
    _update(session_id, lambda r: (_question(r, qid), r.setdefault('stories', {}).__setitem__(qid, entry)))
    return study_question(session_id, qid)


# ---- practice (R3), each guarded --------------------------------------------------

def _run(rec, run_id):
    if isinstance(run_id, str) and _RUN_ID.fullmatch(run_id):
        for r in rec.get('practice') or []:
            if isinstance(r, dict) and r.get('id') == run_id:
                return r
    raise CoachError('No practice run with that id in this session.', 404)


def _link(rec):
    """Where the session sits in the interview record: {status, round} (the round the session is for, else the next
    upcoming round recorded for the posting; None when there is none)."""
    pid = rec.get('posting_id')
    rounds = [r for r in interviews.listing() if r.get('posting_id') == pid]
    mine = next((r for r in rounds if r.get('id') == rec.get('round_id')), None)
    pick = mine or next((r for r in rounds if r.get('upcoming')), None)
    status = next((a.get('status') or '' for a in track.listing() if a.get('posting_id') == pid), '')
    rnd = None
    if pick:
        rnd = {k: pick.get(k) for k in ('id', 'kind', 'scheduled_on', 'scheduled_time', 'outcome', 'days_until')}
        rnd['this_session'] = mine is not None
    return {'status': status, 'round': rnd}


def _run_view(run):
    turns = run.get('turns') or []
    open_ = run.get('status') == 'open'
    return dict(run, can_answer=open_ and bool(turns) and not turns[-1].get('answer') and not turns[-1].get('skipped'),
                can_finish=open_ and any(t.get('answer') for t in turns),
                followups_left=max(0, MAX_FOLLOWUPS - sum(1 for t in turns if t.get('kind') == 'followup')))


def practice_page(session_id, qid):
    """What the practice page shows for one question: the question (screened), where it sits, the interview record
    link, its practice runs newest first (screened) and the weak concepts across sessions that this question uses."""
    modules.require_enabled(MODULE)
    _prof, deny, rec = _screened(session_id)
    i, q = _question(rec, qid)
    qs = rec['questions']
    runs = [_run_view(r) for r in rec.get('practice') or [] if r.get('qid') == qid]
    runs.sort(key=lambda r: (r.get('started_at') or '', r.get('id') or ''), reverse=True)
    mine = {c.lower() for c in q.get('concepts') or []}
    return {'session': _summary(rec), 'index': i, 'count': len(qs),
            'prev': qs[i - 1]['id'] if i > 0 else None, 'next': qs[i + 1]['id'] if i + 1 < len(qs) else None,
            'question': q, 'link': _link(rec), 'has_notes': bool((rec.get('notes') or {}).get(qid)),
            'runs': runs, 'weak': [w for w in _weak(deny) if w['concept'].lower() in mine],
            'max_followups': MAX_FOLLOWUPS}


def start_practice(session_id, body):
    """Start a practice run on one question (no provider call: the first thing asked is the question itself).
    body: {qid}. Returns the run."""
    modules.require_enabled(MODULE)
    if not isinstance(body, dict):
        raise CoachError('The request body must be a JSON object.')
    qid = body.get('qid')
    _prof, _deny, rec = _screened(session_id)
    _i, q = _question(rec, qid)
    _not_hidden(q)
    run = {'id': 'pr-' + uuid.uuid4().hex[:10], 'qid': qid, 'status': 'open', 'started_at': _now(),
           'turns': [{'kind': 'question', 'ask': q['question']}]}

    def change(r):
        _question(r, qid)
        runs = [x for x in r.get('practice') or [] if isinstance(x, dict)]
        while len(runs) >= MAX_RUNS:
            old = next((x for x in runs if x.get('status') == 'done'), runs[0])
            runs.remove(old)
        r['practice'] = runs + [run]
    _update(session_id, change)
    return _run_view(run)


def practice_answer(session_id, run_id, body, provider=None):
    """Save the answer to what was just asked (text only: typed, or words the page heard on this computer), then ask
    the provider for a follow-up that probes it, while fewer than MAX_FOLLOWUPS were asked. body: {answer, spoken}.
    Nothing is saved when the provider fails, so the answer can be sent again. Returns the run."""
    modules.require_enabled(MODULE)
    if not isinstance(body, dict) or not isinstance(body.get('answer'), str):
        raise CoachError('The answer must be text.')
    if len(body['answer']) > MAX_ANSWER:
        raise CoachError('The answer is too long (at most %d characters).' % MAX_ANSWER)
    text = _plain(body['answer'], MAX_ANSWER)
    if not text:
        raise CoachError('Type or say an answer first, or press Finish.')
    _prof, deny, rec = _screened(session_id)
    run = _run_view(_run(rec, run_id))
    if not run['can_answer']:
        raise CoachError('This practice run has nothing waiting for an answer.', 409)
    _i, q = _question(rec, run['qid'])
    _not_hidden(q)
    turns = [dict(t) for t in run['turns']]
    turns[-1].update(answer=text)
    follow = None
    if run['followups_left'] > 0:
        follow = parse_followup_reply(_complete(build_followup_prompt(q['question'], turns), provider), deny)

    def change(r):
        rr = _run_view(_run(r, run_id))
        if not rr['can_answer'] or len(rr['turns']) != len(turns):
            raise CoachError('This practice run changed meanwhile. Open it again.', 409)
        live = _run(r, run_id)
        live['turns'][-1].update(answer=text, spoken=body.get('spoken') is True, answered_at=_now())
        if follow:
            live['turns'].append({'kind': 'followup', 'ask': follow})
    saved = _update(session_id, change)
    return _run_view(screen_run(_run(saved, run_id), deny))


def finish_practice(session_id, run_id, provider=None):
    """End a run: a follow-up still waiting is marked skipped, and the provider gives feedback against the answer to
    study, the concepts and the person's notes, a debrief and a rating per concept (parse_feedback_reply). The run
    must have at least one answer. Returns the finished run."""
    modules.require_enabled(MODULE)
    _prof, deny, rec = _screened(session_id)
    run = _run_view(_run(rec, run_id))
    if run.get('status') != 'open':
        raise CoachError('This practice run is already finished.', 409)
    if not run['can_finish']:
        raise CoachError('Answer the question at least once before asking for feedback.')
    _i, q = _question(rec, run['qid'])
    _not_hidden(q)
    turns = [dict(t) for t in run['turns']]
    if not turns[-1].get('answer'):
        turns[-1]['skipped'] = True
    notes = (rec.get('notes') or {}).get(run['qid']) or ''
    reply = _complete(build_feedback_prompt(q, notes, turns), provider)
    sources = [t.get('answer') or '' for t in turns] + [notes, q.get('answer') or '']
    fb = parse_feedback_reply(reply, q.get('concepts') or [], sources, deny)

    def change(r):
        live = _run(r, run_id)
        if live.get('status') != 'open' or len(live.get('turns') or []) != len(turns):
            raise CoachError('This practice run changed meanwhile. Open it again.', 409)
        if turns[-1].get('skipped'):
            live['turns'][-1]['skipped'] = True
        live.update(fb, status='done', finished_at=_now())
    saved = _update(session_id, change)
    return _run_view(screen_run(_run(saved, run_id), deny))


def _weak(deny):
    d = sessions_dir()
    if not d.is_dir():
        return []
    recs = [screen_session(r, deny) for r in (_read(f) for f in d.glob('ps-*.json') if _ID.fullmatch(f.stem)) if r]
    return tally_weak(recs)


def weak_concepts():
    """Concepts rated weak in practice, across every saved session (tally_weak), with today's deny list applied."""
    modules.require_enabled(MODULE)
    _prof, deny = _profile_and_deny()
    return _weak(deny)
