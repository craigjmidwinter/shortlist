"""Scoring: signals read from a posting's title and text, and the first-pass drop rules.

Preferences (comp floor, home city, role family, branch ranks) come from the profile's `preferences` block
through ranking.preferences(). Data files live under the data folder (core/paths.py).
"""
import csv
import re
from datetime import date, datetime

from . import paths, ranking, rolefamily
from .ranking import age_sort_key, is_fresh, posted_days, posted_hours, posted_label, posted_precision, text

SOFTWARE_TITLE = re.compile('\\b(software|engineering|developer|devops|platform|backend|back-end|full[\\s-]?stack|infrastructure|cloud|data|machine learning|ml|ai|sre|reliability|technology|technical)\\b', re.I)
NOT_SOFTWARE = re.compile('\\b(civil|structural|mechanical|electrical|geotechnical|chemical|industrial|manufacturing|packaging|plating|fuels|mining|tailings|bridge|railway|marine|construction|hvac|plumbing|cad|drafter|draftsman|technologist|technician|cyclotron|biomedical|flight operations|quality assurance|materials|maintenance|facilities|environmental|petroleum|nurse|clinical|sales|recruiter|marketing|accounting|finance manager|professor|faculty|instructor|lecturer|systems engineering|systems integrator|product manager|program manager|project manager|business analyst|scrum master|transportation|transit|data scientist|research scientist|machine learning scientist|ai scientist|quantitative|actuar|statistician|tax|audit|auditor|payroll|treasury|controller|bookkeep|customer success|solutions consultant|sales engineer|account executive|communications|public relations|revenue enablement|revenue technology|sourcing|procurement|supply chain|facilities|workplace|legal counsel|paralegal|compliance officer|people operations|talent|human resources|data cent(er|re) (operations|technician|manager))\\b', re.I)
LEADER_TITLE = re.compile('\\b(director|head of|vp|vice president|chief|manager)\\b', re.I)
IC_TITLE = re.compile('\\b(staff|principal|architect|senior software|senior platform|senior ai|senior machine learning|lead engineer|developer|engineer)\\b', re.I)
HANDS_ON_SIGNALS = [(3, re.compile('player[\\s/-]?coach', re.I)), (3, re.compile('\\bhands[\\s-]on (leader|manager|engineering manager|director|role)', re.I)), (3, re.compile('(still|continue to|also) (be )?(writ|cod|commit|contribut)\\w*( to)?( the)? code', re.I)), (2, re.compile('\\b(split|mix|balance) (your |the )?time between (coding|hands|ic)', re.I)), (2, re.compile('\\b(50/50|60/40|70/30|80/20)\\b', re.I)), (2, re.compile('individual contributor (and|/|&) (manage|lead)', re.I)), (2, re.compile('\\broll up (your|their) sleeves', re.I)), (2, re.compile('write (production )?code (daily|regularly|every)', re.I)), (1, re.compile('\\bhands[\\s-]on\\b', re.I)), (1, re.compile('\\bfounding engineer\\b', re.I)), (1, re.compile('\\bplayer\\b.{0,12}\\bcoach\\b', re.I)), (1, re.compile('technically hands|deeply technical|stay technical', re.I)), (1, re.compile('small (but mighty )?team', re.I)), (1, re.compile('\\bwear (many|multiple) hats\\b', re.I))]
HANDS_OFF_SIGNALS = [(-4, re.compile('not a promoted individual contributor', re.I)), (-3, re.compile('(this is )?not a hands[\\s-]on role', re.I)), (-2, re.compile('manage(rs)? of managers|second[\\s-]line manager|managing managers', re.I)), (-1, re.compile('\\bpeople[\\s-]first\\b|purely (a )?(people|leadership)', re.I))]
TEAM_SIZE = re.compile('\\b(\\d{1,3})\\s*\\+?\\s*(?:engineers|developers|people|reports|direct reports|person team|-person team)', re.I)

def hands_on_score(title, description):
    text = f'{title or ''}\n{description or ''}'
    score, hits = (0, [])
    for weight, rx in HANDS_ON_SIGNALS + HANDS_OFF_SIGNALS:
        m = rx.search(text)
        if m:
            score += weight
            hits.append(f'{('+' if weight > 0 else '')}{weight} {m.group(0).strip()[:48]!r}')
    sizes = [int(n) for n in TEAM_SIZE.findall(text) if n.isdigit()]
    sizes = [n for n in sizes if 1 <= n <= 500]
    if sizes:
        n = min(sizes)
        if n <= 15:
            score += 2
            hits.append(f"+2 'team of {n}, small enough to stay in code'")
        elif n >= 30:
            score -= 2
            hits.append(f"-2 'team of {n}, likely hands-off'")
    return (score, hits)
ML_INFRA_SIGNALS = [(3, re.compile('model serving|inference (infrastructure|service|platform|server)|model registry|model deployment|serving layer', re.I)), (3, re.compile('\\b(ml|ai)[\\s-]?(ops|platform|infrastructure|infra)\\b', re.I)), (2, re.compile('kubeflow|mlflow|\\bray\\b|triton|vllm|seldon|bentoml|kserve|sagemaker', re.I)), (2, re.compile('(platform|infrastructure|tooling) (for|that enables|used by) (data scientists|ml engineers|researchers)', re.I)), (2, re.compile('gpu (cluster|orchestration|scheduling)|training infrastructure', re.I)), (2, re.compile('\\bmcp\\b|model context protocol|agent orchestration|multi[\\s-]agent', re.I)), (2, re.compile('llm api|llm (application|integration|tooling)', re.I)), (1, re.compile('\\brag\\b|retrieval augmented|langchain|langgraph|llamaindex', re.I)), (1, re.compile('kubernetes|terraform|docker|ci/cd', re.I)), (1, re.compile('developer experience|internal platform|golden path', re.I))]
ML_MODELLING_SIGNALS = [(-3, re.compile('\\bph\\.?d\\b|publish(ed|ing)? (papers|research)|research background', re.I)), (-3, re.compile('(train|design|build)(ing)? (novel |new )?(model architectures|neural)', re.I)), (-2, re.compile('feature engineering|hyperparameter tuning|model (accuracy|performance) (tuning|optimization)|loss function', re.I)), (-2, re.compile('fine[\\s-]tun(e|ing) (models|llms)|post[\\s-]training|rlhf|model evaluation', re.I)), (-2, re.compile('pytorch|tensorflow|scikit[\\s-]learn|xgboost|hugging ?face transformers', re.I)), (-2, re.compile('statistical (model|analysis|method)|experimental design|a/b test(ing)? (design|methodology)', re.I)), (-2, re.compile('\\b(etl|elt)\\b|\\bdbt\\b|apache spark|data warehouse|snowflake|dimensional model|data model(ling|ing)', re.I)), (-1, re.compile('data pipeline(s)?|airflow|ingestion pipeline', re.I))]

def ml_fit_score(title, description):
    text = f'{title or ''}\n{description or ''}'
    score, hits = (0, [])
    for weight, rx in ML_INFRA_SIGNALS + ML_MODELLING_SIGNALS:
        m = rx.search(text)
        if m:
            score += weight
            hits.append(f'{('+' if weight > 0 else '')}{weight} {m.group(0).strip()[:44]!r}')
    return (score, hits)

def is_ai_role(title, description):
    return bool(re.search('\\b(ml|ai|machine learning|llm|genai|generative ai|mlops)\\b', f'{title or ''}\n{(description or '')[:4000]}', re.I))

def infer_branch(title, description, fallback):
    title = title or ''
    is_leader = bool(LEADER_TITLE.search(title))
    score, _ = hands_on_score(title, description)
    if is_leader:
        return 'hands-on' if score >= 2 else 'leader'
    if IC_TITLE.search(title):
        return 'hands-on' if score >= 4 and re.search('\\blead\\b|mentor|team', title, re.I) else 'ic'
    return fallback
TOO_JUNIOR = re.compile('\\b(junior|jr\\.?|intern|internship|co-?op|entry[\\s-]?level|graduate|new grad|apprentice|associate|intermediate|student)\\b', re.I)

def norm(s):
    return re.sub('[^a-z0-9]+', ' ', text(s).lower()).strip()

def amount(v):
    s = text(v)
    try:
        return float(s)
    except ValueError:
        return None
_AMT = '(\\d{2,3}(?:,\\d{3})+)(?:\\.\\d{2})?'
_SEP = '\\s*(?:-|–|—|to|and)\\s*'
COMP_RANGE = re.compile('(?:(?:C|US)?\\$\\s?' + _AMT + '\\s*(?:CAD|USD)?' + _SEP + '(?:C|US)?\\$\\s?' + _AMT + '\\s*(?:CAD|USD)?)|(?:' + _AMT + '\\s*(?:CAD|USD)' + _SEP + _AMT + '\\s*(?:CAD|USD)?)', re.I)

def comp_from_text(description):
    if not isinstance(description, str):
        return None
    best = None
    for m in COMP_RANGE.finditer(description):
        nums = [g for g in m.groups() if g]
        if len(nums) != 2:
            continue
        lo, hi = (int(n.replace(',', '')) for n in nums)
        if not 40000 <= lo <= hi <= 1000000:
            continue
        if best is None or hi - lo > best[1] - best[0]:
            best = (lo, hi)
    return best

def load_seen():
    """Normalised company names already applied to or tracked: the history CSV plus pipeline.md."""
    seen = set()
    history, pipeline = paths.history_path(), paths.pipeline_path()
    if history.exists():
        with history.open(newline='', encoding='utf-8-sig') as f:
            for row in csv.reader(f):
                if row and row[0].strip():
                    seen.add(norm(row[0]))
    if pipeline.exists():
        for line in pipeline.read_text('utf-8').splitlines():
            if line.startswith('|') and '---' not in line:
                cells = [c.strip() for c in line.strip('|').split('|')]
                if cells and cells[0] and (cells[0].lower() != 'company'):
                    seen.add(norm(cells[0]))
    seen.discard('')
    return seen


def comp_floor(prefs=None):
    """The comp floor as a number, or None when the profile sets none."""
    v = ranking.preferences(prefs)['comp_floor']
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def below_comp_floor(rec, prefs=None):
    """True when the posting states a pay band whose top is under the profile's floor."""
    floor = comp_floor(prefs)
    if floor is None:
        return False
    top = amount(rec.get('max_amount'))
    if not top:
        band = comp_from_text(rec.get('description'))
        top = band[1] if band else None
    return bool(top) and top < floor


def reasons_to_drop(job, seen, max_age_days, ml_floor=-3, prefs=None):
    out = []
    title = text(job.get('title'))
    company = norm(job.get('company'))
    if not title or not company:
        return ['missing-title-or-company']
    if rolefamily.is_software(prefs):
        if NOT_SOFTWARE.search(title):
            out.append('not-software')
        elif not SOFTWARE_TITLE.search(title):
            out.append('no-software-signal')
    elif rolefamily.family(job, prefs)[0] != 'target':
        out.append('outside-role-family')
    if TOO_JUNIOR.search(title):
        out.append('too-junior')
    if ranking.preferences(prefs)['skip_lists']['companies'] and any(
            norm(x) == company for x in ranking.preferences(prefs)['skip_lists']['companies']):
        out.append('skip-list')
    if company in seen:
        out.append('already-applied')
    desc = text(job.get('description'))
    if is_ai_role(title, desc):
        fit, _ = ml_fit_score(title, desc)
        if fit <= ml_floor:
            out.append(f'ml-modelling-not-infra({fit:+d})')
    posted = job.get('date_posted')
    if posted is not None and text(posted):
        try:
            d = posted if isinstance(posted, date) else datetime.fromisoformat(text(posted)).date()
            if (date.today() - d).days > max_age_days:
                out.append(f'stale({(date.today() - d).days}d)')
        except (ValueError, TypeError):
            pass
    return out
BOILER = re.compile('equal opportunit|we are committed|regardless of race|accommodat|you are|you will|if you|this role|the role|we offer', re.I)
VERBS = '(?:is|are|was|builds?|makes?|provides?|powers?|helps?|offers?|creates?|delivers?)'

def company_tldr(description, company):
    description, company = (text(description), text(company))
    if not description or not company:
        return ''
    name = re.escape(company.split(',')[0].strip()[:40])
    pats = [f'\\b{name}\\b\\s+{VERBS}\\s+(?:a|an|the|one of)\\s+[^.]{{20,200}}\\.', f'\\bAt\\s+{name}\\b[,\\s]+we\\s+\\w+[^.]{{15,200}}\\.', '(?:About (?:us|the company)|Who we are)[:\\s]+([A-Z][^.]{25,200}\\.)']
    for pat in pats:
        for m in re.finditer(pat, description, re.I):
            s = re.sub('\\s+', ' ', m.group(1) if m.groups() else m.group(0)).strip()
            if 30 < len(s) < 240 and (not BOILER.search(s)):
                return s
    return ''

def _is_local(rec, prefs):
    from . import workmode
    return workmode.classify(rec, prefs)['local']


def fit_reasons(rec, prefs=None):
    out = []
    prefs = ranking.preferences(prefs)
    b = rec.get('branch')
    if b == 'hands-on':
        out.append('hands-on leadership')
    elif b == 'leader':
        out.append('leadership')
    elif b == 'ic':
        out.append('individual contributor')
    seen, phrases = (set(), [])
    for sig in rec.get('hands_on_signals') or []:
        m = re.search("'([^']+)'", str(sig))
        ph = (m.group(1) if m else str(sig)).strip().lower()
        if ph and ph not in seen:
            seen.add(ph)
            phrases.append(ph)
    if phrases:
        out.append('JD: ' + ', '.join((f'"{x}"' for x in phrases[:2])))
    ml = rec.get('ml_fit_score') or 0
    if rec.get('is_ai_role'):
        if ml >= 3:
            out.append('AI/ML platform work')
        elif ml > 0:
            out.append('AI role leaning infrastructure')
        else:
            out.append('AI role leaning modelling, read the posting')
    if rec.get('is_remote'):
        out.append('remote')
    elif _is_local(rec, prefs):
        out.append(f'{text(prefs['home_location']['city']) or 'home area'} local')
    floor = comp_floor(prefs)
    if rec.get('below_comp_floor') and floor:
        out.append(f'posted band under your {floor:,.0f} floor')
    else:
        top = amount(rec.get('max_amount'))
        if top:
            out.append(f'posted to {top:,.0f}')
    return out

def stamp_age(rec):
    prec = posted_precision(rec)
    h = posted_hours(rec)
    rec['posted_precision'] = prec
    rec['age_hours'] = round(h, 1) if h is not None else None
    rec['posted_days'] = posted_days(rec)
    rec['fresh'] = is_fresh(rec)
    return rec
