"""The app's public name, version and settings names, kept in one place.

Settings are read from SHORTLIST_<NAME>. The older JOBKIT_<NAME> is read when the new one is unset or empty, so an
existing install keeps its settings."""
import os

NAME = 'Shortlist'
VERSION = '0.1.0'
# The public repository address, added to the User-Agent when it is known. Empty means the agent is the bare
# product token.
REPO_URL = ''

PREFIX = 'SHORTLIST_'
LEGACY_PREFIX = 'JOBKIT_'
# The settings the app reads, without a prefix. Each is documented as SHORTLIST_<name>; JOBKIT_<name> still works.
SETTINGS = ('PORT', 'HOST', 'TOKEN', 'DATA', 'ALLOWED_HOSTS', 'PROVIDER_BASE_URL', 'PROVIDER_MODEL',
            'EXTRA_PROGRAMS', 'BROWSER_NO_SANDBOX', 'PUBLISH_PORT')


def env_name(name):
    """The documented variable name for a setting, e.g. env_name('DATA') == 'SHORTLIST_DATA'."""
    return PREFIX + name


def env(name, default=None, environ=None):
    """SHORTLIST_<name> if set and not empty, else JOBKIT_<name> if set and not empty, else default. Read at call
    time. An empty value counts as unset, so a blank line copied from .env.example never hides the older name."""
    environ = os.environ if environ is None else environ
    for key in (PREFIX + name, LEGACY_PREFIX + name):
        if environ.get(key):
            return environ[key]
    return default


def user_agent():
    """The User-Agent for every fetch: the product token Shortlist/<version>, plus the repository address when
    REPO_URL is set. core/robots.py matches the same product token."""
    token = '%s/%s' % (NAME, VERSION)
    return '%s (+%s)' % (token, REPO_URL) if REPO_URL else token
