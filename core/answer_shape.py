"""The shape of an answer, in plain code with no model: does it say where, when, and how much?

Used by all three question loops (the Fit check in core/fit.py, the questions on a pick and Common gaps in
core/fitq.py). An answer is checked for three things:
- where: an employer, project or entry the profile knows, named in the answer; one the person chose or confirmed in
  the form (a role or project the app preselected is only its guess and never counts by itself: see place());
  or a new name with a role ("as lead engineer at Northwind", "for Contoso");
- when: a year, a range, or "now" (currently, this year, three years ago...);
- a number: a count, size, percentage, money or time.
When something is missing the loop asks ONE follow-up that names only what is missing, with a short reason; the answer
and its follow-up are kept together. At most two rounds per question: the ask and one follow-up, never a third.
Two exits on every question and follow-up: "I have never done that" declines it, "That's all I have" keeps what was
written as partial. Nothing here reads the text for meaning: it only looks for these three shapes, and no word of
the answer is changed, added or inferred.
"""
import re

from . import match

DIMENSIONS = ('where', 'when', 'number')
OPEN, FOLLOWING_UP, COMPLETE, PARTIAL, DECLINED = 'open', 'following up', 'complete', 'partial', 'declined'
STATES = (OPEN, FOLLOWING_UP, COMPLETE, PARTIAL, DECLINED)
MAX_ROUNDS = 2          # the ask, and at most one follow-up
NEVER, ENOUGH = 'never', 'enough'   # the two exits: "I have never done that", "That's all I have"
EXIT_LABELS = {NEVER: 'I have never done that', ENOUGH: "That's all I have"}

_MONTHS = {'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
           'november', 'december', 'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec',
           'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'i', 'the', 'a', 'an'}
_NAME = r"[A-Z][\w&.'\-]*"
_NEW_PLACE = re.compile(r"\b(?:at|for|with|joined|inside|within)\s+(?:the\s+)?(%s(?:\s+%s)*)" % (_NAME, _NAME))
_YEAR = re.compile(r"\b(?:19|20)\d{2}s?\b|(?<![\w'])'\d{2}\b")
_WHEN = re.compile(r"\b(?:now|nowadays|currently|current|today|present|presently|these days|this year|last year|"
                   r"this quarter|last quarter|this month|last month|recently|since|ago|ongoing)\b", re.I)
_NUMBER_WORDS = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|"
                           r"thirty|forty|fifty|hundred|hundreds|thousand|thousands|million|millions|billion|"
                           r"billions|dozen|dozens|half|double|doubled|twice|triple|tripled|tenfold)\b", re.I)
_DIGIT = re.compile(r"\d")
_MONEY_PCT = re.compile(r"[%$€£¥]|\bpercent\b|\bper cent\b", re.I)


def _known_names(profile):
    """The names of the places the profile knows: employers, job titles, projects, schools."""
    out = set()
    for r in profile.get('roles') or []:
        out.update(x for x in (r.get('company'), r.get('title')) if x)
    for p in profile.get('projects') or []:
        out.add(p.get('name') or '')
    for e in profile.get('education') or []:
        out.add(e.get('school') or '')
    return {n.strip() for n in out if len(n.strip()) >= 2}


def place(chosen, suggested, confirmed=False):
    """The form's role or project as 'where': only when the person changed the app's preselection or confirmed it.
    An untouched preselected role is the app's guess, so it is not the person's answer ('')."""
    chosen = chosen if isinstance(chosen, str) else ''
    if not chosen:
        return ''
    return chosen if (confirmed is True or chosen != (suggested or '')) else ''


def label(profile, entry_id):
    """How a role or project is named in a question: 'Title at Company', or the project's name ('' when unknown)."""
    for r in profile.get('roles') or []:
        if r.get('id') == entry_id:
            return ' at '.join(x for x in (r.get('title'), r.get('company')) if x) or entry_id
    for p in profile.get('projects') or []:
        if p.get('id') == entry_id:
            return p.get('name') or entry_id
    return ''


def has_where(text, profile, place=''):
    if place:
        return True   # an entry the person chose in the form (a role or project the profile knows, or a new one)
    low = text.casefold()
    for name in _known_names(profile):
        if re.search(r'(?<!\w)%s(?!\w)' % re.escape(name.casefold()), low):
            return True
    for m in _NEW_PLACE.finditer(text):
        words = m.group(1).split()
        if words and words[0].strip(".'").casefold() not in _MONTHS:
            return True
    return False


def has_when(text):
    return bool(_YEAR.search(text) or _WHEN.search(text))


def has_number(text):
    rest = _YEAR.sub(' ', text)   # a year alone is a when, not a number
    return bool(_DIGIT.search(rest) or _MONEY_PCT.search(rest) or _NUMBER_WORDS.search(rest))


def missing(text, profile, place=''):
    """The dimensions the answer does not show, in DIMENSIONS order: [] when it is complete."""
    t = text or ''
    have = {'where': has_where(t, profile, place), 'when': has_when(t), 'number': has_number(t)}
    return [d for d in DIMENSIONS if not have[d]]


def follow_up(gaps, offer=''):
    """The one follow-up question, naming only what is missing ('' when nothing is). offer: the label of a role the
    app preselected, asked about instead of a bare "which employer" (a one-click yes confirms it)."""
    parts = []
    if 'where' in gaps and offer:
        parts.append('Was this at %s, or somewhere else?' % offer)
        if 'when' in gaps:
            parts.append('Roughly which year?')
    elif 'where' in gaps and 'when' in gaps:
        parts.append('Which employer or project was that at, and roughly when?')
    elif 'where' in gaps:
        parts.append('Which employer or project was that at?')
    elif 'when' in gaps:
        parts.append('Roughly which year?')
    if 'number' in gaps:
        parts.append('Is there a number you can put on it: how many, how big, how much faster?')
    return ' '.join(parts)


_WHY = {'where': 'no employer or project was named', 'when': 'no timeframe was named', 'number': 'no number was given'}


def reason(gaps):
    """Why the follow-up was asked, in one short line ('' when nothing is missing)."""
    said = [_WHY[d] for d in DIMENSIONS if d in gaps]
    if not said:
        return ''
    return 'Asked because ' + (said[0] if len(said) == 1 else ', '.join(said[:-1]) + ' and ' + said[-1]) + '.'


def merge(first, second):
    """The answer and its follow-up, kept together in the person's own words."""
    return ' '.join(x.strip() for x in (first or '', second or '') if x and x.strip())


def settle(round_, gaps, exit_=None):
    """The state after a round: (state, ask a follow-up?). round_ is 1 for the ask, 2 for the follow-up."""
    if exit_ == NEVER:
        return DECLINED, False
    if exit_ == ENOUGH:
        return PARTIAL, False
    if not gaps:
        return COMPLETE, False
    if round_ < MAX_ROUNDS:
        return FOLLOWING_UP, True
    return PARTIAL, False   # the cap: never a third round


def pending_view(pending):
    """What a question carries while its follow-up is open; `offer` ({id, label}) when it asks about a preselected
    role, so the form can show a one-click "Yes, at <role>"."""
    gaps = pending.get('missing') or []
    offer = pending.get('offer') or None
    return {'state': FOLLOWING_UP, 'follow_up': True, 'reason': reason(gaps), 'missing': list(gaps),
            'follow_up_question': follow_up(gaps, offer['label'] if offer else ''), 'offer': offer,
            'so_far': pending.get('text') or ''}


def offer_for(gaps, profile, chosen):
    """{id, label} of the preselected entry to ask about when 'where' is missing, else None."""
    name = label(profile, chosen) if chosen and 'where' in gaps else ''
    return {'id': chosen, 'label': name} if name else None


def _term(profile, requirement):
    found = [m.group(0) for m in (match._term_rx(t).search(requirement) for t in match._vocab(profile, {})) if m]
    if found:
        return max(found, key=len)   # the posting's own spelling of the longest known term
    req = ' '.join(requirement.split()).rstrip('.')
    return req if len(req) <= 60 else req[:57].rstrip() + '...'


def would_add(profile, requirement, place=''):
    """One line on what an answer would unlock, from the requirement and the matched role; no model writes it."""
    term = _term(profile, requirement)
    role = next((r for r in profile.get('roles') or [] if r.get('id') == place), None) if place else None
    if role is not None:
        name = role.get('company') or role.get('title') or 'that'
        return "Would add: a bullet under your %s role for '%s'." % (name, term)
    project = next((p for p in profile.get('projects') or [] if p.get('id') == place), None) if place else None
    if project is not None:
        return "Would add: a bullet under your %s project for '%s'." % (project.get('name') or 'that', term)
    return "Would add: a line in your knowledge base for '%s'." % term
