"""Ranking: how a candidate posting is ordered for triage.

Every preference (seniority floor, branch ranks, home city, comp floor, skip lists,
scoring axes) is read from the profile's `preferences` block. Functions take an
optional `prefs` argument (a preferences dict or a whole profile); with none given
they read the saved profile, and with no profile they use neutral defaults.
"""
import re
from datetime import date, datetime

from . import profile as _profile

DEFAULT_RANK = {'hands-on': 0, 'leader': 1, 'ic': 2}
RANK_OTHER = 3
SCORE_VERSION = 'fit-score@2'
UNSTAMPED_VERSION = 'fit-score@1'
SENIORITY_GAP_PENALTY = 3.0
BAND_HIDDEN = 2

# Seniority levels, lowest first. A posting's level comes from its title.
LEVELS = ('junior', 'mid', 'senior', 'lead', 'staff', 'manager', 'director', 'executive')
_LEVEL_ALIASES = {'jr': 'junior', 'entry': 'junior', 'intern': 'junior', 'intermediate': 'mid', 'sr': 'senior',
                  'principal': 'staff', 'vp': 'director', 'head': 'director', 'chief': 'executive',
                  'exec': 'executive', 'c-level': 'executive'}

BELOW_TITLE_RX = re.compile('\\b(junior|jr\\.?|associate|assistant|intern|internship|graduate|entry[\\s-]level|coordinator|trainee)\\b', re.I)
ABOVE_TITLE_RX = re.compile('\\b(svp|evp|senior\\s+vice[\\s-]president|executive\\s+vice[\\s-]president|chief\\s+(?:\\w+\\s+){1,2}officer|c[teio]o|(?<!vice )(?<!vice-)(?<!vice\\u00a0)president)\\b', re.I)
_EXEC_RX = re.compile('\\b(chief|cto|ceo|coo|cio|svp|evp|founder|(?<!vice )(?<!vice-)president)\\b', re.I)
_DIRECTOR_RX = re.compile('\\b(director|directeur|directrice|vp|avp|vice[\\s-]president|head)\\b', re.I)
_MANAGER_RX = re.compile('\\bmanager\\b|\\bgestionnaire\\b', re.I)
_STAFF_RX = re.compile('\\b(staff|principal|principale|distinguished|fellow)\\b', re.I)
_LEAD_RX = re.compile('^lead\\s+|\\b(tech(nical)?|team|engineering|development|software)\\s+lead\\b', re.I)
_SENIOR_RX = re.compile('\\b(senior|sr\\.?)\\b', re.I)
YEARS_RX = re.compile('(\\d{1,2})\\s*(?:\\+|\\bplus\\b)?\\s*(?:(?:-|\\u2013|to)\\s*(\\d{1,2})\\s*\\+?\\s*)?years?\\b', re.I)
REQUIREMENT_NEAR_RX = re.compile('experience|leadership|managing|management|engineering|software|required|minimum', re.I)

AGE_UNKNOWN = 1000000.0
DAYS_UNKNOWN = 10 ** 6
FRESH_HOURS = 24
FRESH_DAYS = 0
MAX_POSTED_DAYS = 7


def text(v):
    if v is None:
        return ''
    if isinstance(v, float) and v != v:
        return ''
    return str(v).strip()


# ---- preferences --------------------------------------------------------

_DEFAULT_PREFS = {
    'home_location': {'city': '', 'region': '', 'country': '', 'city_pattern': ''},
    'locations': [],
    'seniority_floor': '',
    'comp_floor': None,
    'comp_currency': '',
    'role_family': '',
    'languages': [],
    'branch_ranks': {},
    'branch_weights': {},
    'skip_lists': {'companies': [], 'titles': [], 'keywords': []},
    'scoring_axes': [],
}
_PREF_CACHE = {}


def _merge(raw):
    out = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
           for k, v in _DEFAULT_PREFS.items()}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if k in ('home_location', 'skip_lists') and isinstance(v, dict):
            out[k].update(v)
        elif k in out:
            out[k] = v
    return out


def preferences(source=None):
    """Return the preferences dict (defaults filled in).

    `source` may be a preferences dict, a whole profile (has a `preferences` key) or None to read the saved
    profile. A missing or invalid profile gives the neutral defaults. The saved profile is cached by mtime.
    """
    if isinstance(source, dict):
        return _merge(source.get('preferences') if 'preferences' in source else source)
    p = _profile.profile_path()
    try:
        st = p.stat()
        sig = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return _merge(None)
    hit = _PREF_CACHE.get('sig')
    if hit == sig:
        return _merge(_PREF_CACHE['raw'])
    try:
        raw = _profile.load().get('preferences')
    except _profile.ProfileError:
        raw = None
    _PREF_CACHE['sig'], _PREF_CACHE['raw'] = sig, raw
    return _merge(raw)


def branch_rank(branch, prefs=None):
    ranks = preferences(prefs)['branch_ranks'] or DEFAULT_RANK
    v = ranks.get(branch)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else RANK_OTHER


def branch_weight(branch, prefs=None, default=1.0):
    """Weight for a branch, for rescoring. Unknown branches get `default`."""
    v = preferences(prefs)['branch_weights'].get(branch)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else default


# ---- seniority ----------------------------------------------------------

def floor_level(prefs=None):
    """Index into LEVELS for the seniority floor, or None when no floor is set."""
    s = text(preferences(prefs)['seniority_floor']).lower()
    if not s:
        return None
    for word in re.findall('[a-z-]+', s):
        word = _LEVEL_ALIASES.get(word, word)
        if word in LEVELS:
            return LEVELS.index(word)
    return None


def title_level(c):
    t = text(c.get('title'))
    if BELOW_TITLE_RX.search(t):
        return LEVELS.index('junior')
    for name, rx in (('executive', _EXEC_RX), ('director', _DIRECTOR_RX), ('manager', _MANAGER_RX),
                     ('staff', _STAFF_RX), ('lead', _LEAD_RX), ('senior', _SENIOR_RX)):
        if rx.search(t):
            return LEVELS.index(name)
    return LEVELS.index('mid')


def seniority_label(c):
    return LEVELS[title_level(c)]


def seniority_band(c, prefs=None):
    """0 at or above the seniority floor, BAND_HIDDEN below it. With no floor everything is band 0."""
    fl = floor_level(prefs)
    return 0 if fl is None or title_level(c) >= fl else BAND_HIDDEN


# ---- age ----------------------------------------------------------------

def posted_precision(c):
    p = c.get('posted_precision')
    if p in ('timestamp', 'date', 'unknown'):
        return p
    dt, d = _parse_posted(c)
    if dt is not None:
        return 'timestamp'
    return 'date' if d is not None else 'unknown'


def _parse_posted(c):
    s = text(c.get('date_posted'))
    if not s:
        return (None, None)
    dt = None
    if len(s) > 10:
        try:
            dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
            if dt.tzinfo:
                dt = dt.replace(tzinfo=None)
        except (ValueError, TypeError):
            dt = None
    try:
        d = date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        d = dt.date() if dt else None
    return (dt, d)


def posted_hours(c, now=None):
    dt, _ = _parse_posted(c)
    if dt is None or posted_precision(c) != 'timestamp':
        return None
    return max(0.0, ((now or datetime.now()) - dt).total_seconds() / 3600)


def posted_days(c, today=None):
    _, d = _parse_posted(c)
    if d is None:
        return None
    return max(0, ((today or date.today()) - d).days)


def first_seen_hours(c, now=None):
    s = text(c.get('first_seen'))
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo:
        dt = dt.replace(tzinfo=None)
    return max(0.0, ((now or datetime.now()) - dt).total_seconds() / 3600)


def is_fresh(c, now=None):
    now = now or datetime.now()
    prec = posted_precision(c)
    if prec == 'timestamp':
        h = posted_hours(c, now)
        return h is not None and h <= FRESH_HOURS
    if prec == 'date':
        d = posted_days(c, now.date())
        return d is not None and d <= FRESH_DAYS
    return bool(c.get('fresh'))


def age_sort_key(c, now=None):
    now = now or datetime.now()
    d = posted_days(c, now.date())
    h = posted_hours(c, now)
    if h is None:
        h = first_seen_hours(c, now)
    return (DAYS_UNKNOWN if d is None else d, AGE_UNKNOWN if h is None else h)


# ---- scoring ------------------------------------------------------------

def remote_signal(c, prefs=None):
    """Where-the-work-happens signal: the posting's own words, else a nudge for the home area."""
    from . import workmode
    w = workmode.classify(c, prefs)
    if w['source'] == 'posting' or w['mode'] == 'remote':
        return workmode.signal(w)
    return 0.5 if w['local'] else 0.0


def required_years(description, company=''):
    best = None
    for m in YEARS_RX.finditer(description):
        lo, hi = (int(m.group(1)), int(m.group(2) or m.group(1)))
        window = description[max(0, m.start() - 40):m.end() + 40]
        if re.match('\\s*(ago|old|of\\s+(history|growth))\\b|\\s*-old\\b', description[m.end():m.end() + 14], re.I) or re.search('(founded|since|over|for|history of)\\s*$', description[max(0, m.start() - 12):m.start()], re.I):
            continue
        if not REQUIREMENT_NEAR_RX.search(window):
            continue
        before, after = (description[max(0, m.start() - 70):m.start()], description[m.end():m.end() + 70])
        about_them = re.search("\\b(we|our|us|we've|the company)\\b|%s" % re.escape(text(company) or '\x00'), after, re.I)
        asks_you = re.search('\\byou\\b|must|require|qualif|minimum|candidate|ideal|looking for|bring', before, re.I)
        if about_them and (not asks_you):
            continue
        n = max(lo, hi)
        if 1 <= n <= 40:
            best = n if best is None else max(best, n)
    return best


def seniority_gap(c, prefs=None):
    """('below'|'above', reason) when the posting's level is far from the profile's floor, else None.

    Needs a seniority floor in the profile; with none there is nothing to compare against.
    """
    fl = floor_level(prefs)
    if fl is None:
        return None
    floor_word = LEVELS[fl]
    title, desc = (text(c.get('title')), text(c.get('description')))
    m = BELOW_TITLE_RX.search(title)
    if m and fl >= LEVELS.index('mid'):
        return ('below', f'title reads junior ({m.group(0)}): well below your seniority floor ({floor_word})')
    m = ABOVE_TITLE_RX.search(title)
    if m and fl <= LEVELS.index('director'):
        return ('above', f'title reads {m.group(0).upper()}: above your seniority floor ({floor_word})')
    yrs = required_years(desc, c.get('company'))
    level = title_level(c)
    if (yrs is not None and yrs <= 3 and level >= LEVELS.index('director') and 'manager' not in title.lower()
            and re.search('\\bdirector|\\bvp\\b|vice[\\s-]president|head of', title, re.I)):
        return ('below', f'asks for only {yrs} year(s) of experience under a leadership title')
    if yrs is not None and yrs >= 20 and fl <= LEVELS.index('director'):
        return ('above', f'asks for {yrs} years of experience, well above a {floor_word}-level record')
    return None


def _axis_weight(prefs, axis_id, default):
    for a in prefs['scoring_axes']:
        if isinstance(a, dict) and a.get('id') == axis_id and isinstance(a.get('weight'), (int, float)):
            return a['weight']
    return default


def score_breakdown(c, prefs=None):
    """Named terms that sum to the total. Built-in axes: 'ml-fit' and 'hands-on' (weights from the profile's
    scoring_axes when present), plus any other axis whose id appears in the candidate's `axis_scores`."""
    prefs = preferences(prefs)
    ml = (c.get('ml_fit_score') or 0) * _axis_weight(prefs, 'ml-fit', 1.0)
    ho = (c.get('hands_on_score') or 0) * _axis_weight(prefs, 'hands-on', 0.5)
    rem = remote_signal(c, prefs)
    terms = [('ML infra fit', ml), ('hands-on signal (half weight)', ho), ('where the work happens', rem)]
    given = c.get('axis_scores') if isinstance(c.get('axis_scores'), dict) else {}
    for a in prefs['scoring_axes']:
        if isinstance(a, dict) and a.get('id') in given and a.get('id') not in ('ml-fit', 'hands-on'):
            v, w = given[a['id']], a.get('weight')
            if isinstance(v, (int, float)) and isinstance(w, (int, float)):
                terms.append((text(a.get('label')) or a['id'], v * w))
    reasons, flags = ([], [])
    for label, pts in terms:
        if pts:
            reasons.append(f'{label} {pts:+g}')
    gap = seniority_gap(c, prefs)
    if gap:
        terms.append((f'seniority gap ({gap[0]})', -SENIORITY_GAP_PENALTY))
        flags.append(f'Seniority gap, {gap[0]}: {gap[1]}')
    return {'version': SCORE_VERSION, 'total': sum((p for _l, p in terms)), 'terms': terms, 'reasons': reasons, 'red_flags': flags}


def fit_score(c, prefs=None):
    return score_breakdown(c, prefs)['total']


def rank_key(c, prefs=None):
    return (seniority_band(c, prefs), -fit_score(c, prefs), age_sort_key(c), text(c.get('company')), text(c.get('title')))


def worth_attention(cands, n=5, fresh_only=False, include_skipped=False, prefs=None):
    from . import skips
    prefs = preferences(prefs)
    skipped = frozenset() if include_skipped else skips.keys()
    ok = [c for c in cands
          if not c.get('below_comp_floor')
          and skips.key_of(c) not in skipped
          and (include_skipped or not skips.profile_skipped(c, prefs))
          and ((posted_days(c) or 0) <= MAX_POSTED_DAYS)
          and (seniority_band(c, prefs) < BAND_HIDDEN)
          and (is_fresh(c) if fresh_only else True)]
    ok.sort(key=lambda c: rank_key(c, prefs))
    return ok if n is None else ok[:n]


# ---- labels -------------------------------------------------------------

def ago(hours):
    if hours is None:
        return ''
    if hours * 60 < 1:
        return 'just now'
    if hours < 1.5:
        return f'{max(hours, 0) * 60:.0f} min ago'
    if hours < 36:
        return f'{hours:.0f}h ago'
    return f'{hours / 24:.0f}d ago'


def posted_label(c, now=None):
    now = now or datetime.now()
    prec = posted_precision(c)
    if prec == 'timestamp':
        h = posted_hours(c, now)
        return f'posted {ago(h)}' if h is not None else ''
    if prec == 'date':
        d = posted_days(c, now.date())
        if d is None:
            return ''
        if d == 0:
            return 'posted today'
        if d == 1:
            return 'posted yesterday'
        _, when = _parse_posted(c)
        return f'posted {when:%b} {when.day}'
    return ''


def seen_label(c, now=None):
    h = first_seen_hours(c, now)
    return f'first seen {ago(h)}' if h is not None else ''
