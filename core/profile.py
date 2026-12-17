"""Profile schema v1: one JSON file holding the user's facts, stories and preferences.

Standard library only. See docs/PROFILE-SCHEMA.md for the field list.
validate() never raises on bad input; it returns a list of plain-English errors.
"""
import hashlib
import json
import os
import re
import tempfile
import threading

from . import paths

SCHEMA_VERSION = 1
ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
# Optional top-level lists (schema v1, added later): a profile without them is valid and reads as empty lists.
OPTIONAL_LISTS = ('headlines', 'competencies', 'projects', 'deny')

# Words that mark a line as a job title. Shared by the resume reader and the renderer, so that an employer's
# name is never taken for a title, and never shown as the line under the person's name.
TITLE_RX = re.compile(
    r'\b(engineer|developer|analyst|manager|director|lead|leader|architect|consultant|designer|scientist|administrator|'
    r'specialist|coordinator|officer|intern|associate|technician|representative|assistant|head|founder|co-founder|cofounder|'
    r'owner|accountant|nurse|teacher|programmer|supervisor|executive|president|vp|cto|ceo|cfo|coo|cio|chief|researcher|'
    r'strategist|advisor|adviser|clerk|cashier|operator|writer|editor|producer|planner|buyer|recruiter|tester|sre|devops|'
    r'admin|principal|staff|senior|junior|sr|jr|mgr|apprentice|trainee|freelancer|contractor|partner|fellow|professor|'
    r'lecturer|instructor|tutor|attorney|counsel|paralegal|auditor|controller|treasurer|secretary|librarian|journalist|'
    r'reporter|marketer|generalist|volunteer|mechanic|driver|chef|agent|broker|therapist|pharmacist|physician|'
    r'electrician|carpenter|machinist|dispatcher|estimator|surveyor|inspector|curator|translator|interpreter)\b', re.I)
COMPANY_RX = re.compile(
    r'(\b(inc|llc|ltd|limited|corp|corporation|gmbh|plc|pty|s\.?a\.?|ag|bv|co|company|group|holdings|labs?|systems|'
    r'technologies|technology|solutions|software|studios?|partners|associates|industries|enterprises|ventures|bank|'
    r'university|college|institute|foundation|agency|hospital|clinic|council|ministry|department)\b\.?$)', re.I)


def looks_like_title(s):
    """True when the text reads as a job title: it has a title word and does not end like an organisation's name."""
    s = str(s or '').strip()
    return bool(s) and bool(TITLE_RX.search(s)) and not COMPANY_RX.search(s)


def title_bullet(role):
    """The text of a role's first bullet when the role has no title and that bullet is one: a short line with a title
    word, no full stop and no number (an older import stored a title as the first bullet). Else ''."""
    if not isinstance(role, dict) or str(role.get('title') or '').strip():
        return ''
    b = (role.get('bullets') or [None])[0]
    t = str(b.get('text') or '').strip() if isinstance(b, dict) else ''
    if t and len(t.split()) <= 8 and not re.search(r'[.!?;]$|\d', t) and looks_like_title(t):
        return t
    return ''


def restore_titles(data):
    """A copy of the profile in which every role that lost its title to its first bullet (title_bullet) has it back as
    its title, and that bullet is no longer a bullet. Other roles are unchanged; the input is not modified."""
    if not isinstance(data, dict) or not any(title_bullet(r) for r in data.get('roles') or []):
        return data
    out = dict(data)
    out['roles'] = [dict(r, title=title_bullet(r), bullets=list(r.get('bullets') or [])[1:]) if title_bullet(r) else r
                    for r in data.get('roles') or []]
    return out


def looks_like_company(s):
    return bool(COMPANY_RX.search(str(s or '').strip()))


def headline(profile):
    """The line under the name: (text, source id). The person's own first `headlines` entry; with none, the most
    recent role's title, but only when it reads as a job title and is not the company of any role. Otherwise
    ('', ''). Never a company name."""
    companies = {str(r.get('company') or '').strip().lower() for r in profile.get('roles') or [] if isinstance(r, dict)}
    companies.discard('')
    for h in profile.get('headlines') or []:
        t = str(h.get('text') or '').strip() if isinstance(h, dict) else ''
        if t and t.lower() not in companies:
            return t, str(h.get('id') or '')
    roles = [r for r in profile.get('roles') or [] if isinstance(r, dict)]
    if roles:
        t = str(roles[0].get('title') or '').strip()
        if t and t.lower() not in companies and looks_like_title(t):
            return t, str(roles[0].get('id') or '')
    return '', ''


class ProfileError(Exception):
    """Raised by load/import when the file is unreadable or invalid. .errors holds the list."""

    def __init__(self, errors):
        self.errors = errors
        super().__init__('; '.join('%s: %s' % (e['path'], e['message']) for e in errors))


def empty_profile():
    return {
        'schema_version': SCHEMA_VERSION,
        'contact': {'name': '', 'email': '', 'phone': '', 'location': '', 'links': []},
        'summary': '',
        'roles': [],
        'skills': [],
        'education': [],
        'stories': [],
        'answers': [],
        'preferences': {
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
        },
    }


# ---- validation helpers -------------------------------------------------

class _V:
    def __init__(self):
        self.errors = []
        self.ids = {}

    def err(self, path, msg):
        self.errors.append({'path': path, 'message': msg})

    def obj(self, v, path, required=(), optional=()):
        if not isinstance(v, dict):
            self.err(path, 'must be an object (a set of named fields), not %s.' % _kind(v))
            return False
        for k in required:
            if k not in v and k != 'id':  # ident() words the missing-id error
                self.err(path + '.' + k if path else k, 'is missing. Add it (it may be empty).')
        for k in v:
            if k not in required and k not in optional:
                self.err(path + '.' + k if path else k, 'is not a known field. Remove it or check the spelling.')
        return True

    def text(self, v, path, allow_empty=True):
        if not isinstance(v, str):
            self.err(path, 'must be text, not %s.' % _kind(v))
            return False
        if not allow_empty and not v.strip():
            self.err(path, 'must not be empty.')
            return False
        return True

    def texts(self, v, path):
        if not isinstance(v, list):
            self.err(path, 'must be a list, not %s.' % _kind(v))
            return
        for i, x in enumerate(v):
            self.text(x, '%s[%d]' % (path, i))

    def lst(self, v, path):
        if not isinstance(v, list):
            self.err(path, 'must be a list, not %s.' % _kind(v))
            return False
        return True

    def ident(self, v, path):
        if not isinstance(v, dict) or 'id' not in v:
            if isinstance(v, dict):
                self.err(path + '.id', 'is missing. Every item needs a short stable id such as "role-1".')
            return
        i = v['id']
        if not isinstance(i, str) or not ID_RE.match(i):
            self.err(path + '.id', 'must be 1 to 64 characters: lower-case letters, digits, "-" or "_", starting with a letter or digit.')
            return
        if i in self.ids:
            self.err(path + '.id', 'is "%s", which is already used at %s. Ids must be unique across the whole profile.' % (i, self.ids[i]))
        else:
            self.ids[i] = path


def _kind(v):
    if v is None:
        return 'empty (null)'
    if isinstance(v, bool):
        return 'true/false'
    if isinstance(v, (int, float)):
        return 'a number'
    if isinstance(v, str):
        return 'text'
    if isinstance(v, list):
        return 'a list'
    if isinstance(v, dict):
        return 'an object'
    return type(v).__name__


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _items(v, ve, path, fields, texts=(), lists=(), required_text=(), optional=()):
    """Validate a list of objects that each carry an id plus the named fields."""
    if not ve.lst(v, path):
        return
    for i, it in enumerate(v):
        p = '%s[%d]' % (path, i)
        if not ve.obj(it, p, required=('id',) + tuple(fields), optional=optional):
            continue
        ve.ident(it, p)
        for k in tuple(texts) + tuple(o for o in optional if o not in lists):
            if k in it:
                ve.text(it[k], p + '.' + k, allow_empty=k not in required_text)
        for k in lists:
            if k in it:
                ve.texts(it[k], p + '.' + k)


def _from_answer(bu, bp, ve):
    # a bullet the person confirmed from an answer (core/answer_bullets.py): the answer's id and the day
    for k in ('answer', 'added'):
        if k in bu:
            ve.text(bu[k], '%s.%s' % (bp, k), allow_empty=False)


def validate(data):
    """Return a list of {'path','message'} errors; an empty list means the profile is valid."""
    ve = _V()
    top = ('schema_version', 'contact', 'summary', 'roles', 'skills', 'education', 'stories', 'answers', 'preferences')
    if not ve.obj(data, '', required=top, optional=OPTIONAL_LISTS):
        return ve.errors
    if 'schema_version' in data:
        sv = data['schema_version']
        if isinstance(sv, bool) or not isinstance(sv, int):
            ve.err('schema_version', 'must be the whole number %d.' % SCHEMA_VERSION)
        elif sv != SCHEMA_VERSION:
            ve.err('schema_version', 'is %d but this version of the app reads version %d.' % (sv, SCHEMA_VERSION))
    if 'contact' in data:
        c = data['contact']
        if ve.obj(c, 'contact', required=('name', 'email', 'phone', 'location', 'links')):
            for k in ('name', 'email', 'phone', 'location'):
                if k in c:
                    ve.text(c[k], 'contact.' + k)
            if 'links' in c:
                ve.texts(c['links'], 'contact.links')
    if 'summary' in data:
        ve.text(data['summary'], 'summary')

    # roles with bullets
    if 'roles' in data:
        r = data['roles']
        if ve.lst(r, 'roles'):
            for i, it in enumerate(r):
                p = 'roles[%d]' % i
                if not ve.obj(it, p, required=('id', 'company', 'title', 'start', 'end', 'location', 'bullets'),
                              optional=('previous_titles', 'url')):
                    continue
                if 'previous_titles' in it:
                    ve.texts(it['previous_titles'], p + '.previous_titles')
                if 'url' in it:
                    ve.text(it['url'], p + '.url')
                ve.ident(it, p)
                for k in ('company', 'title', 'start', 'end', 'location'):
                    if k in it:
                        ve.text(it[k], '%s.%s' % (p, k))
                b = it.get('bullets', [])
                if 'bullets' in it and ve.lst(b, p + '.bullets'):
                    for j, bu in enumerate(b):
                        bp = '%s.bullets[%d]' % (p, j)
                        if ve.obj(bu, bp, required=('id', 'text', 'flagship'), optional=('answer', 'added')):
                            ve.ident(bu, bp)
                            _from_answer(bu, bp, ve)
                            if 'text' in bu:
                                ve.text(bu['text'], bp + '.text')
                            if 'flagship' in bu and not isinstance(bu['flagship'], bool):
                                ve.err(bp + '.flagship', 'must be true or false.')
    if 'skills' in data:
        _items(data['skills'], ve, 'skills', ('name', 'category'), texts=('name', 'category'), required_text=('name',))
    if 'education' in data:
        _items(data['education'], ve, 'education', ('school', 'degree', 'start', 'end'), texts=('school', 'degree', 'start', 'end'),
               optional=('location', 'status'))
    if 'stories' in data:
        _items(data['stories'], ve, 'stories', ('title', 'text', 'tags'), texts=('title', 'text'), lists=('tags',))
    if 'answers' in data:
        # optional: what a fit question on a pick adds (core/fitq.py): the job it belongs to ('' for none), the
        # posting requirement it answers, who wrote it ("you") and the day it was added
        _items(data['answers'], ve, 'answers', ('question', 'text'), texts=('question', 'text'),
               optional=('role', 'requirement', 'source', 'added', 'import_key', 'posting_id', 'posting_label', 'state',
                         'project', 'gap', 'links', 'coach_session', 'coach_question', 'coach_from'), lists=('links',))
        # coach_session, coach_question, coach_from: where an answer saved from interview practice came from (source
        # "coach", core/coach_kb.py): the session, its question and "practice" or "debrief"; never a posting
        # links: the other requirements the person said this answer covers ("Use that answer", core/fitq.py); the
        # matcher counts it as their evidence (core/match.linked_answers), one answer, never a copy
        # a `role` that is no longer in the profile (the job was deleted) is not an error: tailoring ignores it, so
        # the answer stays in the knowledge base and off the resume until it is tied to a job again
    for k in ('headlines', 'competencies'):
        if k in data:
            _items(data[k], ve, k, ('text',), texts=('text',), required_text=('text',))
    if 'deny' in data:
        ve.texts(data['deny'], 'deny')
    if 'projects' in data and ve.lst(data['projects'], 'projects'):
        for i, it in enumerate(data['projects']):
            p = 'projects[%d]' % i
            if not ve.obj(it, p, required=('id', 'name', 'url', 'bullets'), optional=('start', 'end', 'answer')):
                continue
            for k in ('start', 'end', 'answer'):   # dates, and the answer a project was made from (core/answer_bullets.py)
                if k in it:
                    ve.text(it[k], '%s.%s' % (p, k))
            ve.ident(it, p)
            if 'name' in it:
                ve.text(it['name'], p + '.name', allow_empty=False)
            if 'url' in it:
                ve.text(it['url'], p + '.url')
            b = it.get('bullets', [])
            if 'bullets' in it and ve.lst(b, p + '.bullets'):
                for j, bu in enumerate(b):
                    bp = '%s.bullets[%d]' % (p, j)
                    if ve.obj(bu, bp, required=('id', 'text'), optional=('source', 'answer', 'added')):
                        _from_answer(bu, bp, ve)
                        if 'source' in bu and bu['source'] != 'you':
                            ve.err(bp + '.source', 'must be you.')
                        ve.ident(bu, bp)
                        if 'text' in bu:
                            ve.text(bu['text'], bp + '.text')
    if 'preferences' in data:
        _prefs(data['preferences'], ve)
    return ve.errors


def _prefs(p, ve):
    keys = ('home_location', 'locations', 'seniority_floor', 'comp_floor', 'comp_currency', 'role_family',
            'languages', 'branch_ranks', 'branch_weights', 'skip_lists', 'scoring_axes')
    if not ve.obj(p, 'preferences', required=keys):
        return
    h = p.get('home_location')
    if 'home_location' in p and ve.obj(h, 'preferences.home_location', required=('city', 'region', 'country', 'city_pattern')):
        for k in h:
            if k in ('city', 'region', 'country'):
                ve.text(h[k], 'preferences.home_location.' + k)
        if 'city_pattern' in h and ve.text(h['city_pattern'], 'preferences.home_location.city_pattern') and h['city_pattern']:
            try:
                re.compile(h['city_pattern'])
            except re.error:
                ve.err('preferences.home_location.city_pattern', 'is not a valid pattern. Use a plain city name, or a regular expression such as "springfield|spfld".')
    for k in ('locations', 'languages'):
        if k in p:
            ve.texts(p[k], 'preferences.' + k)
    for k in ('seniority_floor', 'comp_currency', 'role_family'):
        if k in p:
            ve.text(p[k], 'preferences.' + k)
    if 'comp_floor' in p:
        c = p['comp_floor']
        if c is not None and (not _is_num(c) or c < 0):
            ve.err('preferences.comp_floor', 'must be a number of zero or more, or empty (null) for no floor.')
    for k in ('branch_ranks', 'branch_weights'):
        if k in p:
            m = p[k]
            if not isinstance(m, dict):
                ve.err('preferences.' + k, 'must be an object mapping a name to a number, not %s.' % _kind(m))
            else:
                for name, val in m.items():
                    if not _is_num(val):
                        ve.err('preferences.%s.%s' % (k, name), 'must be a number, not %s.' % _kind(val))
    s = p.get('skip_lists')
    if 'skip_lists' in p and ve.obj(s, 'preferences.skip_lists', required=('companies', 'titles', 'keywords')):
        for k in s:
            if k in ('companies', 'titles', 'keywords'):
                ve.texts(s[k], 'preferences.skip_lists.' + k)
    if 'scoring_axes' in p:
        a = p['scoring_axes']
        if ve.lst(a, 'preferences.scoring_axes'):
            for i, ax in enumerate(a):
                ap = 'preferences.scoring_axes[%d]' % i
                if ve.obj(ax, ap, required=('id', 'label', 'weight')):
                    ve.ident(ax, ap)
                    if 'label' in ax:
                        ve.text(ax['label'], ap + '.label')
                    if 'weight' in ax and not _is_num(ax['weight']):
                        ve.err(ap + '.weight', 'must be a number, not %s.' % _kind(ax['weight']))


def all_ids(data):
    """Map every id in a profile to its path, so a draft's citation can be resolved."""
    found = {}

    def walk(v, path):
        if isinstance(v, dict):
            if isinstance(v.get('id'), str):
                found.setdefault(v['id'], path)
            for k, x in v.items():
                walk(x, path + '.' + k if path else k)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, '%s[%d]' % (path, i))
    walk(data, '')
    return found


# ---- file I/O -----------------------------------------------------------

def dumps(data):
    """The one canonical serialisation: 2-space indent, key order kept, UTF-8, trailing newline."""
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


def parse(text):
    """Parse JSON text and validate it. Returns (data, errors); data is None when the text is not JSON."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as e:
        return None, [{'path': '', 'message': 'This is not valid JSON (%s).' % e}]
    return data, validate(data)


def profile_path():
    return paths.profile_path()


def exists():
    return profile_path().is_file()


# Whose words an answer holds: "you" (typed in a question loop or in the editor) and "coach" (a practice answer or a
# debrief note the person saved from interview practice, core/coach_kb.py) are the person's own; they are evidence.
OWN_SOURCES = ('you', 'coach')


def own_answer(a):
    return isinstance(a, dict) and a.get('source') in OWN_SOURCES


# One lock for every write of the profile. The server is threaded: each load-modify-save (an answer, a bullet, a
# project, an undo, a Profile save and its revision check, an import) holds it from its load to its save, so no write
# lands between another's load and save and none is lost. Reentrant: save() takes it too, inside a held one.
LOCK = threading.RLock()


def revision():
    """The saved profile's revision: a hash of the file as stored ('' when there is none). The Profile screen sends
    back the revision it loaded, and a save from an older copy is refused (server/app.py, PUT /api/profile)."""
    try:
        return hashlib.sha256(profile_path().read_bytes()).hexdigest()[:16]
    except OSError:
        return ''


def load():
    """Read and validate the saved profile. Raises ProfileError if the file is bad."""
    try:
        text = profile_path().read_text('utf-8')
    except (OSError, UnicodeDecodeError) as e:
        raise ProfileError([{'path': '', 'message': 'Could not read the profile file (%s).' % e}])
    data, errors = parse(text)
    if errors:
        raise ProfileError(errors)
    return data


def save(data):
    """Validate, then write atomically. Raises ProfileError and writes nothing if invalid."""
    errors = validate(data)
    if errors:
        raise ProfileError(errors)
    path = profile_path()
    with LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.profile-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                f.write(dumps(data))
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return path


def export_text():
    """The profile file as text, exactly as saved (re-serialised canonically)."""
    return dumps(load())


def import_text(text):
    """Validate JSON text and save it as the profile. Raises ProfileError on any problem."""
    data, errors = parse(text)
    if errors:
        raise ProfileError(errors)
    return save(data)
