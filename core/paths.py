"""The one place that resolves the user data folder (SHORTLIST_DATA, or the older JOBKIT_DATA)."""
import hashlib
import os
import re
import sys
from pathlib import Path

from core import appinfo

ROOT = Path(__file__).resolve().parent.parent
APP = 'shortlist'
# The folder name before the app was called Shortlist. When it is the only one there, it is used as it is: it is
# never moved or renamed.
LEGACY_APP = 'job-search-kit'


def restrict(fd):
    """Make an open file readable and writable by its owner only (0600) where the platform can: os.fchmod exists on
    POSIX, and on Windows only from Python 3.13. Where it is missing it is skipped: Windows ignores POSIX mode bits
    anyway (os.chmod there only sets or clears read-only), so the user profile's access control is the boundary.
    The one place a saved file's mode is set by descriptor; nothing else calls os.fchmod."""
    fchmod = getattr(os, 'fchmod', None)
    if fchmod is not None:
        fchmod(fd, 0o600)


def _user_base():
    """The per-user parent folder: %LOCALAPPDATA% on Windows, ~/Library/Application Support on macOS, else
    $XDG_DATA_HOME (~/.local/share)."""
    home = Path.home()
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
        return Path(base) if base else home / 'AppData' / 'Local'
    if sys.platform == 'darwin':
        return home / 'Library' / 'Application Support'
    xdg = os.environ.get('XDG_DATA_HOME')
    return Path(xdg) if xdg and os.path.isabs(xdg) else home / '.local' / 'share'


def user_data_dir():
    """The per-user default, outside the checkout: <base>/shortlist. An install from before the rename has
    <base>/job-search-kit; when that folder exists and <base>/shortlist does not, the old folder is used."""
    base = _user_base()
    new, old = base / APP, base / LEGACY_APP
    if not new.exists() and old.is_dir():
        return old
    return new


def data_dir():
    """Return the data folder, read at call time: SHORTLIST_DATA (or JOBKIT_DATA) if set; else <repo>/data when that
    folder already exists (a setup from before the per-user default keeps working); else the per-user folder."""
    env = appinfo.env('DATA')
    if env:
        return Path(env)
    old = ROOT / 'data'
    return old if old.is_dir() else user_data_dir()


def data_dir_note():
    """One sentence when the data folder in use is the one from before the rename, else ''. Shown at start and on
    the "Is it working?" page. Nothing is moved."""
    if appinfo.env('DATA'):
        return ''
    used = data_dir()
    if used.name == LEGACY_APP and used.parent == _user_base():
        return ('Using the data folder from before the app was called Shortlist: %s. It keeps working as it is and '
                'is never moved. To use the new name, stop the app and rename the folder to %s yourself.'
                % (used, APP))
    return ''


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
