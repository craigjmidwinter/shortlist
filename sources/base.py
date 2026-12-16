"""Source interface: every job source sits behind this and the shared fetch helper."""
import json, os, time, urllib.error, urllib.parse, urllib.request
from dataclasses import dataclass, field

from core import appinfo

USER_AGENT = appinfo.user_agent()
MAX_RESPONSE = 5 * 1024 * 1024
_last_call = {}


class SourceOff(Exception):
    pass


@dataclass
class Posting:
    source: str
    id: str
    company: str
    title: str
    url: str
    location: str = ''
    description: str = ''
    posted_at: str = ''


@dataclass
class SourceTerms:
    url: str
    date_checked: str  # 'unverified' until a human re-reads the terms page
    attribution: str
    rate_limit: float  # minimum seconds between requests


def config_path():
    return os.path.join(appinfo.env('DATA', '.'), 'sources.json')


def load_config(path=None):
    """Per-source config from <data>/sources.json. Absent file means everything off."""
    try:
        with open(path or config_path(), encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


class _SameHostHttps(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when it stays on the same host and is https."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if new.scheme != 'https' or (new.hostname or '').lower() != (old.hostname or '').lower():
            raise urllib.error.HTTPError(req.full_url, code, 'redirect to another host or to http refused', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_open(req, timeout=None):
    return urllib.request.build_opener(_SameHostHttps).open(req, timeout=timeout)


class Source:
    id = ''
    needs = []

    def __init__(self, config=None, opener=None, sleep=time.sleep, clock=time.monotonic):
        self.config = config if config is not None else load_config().get(self.id, {})
        self.opener = opener or _default_open
        self.sleep, self.clock = sleep, clock

    @property
    def enabled(self):
        return self.config.get('enabled') is True

    def list_postings(self, query=''):
        raise NotImplementedError

    def terms(self):
        raise NotImplementedError

    def fetch(self, url):
        return fetch_json(self, url)


def fetch_json(source, url):
    """GET only, own user agent, rate limited, and nothing happens unless the user enabled the source."""
    if not source.enabled:
        raise SourceOff('source is off: %s' % source.id)
    wait = source.terms().rate_limit
    last = _last_call.get(source.id)
    if last is not None:
        gap = source.clock() - last
        if gap < wait:
            source.sleep(wait - gap)
    _last_call[source.id] = source.clock()
    req = urllib.request.Request(url, method='GET', headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
    with source.opener(req, timeout=20) as r:
        raw = r.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError('response larger than %d bytes' % MAX_RESPONSE)
    return json.loads(raw.decode('utf-8'))


def matches(query, *texts):
    q = (query or '').lower().split()
    hay = ' '.join(texts).lower()
    return all(w in hay for w in q)


class _NoRedirect(_SameHostHttps):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Each path needs a separate robots decision and budget.


def _public_get(url, opener):
    """One bounded, unauthenticated GET. The module handles pacing and HTTP status."""
    if opener is None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open
    req = urllib.request.Request(url, method='GET', headers={'User-Agent': USER_AGENT})
    try:
        response = opener(req, timeout=20)
    except urllib.error.HTTPError as error:
        response = error
    with response as r:
        if r.status != 200:
            return r.status, r.headers.get('Location', '') if r.headers else ''
        raw = r.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError('Response too large')
    return 200, raw.decode('utf-8-sig')
