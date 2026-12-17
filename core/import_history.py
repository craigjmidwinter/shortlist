"""Plan local uploads in memory, then replay a confirmed plan against the same stores."""
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
from collections import Counter
from datetime import date, datetime, timezone

from core import fact_guard, fitq, interviews, paths, postings, profile, track

PIPE, EVENTS, FIT, STANDING = 'pipeline.md', '_interviews.json', 'fit-answers.json', 'standing-answers.md'
STATUS = dict(applied='applied', screening='interviewing', interviewing='interviewing',
              rejected='rejected', withdrawn='withdrawn', tailored='picked', queued='picked',
              dismissed='dismissed', skipped='dismissed', archived='closed')
_SECRET = secrets.token_bytes(32)


def normal(s):
    return ' '.join(s.casefold().split())


def rows(text, report):
    lines = [(n, s.strip()) for n, s in enumerate(text.splitlines(), 1) if s.strip()]
    if (len(lines) < 4 or lines[0] != (1, '# Pipeline') or not lines[1][1].startswith('<!--')
            or lines[2][1] != '| Company | Role | Discovered | Status | Dir |'
            or lines[3][1] != '|---|---|---|---|---|'):
        raise ValueError('Expected the pipeline table.')
    for n, line in lines[4:]:
        cells = [s.strip() for s in line.removeprefix('|').removesuffix('|').split('|')]
        label = f'Line {n}'
        if len(cells) != 5:
            report('Applications', label, 'needs review', f'{len(cells)} cells, expected 5')
            continue
        company, title, day, status, directory = cells
        match = re.fullmatch(r'`jobs/([a-z0-9]+(?:-[a-z0-9]+)*)`', directory)
        if not match or not company or not title or not line.startswith('|') or not line.endswith('|'):
            report('Applications', label, 'needs review', 'Invalid Dir or missing company, role or table delimiter')
            continue
        if re.fullmatch(r'\d{4}-\d\d-\d\d', status) or day in STATUS:
            report('Applications', label, 'needs review', 'Shifted columns or date in Status')
            continue
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except ValueError:
            report('Applications', label, 'warning', f'Discovered left empty ({day})')
            day = ''
        yield n, company, title, day, status, match[1]


def applications(text, items, records, jobs, today, report):
    lookup = {}
    for p in items:
        # Older local postings only record when they entered the kit.
        discovered = p.discovered if p.import_key else p.discovered or p.added_at[:10]
        lookup[normal(p.company), normal(p.title), discovered] = p
    for n, company, title, day, source, slug in rows(text, report):
        key = normal(company), normal(title), day
        p = jobs.get(slug) or lookup.get(key)
        status = STATUS.get(source, 'other')
        if not p:
            digest = hashlib.sha256(('import/' + slug).encode()).hexdigest()
            p = postings.StoredPosting('import', digest[:16], company, title, '', origin='import',
                                       added_at=postings._now(), discovered=day, hash=digest)
            items.append(p)
            lookup[key] = p
        rec = records.get(p.id)
        action = 'new' if not rec else 'already present'
        if not rec or rec.get('imported_status') != source:
            if rec:
                action = 'updated'
            else:
                rec = records[p.id] = track._new(today)
            rec.update(status=status, imported_status=source, updated_on=today)
            rec['history'].append(dict(on=today, status=status, note='Imported status: ' + source))
        if p.import_key and p.import_key != slug:
            aliases = rec.setdefault('import_aliases', [])
            if slug not in aliases:
                aliases.append(slug)
                action = 'updated'
        else:
            p.import_key = slug
            if not p.discovered and day and action != 'already present':
                p.discovered = day
        jobs[slug] = p
        report('Applications', f'Line {n} · {company} — {title}', action,
               f'{source or "(blank)"} → {status}', status=status)


def events(data, jobs, stored, today, report):
    known = {r['id'] for group in stored.values() for r in group}
    for entry in data:
        key, slug = entry['id'], entry['job']
        if not isinstance(key, str) or not key or entry['status'] not in ('done', 'scheduled', 'unconfirmed'):
            report('Interviews', str(key), 'needs review', 'Invalid interview id or status')
            continue
        p = jobs.get(slug)
        if slug is None:
            matches = {j.id: j for j in jobs.values() if j.company.casefold() == entry['company'].casefold()
                       and j.title.casefold() == entry['role'].casefold()}
            p = next(iter(matches.values())) if len(matches) == 1 else None
        if not p:
            report('Interviews', key, 'not attached', 'no matching application')
            continue
        kind = entry['type']
        day, _, time = entry['when'].partition('T')
        notes = '\n'.join(filter(None, [entry['note'], kind, entry['tz'], entry['status']]))
        try:
            fields = interviews._fields({
                'kind': 'phone screen' if kind.casefold() in ('screen', 'recruiter screen', 'call') else 'other',
                'scheduled_on': day, 'scheduled_time': time, 'prep': notes, 'with': entry.get('who')
            }, partial=False)
        except interviews.InterviewError as exc:
            report('Interviews', key, 'needs review', str(exc))
            continue
        report('Interviews', key, 'already present' if key in known else 'new', 'attached to ' + p.company)
        if key not in known:
            stored.setdefault(p.id, []).append(dict(fields, id=key, created_on=entry['added'], updated_on=today))
            known.add(key)


def candidates(files, today, report):
    for a in records_from(files, FIT, 'answers'):
        if not a['job'] or not a['id'] or a['key'] != a['job'] + '::' + a['id']:
            report(FIT, a['key'], 'needs review', 'Invalid answer key')
            continue
        rounds = sorted(a['rounds'], key=lambda r: r['n'], reverse=True)
        chosen = next((r for r in rounds if r['answer'].strip() and not r['declined']), None)
        if not chosen:
            report(FIT, a['key'], 'skipped', 'empty or declined')
            continue
        yield (FIT, a['key'], rounds[0]['asked'].strip() or a['title'], chosen['answer'].strip(),
               a['title'], chosen['answeredAt'] or a['at'][:10], a['job'])
    if STANDING in files and not files[STANDING].startswith('# '):
        raise ValueError('Expected standing-answers.md to begin with a heading.')
    parts = re.split(r'^##[ \t]+([^\n]+)\n?', files.get(STANDING, '').replace('\r\n', '\n'), flags=re.M)
    for heading, body in zip(parts[1::2], parts[2::2]):
        heading = heading.replace('**', '').strip()
        if normal(heading).startswith('standing grant'):
            report(STANDING, heading, 'skipped', 'instruction, not an answer')
            continue
        text = re.sub(r'^[>-] ', '', body.replace('**', ''), flags=re.M).strip('\n')
        yield STANDING, STANDING + '::' + normal(heading), heading, text, '', today, ''


def answers(files, prof, jobs, today, report):
    bank = prof.setdefault('answers', [])
    known = {a.get('import_key'): a for a in bank}
    taken = set(profile.all_ids(prof))
    deny = fact_guard.deny_list(prof)
    for file, key, question, text, requirement, added, slug in candidates(files, today, report):
        if len(text) > fitq.MAX_TEXT:
            report(file, question, 'over cap', f'Maximum {fitq.MAX_TEXT} characters',
                   edit=dict(key=key, text=text))
            continue
        hit = fact_guard.deny_match(' '.join(text.split()), deny)
        if hit or not text.strip():
            report(file, question, 'rejected', 'Deny list: ' + hit if hit else 'Empty answer')
            continue
        p = jobs.get(slug)
        a = known.get(key)
        action = 'already present'
        if not a:
            action = 'new'
            a = dict(id=fitq._new_id(taken), import_key=key, question=question, text=text,
                     requirement=requirement, source='you', added=added, role='')
            bank.append(a)
            known[key] = a
            taken.add(a['id'])
        if p and not a.get('posting_id'):
            a.update(posting_id=p.id, posting_label=p.title + ' at ' + p.company)
            if action != 'new':
                action = 'updated'
        report(file, question, action, a.get('posting_label', 'not tied to one job'))


def records_from(files, name, field):
    if name not in files:
        return []
    obj = json.loads(files[name])
    if type(obj['schema']) is not int or not isinstance(obj[field], list):
        raise ValueError('Invalid ' + name)
    return obj[field]


def _backup(snapshot):
    root = paths.data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = tempfile.mkdtemp(prefix='before-import-' + stamp + '-', dir=root)
    for path, content in snapshot.items():
        if content is None:
            continue
        fd, tmp = tempfile.mkstemp(dir=folder)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(content)
            os.replace(tmp, os.path.join(folder, path.name))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return folder


def preview(files):
    return _run(files, None)


def apply(files, token):
    with profile.LOCK:   # it reads the profile, checks the snapshot and saves: one load-modify-save
        return _apply(files, token)


def _apply(files, token):
    if not isinstance(token, str) or not token.isascii() or not token:
        raise ValueError('Preview the files before importing.')
    return _run(files, token)


def _run(files, token):
    if (not isinstance(files, dict) or not files or files.keys() - {PIPE, EVENTS, FIT, STANDING}
            or not all(isinstance(v, str) for v in files.values()) or EVENTS in files and PIPE not in files):
        raise ValueError('Choose supported files. Interviews require pipeline.md.')
    with postings._lock, track._lock, interviews._lock:
        try:
            return _plan(files, token)
        except (KeyError, TypeError, AttributeError, IndexError, RecursionError, json.JSONDecodeError) as exc:
            raise ValueError('Invalid import or saved data format.') from exc


def _plan(files, token):
    today = date.today().isoformat()
    snapshot = {}
    digest = hmac.new(_SECRET, json.dumps([today, files], sort_keys=True).encode(), 'sha256')
    for path in (postings.store_path(), track.path(), interviews.path(), profile.profile_path(), paths.claims_path()):
        content = path.read_bytes() if path.exists() else None
        snapshot[path] = content
        digest.update(b'-' if content is None else hashlib.sha256(content).hexdigest().encode())
    signature = digest.hexdigest()
    if token and not hmac.compare_digest(token, signature):
        raise ValueError('Files or local data changed. Preview again.')

    details, statuses, groups = [], Counter(), {}
    totals = Counter(dict.fromkeys(('new', 'already present', 'updated', 'needs review', 'other'), 0))

    over_cap = []

    def report(group, label, action, reason, status=None, edit=None):
        if edit:
            over_cap.append(dict(edit, file=group, question=label, reason=action, detail=len(details)))
        details.append(f'{group} · {label} — {action}: {reason}')
        totals[action] += 1
        groups.setdefault(group, Counter())[action] += 1
        if status:
            statuses[reason] += 1
            if status == 'other':
                totals['other'] += 1
        if group == 'Interviews' and action in ('new', 'already present'):
            totals['attached'] += 1

    items = postings._stored()
    records = json.loads(snapshot[track.path()])['records'] if snapshot[track.path()] is not None else {}
    stored = json.loads(snapshot[interviews.path()])['postings'] if snapshot[interviews.path()] is not None else {}
    jobs = {p.import_key: p for p in items if p.import_key}
    for p in items:
        for alias in records.get(p.id, {}).get('import_aliases', []):
            jobs[alias] = p
    writes = []
    if PIPE in files:
        applications(files[PIPE], items, records, jobs, today, report)
        if totals['new'] or totals['updated']:
            writes.extend([(postings._save_all, items), (track._save, records)])
    events(records_from(files, EVENTS, 'interviews'), jobs, stored, today, report)
    if groups.get('Interviews', {}).get('new'):
        writes.append((interviews._save, stored))
    if FIT in files or STANDING in files:
        prof = profile.load() if profile.exists() else profile.empty_profile()
        answers(files, prof, jobs, today, report)
        if any(groups.get(name, {}).get(action) for name in (FIT, STANDING) for action in ('new', 'updated')):
            if profile.validate(prof):
                raise ValueError('Imported answers failed profile validation.')
            writes.append((profile.save, prof))
    result = dict(counts=dict(totals), groups=groups, statuses=dict(statuses), details=details,
                  over_cap=over_cap, token=signature)
    if token:
        if any((path.read_bytes() if path.exists() else None) != data for path, data in snapshot.items()):
            raise ValueError('Local data changed. Preview again.')
        if not writes:
            return dict(result, backup=None, note='Nothing to change. No backup created.')
        result['backup'] = _backup(snapshot)
        for save, data in writes:
            save(data)
    return result
