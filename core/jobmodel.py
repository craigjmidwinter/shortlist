"""Job folders: one `job.md` per tracked posting (front matter, a History log, the posting text).

Folders live under the data folder (core/paths.py). pipeline.md is generated from them.
"""
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import paths

FRONT_MATTER = re.compile('---\\n(.*?)\\n---\\n', re.S)
HISTORY_BLOCK = re.compile('^## History\\n(.*?)(?=\\n## |\\Z)', re.S | re.M)
HISTORY_LINE = re.compile('- (\\d{4}-\\d{2}-\\d{2}) (\\w+)(?: — (.*))?$')
PIPELINE_HEADER = '# Pipeline\n\n<!-- generated from jobs/*/job.md by core/jobmodel.py — do not hand-edit -->\n\n| Company | Role | Discovered | Status | Dir |\n|---|---|---|---|---|\n'

@dataclass
class Job:
    path: Path
    name: str
    text: str
    meta: dict
    history: list
    body: str

    @property
    def dir(self):
        return self.path.parent

    @property
    def status(self):
        return self.meta.get('status', '')

    def get(self, key, default=''):
        return self.meta.get(key, default)

    def section(self, name):
        m = re.search(f'## {re.escape(name)}\\n(.*)', self.text, re.S)
        return m.group(1).strip() if m else ''

def parse(text):
    meta, body = ({}, text)
    fm = FRONT_MATTER.match(text)
    if fm:
        for line in fm.group(1).splitlines():
            if ':' in line:
                k, _, v = line.partition(':')
                meta[k.strip()] = v.strip()
        body = text[fm.end():]
    hist = []
    block = HISTORY_BLOCK.search(text)
    if block:
        for line in block.group(1).splitlines():
            hit = HISTORY_LINE.match(line.strip())
            if hit:
                hist.append((hit.group(1), hit.group(2), hit.group(3) or ''))
    return (meta, hist, body)

def load_job(path):
    path = Path(path)
    jm = path if path.name == 'job.md' else path / 'job.md'
    if not jm.exists():
        return None
    text = jm.read_text('utf-8')
    meta, hist, body = parse(text)
    return Job(path=jm, name=jm.parent.name, text=text, meta=meta, history=hist, body=body)

def all_jobs():
    jobs_dir = paths.jobs_dir()
    if not jobs_dir.exists():
        return []
    out = []
    for d in sorted(jobs_dir.iterdir()):
        if not d.is_dir():
            continue
        job = load_job(d)
        if job:
            out.append(job)
    return out

def _replace(text, key, value, add_missing=False):
    fm = FRONT_MATTER.match(text)
    if not fm:
        return text
    head, block, tail = (text[:fm.start(1)], text[fm.start(1):fm.end(1)], text[fm.end(1):])
    block, n = re.subn(f'^{re.escape(key)}:\\s*.*$', lambda _: f'{key}: {value}', block, count=1, flags=re.M)
    if not n and add_missing:
        block = block.rstrip() + f'\n{key}: {value}'
    return head + block + tail

def _save(job, text):
    job.path.write_text(text, encoding='utf-8', newline='\n')
    job.text = text
    job.meta, job.history, job.body = parse(text)

def set_meta(job, key, value, add_missing=False):
    old = job.get(key)
    _save(job, _replace(job.text, key, value, add_missing))
    return old

def set_status(job, status, note='', when=None):
    when = when or date.today().isoformat()
    old = job.status
    text = _replace(job.text, 'status', status)
    if status == 'applied':
        text = _replace(text, 'applied_date', when)
    if status in ('applied', 'skipped', 'dismissed', 'archived'):
        text = _replace(text, 'needs_you', '')
    entry = f'- {when} {status}' + (f' — {note}' if note else '')
    m = HISTORY_BLOCK.search(text)
    if m:
        block = m.group(1).rstrip('\n')
        text = text[:m.start(1)] + block + '\n' + entry + '\n' + text[m.end(1):]
    else:
        seed = [f'- {job.get('discovered') or when} discovered']
        if old and old != 'discovered' and (old != status):
            prior = job.get('applied_date') or when
            seed.append(f'- {(prior if old == 'applied' else when)} {old}')
        text = text.rstrip() + '\n\n## History\n' + '\n'.join(seed + [entry]) + '\n'
    _save(job, text)
    return old

def set_needs_you(job, action, when=None):
    when = when or date.today().isoformat()
    action = re.sub('\\s+', ' ', action or '').strip().replace(' #', ' no.')[:200]
    text = _replace(job.text, 'needs_you', action, add_missing=True)
    entry = f'- {when} needs_you — ' + (action or 'cleared')
    m = HISTORY_BLOCK.search(text)
    if m:
        text = text[:m.start(1)] + m.group(1).rstrip('\n') + '\n' + entry + '\n' + text[m.end(1):]
    else:
        text = text.rstrip() + '\n\n## History\n' + entry + '\n'
    _save(job, text)
    return action

def _cell(v):
    return (v or '').replace('|', '\\|')

def write_pipeline(jobs=None):
    jobs = all_jobs() if jobs is None else jobs
    rows = sorted(jobs, key=lambda j: (j.get('discovered'), j.name))
    lines = [f'| {_cell(j.get('company'))} | {_cell(j.get('role'))} | {j.get('discovered')} | {j.status} | `jobs/{j.name}` |' for j in rows]
    out = paths.pipeline_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(PIPELINE_HEADER + '\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    return len(rows)
