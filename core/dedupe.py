"""Dedupe: decide whether two postings are the same job (same posting id, or same company and title)."""
import re

from . import ranking

T = ranking.text
_SUFFIX = re.compile('\\b(inc|incorporated|ltd|limited|llc|llp|corp|corporation|co|company|group|plc|gmbh|ag|sa|technologies|technology|tech|labs?|systems|software|holdings|the|us|canada|global|international)\\b')
_LOC_TAIL = re.compile('\\s*(?:[-–—|,]\\s*(?:remote|hybrid|on-?site|[a-z .]+,\\s*[a-z]{2}|canada|usa|us|united states|emea|apac)\\s*)+$', re.I)
_PAREN_LOC = re.compile('\\((?:remote|hybrid|on-?site|canada|us|usa|[^)]*,\\s*[a-z]{2})\\)', re.I)
_IDS = [re.compile('(?:greenhouse\\.io/[^/]+/jobs/|gh_jid=)(\\d{5,})'), re.compile('lever\\.co/[^/]+/([0-9a-f-]{36})'), re.compile('ashbyhq\\.com/[^/]+/([0-9a-f-]{36})'), re.compile('smartrecruiters\\.com/[^/]+/(\\d{9,})')]

def norm_company(s):
    s = re.sub('[^a-z0-9]+', ' ', T(s).lower())
    return re.sub('\\s+', ' ', _SUFFIX.sub(' ', s)).strip()

def norm_title(s):
    s = _PAREN_LOC.sub(' ', T(s))
    s = _LOC_TAIL.sub('', s)
    return re.sub('\\s+', ' ', re.sub('[^a-z0-9]+', ' ', s.lower())).strip()

def posting_ids(*urls):
    out = set()
    for u in urls:
        for rx in _IDS:
            out.update((m.group(1).lower() for m in rx.finditer(T(u))))
    return out

def _shingles(text, k=5):
    w = re.findall('[a-z0-9]+', T(text).lower())
    return {' '.join(w[i:i + k]) for i in range(max(0, len(w) - k + 1))}

def _jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0

class Record:
    __slots__ = ('key', 'company', 'title', 'ids', 'words', 'sh', '_desc')

    def __init__(self, key, company, title, urls, desc):
        self.key = key
        self.company = norm_company(company)
        self.title = norm_title(title)
        self.ids = posting_ids(*urls)
        self.words = set(self.title.split())
        self.sh = None
        self._desc = desc

    def shingles(self):
        if self.sh is None:
            self.sh = _shingles(self._desc)
        return self.sh

def from_candidate(c, key=None):
    return Record(key, c.get('company'), c.get('title'), [c.get('url'), c.get('job_url_direct'), c.get('job_url')], c.get('description'))

def from_job(j):
    also = j.get('also_seen') or ''
    return Record(j.name, j.get('company'), j.get('role'), [j.get('url'), *also.split()], j.text.split('## Full posting', 1)[-1])

def _same_company(a, b):
    return bool(a.company and b.company) and (a.company == b.company or a.company.startswith(b.company + ' ') or b.company.startswith(a.company + ' '))

def match(a, b):
    if a.ids & b.ids:
        return 'same'
    if not _same_company(a, b):
        return None
    if a.title and a.title == b.title:
        return 'same'
    tw = len(a.words & b.words) / max(1, len(a.words | b.words))
    if tw >= 0.5 and _jac(a.shingles(), b.shingles()) >= 0.9:
        return 'possible'
    return None

def index_jobs(jobs):
    by_co, by_id = ({}, {})
    for j in jobs:
        r = from_job(j)
        by_co.setdefault(r.company, []).append(r)
        for i in r.ids:
            by_id[i] = r
    return (by_co, by_id)

def find(c_rec, by_co, by_id):
    for i in c_rec.ids:
        if i in by_id:
            return (by_id[i].key, 'same')
    best = (None, None)
    for co, recs in by_co.items():
        if not (co == c_rec.company or co.startswith(c_rec.company + ' ') or c_rec.company.startswith(co + ' ')):
            continue
        for r in recs:
            m = match(c_rec, r)
            if m == 'same':
                return (r.key, 'same')
            if m == 'possible':
                best = (r.key, 'possible')
    return best
