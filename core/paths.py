"""The one place that resolves the user data folder (JOBKIT_DATA)."""
import hashlib
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = 'job-search-kit'


def user_data_dir():
    """The per-user default, outside the checkout: %LOCALAPPDATA%\\job-search-kit on Windows,
    ~/Library/Application Support/job-search-kit on macOS, else $XDG_DATA_HOME/job-search-kit
    (~/.local/share/job-search-kit)."""
    home = Path.home()
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
        return Path(base) / APP if base else home / 'AppData' / 'Local' / APP
    if sys.platform == 'darwin':
        return home / 'Library' / 'Application Support' / APP
    xdg = os.environ.get('XDG_DATA_HOME')
    return (Path(xdg) if xdg and os.path.isabs(xdg) else home / '.local' / 'share') / APP


def data_dir():
    """Return the data folder, read at call time: JOBKIT_DATA if set; else <repo>/data when that folder already
    exists (a setup from before the per-user default keeps working); else the per-user folder."""
    env = os.environ.get('JOBKIT_DATA')
    if env:
        return Path(env)
    old = ROOT / 'data'
    return old if old.is_dir() else user_data_dir()


def profile_path():
    return data_dir() / 'profile.json'


def jobs_dir():
    """One folder per tracked posting, under the data folder."""
    return data_dir() / 'jobs'


def out_dir():
    """Exported PDFs: one folder per posting (out_folder), so one posting's export never overwrites another's."""
    return data_dir() / 'out'


POSTING_FOLDER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
# The general (profile) export's folder. It starts with an underscore, which POSTING_FOLDER can never match and the
# hashed form ('p-' + hex) never makes, so a posting whose id is 'profile' gets its own folder, never this one.
GENERAL_OUT_FOLDER = '_profile'


def out_folder(posting_id):
    """The folder under out_dir() for one posting's exports: the posting id when it is a plain token, else a hash of it."""
    pid = str(posting_id or '').strip()
    if POSTING_FOLDER.fullmatch(pid):
        return pid
    return 'p-' + hashlib.sha256(pid.encode('utf-8')).hexdigest()[:16]


def pipeline_path():
    return data_dir() / 'pipeline.md'


def history_path():
    """CSV of past applications (company in the first column); optional."""
    return data_dir() / 'history' / 'applications.csv'


def candidates_dir():
    return jobs_dir() / '_candidates'


def skipped_path():
    return jobs_dir() / '_skipped.json'


def claims_path():
    """Optional ledger of denied phrases and verified claims, read by the fact guard."""
    return data_dir() / 'claims.json'


def bullet_bank_path():
    return data_dir() / 'bullet-bank.json'


def fit_answers_path():
    return data_dir() / 'fit-answers.json'


def drafts_dir():
    """One JSON file per tailored draft, named by posting id (core/tailor.py)."""
    return data_dir() / 'drafts'
