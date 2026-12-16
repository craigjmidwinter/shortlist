"""Test isolation: no test ever reads or writes a real data folder, whichever settings the shell exported.

On import it removes every SHORTLIST_* and JOBKIT_* variable from os.environ (except the browser sandbox switch,
PASS_THROUGH) and points the data folder at a
temporary one, so module imports and class setup see no real settings. Then, for every test, it removes them again,
points the data folder at a fresh temporary folder (or at the module's own TEST_DATA_DIR, when the module sets one),
and gives the test a temporary HOME and XDG_DATA_HOME (and on Windows USERPROFILE, LOCALAPPDATA and APPDATA), so the
per-user default (~/.local/share, ~/Library/Application Support, %LOCALAPPDATA%) is temporary too. The checkout's
own data folder is hidden as well: core.paths.ROOT points at an empty temporary folder during the test. Everything
is put back afterwards.

Every test module imports it before anything else (tests/isolation_test.py checks that), so it is in place however
the tests are run: `npm test`, one module by name or pattern, or one file on its own. A test that sets
SHORTLIST_DATA or JOBKIT_DATA itself still gets what it sets.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PREFIXES = ('SHORTLIST_', 'JOBKIT_')
# The only SHORTLIST_* / JOBKIT_* names that pass through: a CI or container runner sets them because Chrome cannot
# use its sandbox there. They hold no data location. Every other name with either prefix is removed.
PASS_THROUGH = ('SHORTLIST_BROWSER_NO_SANDBOX', 'JOBKIT_BROWSER_NO_SANDBOX')
# The variable the fresh folder goes in: the fallback name, so a test that sets SHORTLIST_DATA (read first) or
# JOBKIT_DATA (replaces this) still decides for itself.
DATA_VAR = 'JOBKIT_DATA'
_MARK = '_shortlist_isolated'
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def scrub(environ=None):
    """Remove every SHORTLIST_* and JOBKIT_* variable except the PASS_THROUGH names."""
    environ = os.environ if environ is None else environ
    for key in [k for k in environ if k.upper().startswith(PREFIXES) and k.upper() not in PASS_THROUGH]:
        del environ[key]


def _restore(saved):
    """Put os.environ back to `saved`, changing only what differs (servers in other threads keep running)."""
    for key in [k for k in os.environ if k not in saved]:
        del os.environ[key]
    for key, value in saved.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


HOME_VARS = ('HOME', 'XDG_DATA_HOME') + (('USERPROFILE', 'LOCALAPPDATA', 'APPDATA') if os.name == 'nt' else ())


def _temp_home(root):
    """Point every per-user location at folders under `root`."""
    for name in HOME_VARS:
        folder = os.path.join(root, name.lower())
        os.makedirs(folder, exist_ok=True)
        os.environ[name] = folder


def install():
    """Idempotent: the package and the discovery module may both import this file."""
    if getattr(unittest.TestCase, _MARK, False):
        return
    scrub()
    session = tempfile.mkdtemp(prefix='shortlist-test-')
    atexit.register(shutil.rmtree, session, True)
    os.environ[DATA_VAR] = os.path.join(session, 'data')
    os.makedirs(os.environ[DATA_VAR])
    _temp_home(session)
    original = unittest.TestCase.run

    def run(self, result=None):
        saved = dict(os.environ)
        own = getattr(sys.modules.get(type(self).__module__), 'TEST_DATA_DIR', None)
        fresh = tempfile.mkdtemp(prefix='shortlist-test-')
        scrub()
        os.environ[DATA_VAR] = str(own) if own else os.path.join(fresh, 'data')
        os.makedirs(os.environ[DATA_VAR], exist_ok=True)
        _temp_home(fresh)
        from core import paths
        root = paths.ROOT
        paths.ROOT = Path(fresh) / 'checkout'
        try:
            return original(self, result)
        finally:
            paths.ROOT = root
            _restore(saved)
            shutil.rmtree(fresh, ignore_errors=True)

    unittest.TestCase.run = run
    setattr(unittest.TestCase, _MARK, True)


install()
