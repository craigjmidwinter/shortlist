"""One local resume design, with an immutable archive of legacy draft choices."""
from datetime import datetime, timezone
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from . import paths, render_cover, resume_style

_lock = threading.Lock()


def _write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.design-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _options(choice):
    if not isinstance(choice, dict):
        raise ValueError('Invalid saved resume design.')
    value = choice.get('style', choice.get('preset', choice.get('template')))
    if isinstance(value, str):
        presets = {k.lower(): v for k, v in resume_style.PRESETS.items()}
        value = presets.get(value.lower()) or resume_style.loads(value)
    style = resume_style.validate(value)
    rgb = choice.get('rgb', '')
    if rgb != '':
        resume_style.picture(rgb)
    cover = choice.get('cover_layout', 'classic')
    if cover not in render_cover.templates():
        raise ValueError('Choose a cover layout.')
    out = dict(style=style, rgb=rgb, cover_layout=cover)
    exact = choice.get('exact_size', False)
    if not isinstance(exact, bool):
        raise ValueError('Exact size is on or off.')
    if exact:
        out['exact_size'] = True   # page fit keeps the body size as designed (spacing still moves); kept only when on
    return out


_FIELDS = {'style', 'template', 'preset', 'rgb', 'cover_layout', 'cover_template'}


def _timestamp(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, OverflowError):
            return 0


def _migrate(root, path, current):
    archive = root / 'resume-choices.backup.json'
    if archive.exists() and '_global' not in json.loads(archive.read_text('utf-8')):
        # Preserve the original partial archive from earlier versions.
        archive = root / 'resume-choices-v2.backup.json'
    drafts = {}
    choices = {}
    usage = root / 'design-usage.json'
    times = json.loads(usage.read_text('utf-8')) if usage.exists() else {}
    for file in sorted(paths.drafts_dir().glob('*.json'), key=lambda p: (p.stat().st_mtime_ns, p.name)):
        try:
            draft = json.loads(file.read_text('utf-8'))
        except ValueError:
            continue
        if not isinstance(draft, dict) or not draft.keys() & _FIELDS:
            continue
        choice = {key: draft.pop(key) for key in _FIELDS if key in draft}
        choice['saved_at'] = _timestamp(draft.get('saved_at')) or file.stat().st_mtime
        choice['mtime_ns'] = file.stat().st_mtime_ns
        choice['last_used'] = max(_timestamp(times.get(file.name)), *(
            _timestamp(draft.get(key)) for key in ('last_used', 'tailored_at', 'exported_at',
                                                   'last_tailored_at', 'last_exported_at')))
        choices[file.name] = choice
        drafts[file] = draft
    if archive.exists():
        # Resume an interrupted collapse from the full snapshot.
        choices = json.loads(archive.read_text('utf-8'))
        current = choices.pop('_global')
    else:
        _write(archive, dict(choices, _global=current))
    try:
        seed = _options(current or {'preset': 'Classic'})
    except ValueError:
        seed = _options({'preset': 'Classic'})  # Preserve unknown options only in the backup.
    resume = cover = False
    for choice in sorted(choices.values(), key=lambda c: (c['last_used'], c['saved_at'], c.get('mtime_ns', 0)), reverse=True):
        layout = choice.get('cover_layout', choice.get('cover_template'))
        if not cover and layout in render_cover.templates():
            seed['cover_layout'] = layout
            cover = True
        if not resume:
            try:
                seed.update(_options(dict(choice, cover_layout=seed['cover_layout'])))
                resume = True
            except ValueError:
                continue
    if drafts and paths.drafts_dir().stat().st_mode & 0o077:
        paths.drafts_dir().chmod(0o700)
    for file, draft in drafts.items():
        _write(file, draft)
    _write(path, dict(seed, migrated=True))
    return seed


def design(save=None):
    with _lock:
        root = paths.data_dir()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.stat().st_mode & 0o077:
            root.chmod(0o700)
        path = root / 'resume-design.json'
        current = json.loads(path.read_text('utf-8')) if path.exists() else None
        if not isinstance(current, dict) or not current.get('migrated'):
            current = _migrate(root, path, current)
        if save is not None:
            current = _options({'cover_layout': current['cover_layout'], **save})
            _write(path, dict(current, migrated=True))
        return _options(current)


def record_use(pid):
    """Only successful tailoring and export count as use. Editing a draft does not."""
    from .tailor import draft_path
    with _lock:
        path = paths.data_dir() / 'design-usage.json'
        times = json.loads(path.read_text('utf-8')) if path.exists() else {}
        times[draft_path(pid).name] = time.time()
        _write(path, times)
