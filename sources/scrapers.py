"""Optional public search pages. Only canonical posting links leave the result parser."""
import json
import os
import random
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.parse import parse_qs, urlencode, urlsplit

from core import modules, paths, robots
from sources import base

SITES = {'indeed': 'https://www.indeed.com'}
RUN_LIMIT, DAY_LIMIT = 10, 30
_lock = threading.Lock()


def _searches(site, search):
    words = search.get('keywords')
    location = search.get('location', '')
    if not isinstance(words, list) or not isinstance(location, str):
        return
    for word in words[:30]:
        if not isinstance(word, str) or not word.strip():
            continue
        for remote in ([False, True] if search.get('remote') is True else [False]):
            if site == 'indeed':
                params = {'q': word[:200], 'l': location[:200]}
                if remote:
                    params['sc'] = '0kf:attr(DSQF7);'
                yield '/jobs?' + urlencode(params)


def _posting_link(site, href):
    if len(href) > 2048 or '\\' in href or href.startswith('//'):
        return
    try:
        u = urlsplit(href)
    except ValueError:
        return
    if (u.scheme or u.netloc) and (u.scheme + '://' + u.netloc != SITES[site]):
        return
    if site == 'indeed' and u.path in ('/viewjob', '/rc/clk'):
        key = parse_qs(u.query).get('jk', [''])[0]
        if re.fullmatch('[a-zA-Z0-9_-]{1,64}', key):
            return key, '/viewjob?jk=' + key


_FIELDS = {
    'jobsearch-JobInfoHeader-title': 'title',
    'inlineHeader-companyName': 'company',
    'job-location': 'location',
    'jobDescriptionText': 'description',
    'postedDate': 'posted_at',
}


class Page(HTMLParser):
    def __init__(self, site):
        super().__init__()
        self.site = site
        self.links = {}
        self.fields = {}
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag in 'area base br col embed hr img input link meta param source track wbr'.split():
            return
        a = dict((k, v or '') for k, v in attrs)
        field = self.stack[-1][1] if self.stack else ''
        if tag in ('script', 'style', 'template', 'noscript', 'aside', 'button') or 'hidden' in a:
            field = None
        if field is not None:
            if tag == 'a' and len(self.links) < RUN_LIMIT:
                link = _posting_link(self.site, a.get('href', ''))
                if link:
                    self.links.setdefault(*link)
            if any(word in a.get('class', '').lower() for word in ('recruiter', 'applicant', 'job-poster')):
                field = None
            if field == '':
                for token in [a.get('id'), a.get('data-testid'), *a.get('class', '').split()]:
                    if token in _FIELDS:
                        field = _FIELDS[token]
                        break
                if tag == 'time' and a.get('datetime'):
                    self.fields.setdefault('posted_at', a['datetime'][:40])
        self.stack.append((tag, field))

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_data(self, data):
        field = self.stack[-1][1] if self.stack else ''
        if field:
            limit = 20000 if field == 'description' else 250
            old = self.fields.get(field, '')
            if len(old) < limit:
                self.fields[field] = ' '.join((old + ' ' + data[:limit]).split())[:limit]


class Stop(Exception):
    pass


def _path(site):
    return paths.data_dir() / ('scraper-' + site + '.json')


def _read(site, now):
    day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    try:
        state = json.loads(_path(site).read_text('utf-8'))
    except FileNotFoundError:
        state = {}
    if state.get('day') != day:
        state.update(day=day, count=0, blocked=False, note='')
    return state


def status(site):
    try:
        return _read(site, time.time()).get('note', '')
    except (OSError, ValueError, AttributeError):
        return 'Could not read the daily limits.'


def _save(site, state):
    path = _path(site)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as f:
        json.dump(state, f)
    os.replace(f.name, path)


def _block_reason(code, text):
    if code in (403, 429, 999):
        return 'Blocked (HTTP %s).' % code
    if re.search(r'captcha|verify (?:that )?you are human|access denied|security check|just a moment|challenge-platform|<title>challenge', text, re.I):
        return 'Blocked by a challenge or CAPTCHA.'
    if re.search(r'/(?:login|authwall|checkpoint)(?:[/?#]|$)', text if code != 200 else '', re.I) or re.search(
            r'sign in to (?:view|continue)|log in to (?:view|continue)|<title[^>]*>\s*(?:login|log in|sign in)|type=["\x27]password', text, re.I):
        return 'A login is required.'


class Scraper:
    def __init__(self, site, opener=None, sleep=time.sleep, clock=time.time):
        self.site = site
        self.module = 'scraper-' + site
        self.opener, self.sleep, self.clock = opener, sleep, clock
        self.error = ''

    def _get(self, path):
        modules.require_enabled(self.module)
        s = self.state
        if s['blocked']:
            raise Stop(s['note'])
        if s['count'] >= DAY_LIMIT:
            raise Stop('Daily request limit reached.')
        if self.used >= RUN_LIMIT:
            raise Stop('Request limit reached for this run.')
        rules = path == '/robots.txt'
        if not rules:
            robots.require_allowed(self.site, self.rules, path)
        wait = s.get('next', 0) - self.clock()
        if wait > 300:
            raise Stop('Waiting for the site’s crawl delay. Try again later.')
        if wait > 0:
            self.sleep(wait)
        modules.require_enabled(self.module)
        if _read(self.site, self.clock())['day'] != s['day']:
            raise Stop('A new day started. Refresh again.')
        self.used += 1
        s['count'] += 1
        s['next'] = self.clock() + s.get('delay', 5) + random.uniform(.1, .5)
        _save(self.site, s)
        try:
            code, text = base._public_get(SITES[self.site] + path, self.opener)
        except (OSError, ValueError, HTTPException):
            code, text = 0, ''
        if rules and code == 200 and '<' not in text:
            try:
                parsed = robots.parse(text)
                if parsed.entries or parsed.default_entry:
                    delay = robots.delay(text)
                    s['delay'] = max(5, delay or 0)
                    s['next'] = self.clock() + s['delay'] + random.uniform(.1, .5)
                    _save(self.site, s)
                    return text
            except (ValueError, OverflowError):
                pass
        reason = _block_reason(code, text)
        if reason:
            s['blocked'] = True
            raise Stop(reason + ' Stopped for the rest of the day (UTC).')
        if rules:
            robots.require_allowed(self.site, None, '/')
        if code != 200:
            raise Stop('Could not read the public jobs page.')
        page = Page(self.site)
        page.feed(text)
        page.close()
        return page

    def list_postings(self, search):
        modules.require_enabled(self.module)
        with _lock:
            self.state = _read(self.site, self.clock())
            self.used = 0
            self.error = ''
            try:
                if self.state['blocked']:
                    raise Stop(self.state['note'])
                queries = list(_searches(self.site, search))
                if not queries:
                    raise Stop('Save keywords in Sources before fetching.')
                self.rules = self._get('/robots.txt')
                links = {}
                for path in queries:
                    links.update(self._get(path).links)
                    if links and self.used >= RUN_LIMIT - 1:
                        break
                for key, path in links.items():
                    fields = self._get(path).fields
                    if fields.get('title') and fields.get('company'):
                        yield base.Posting(self.site, key, url=SITES[self.site] + path, **fields)
                if self.used >= RUN_LIMIT:
                    raise Stop('Daily request limit reached.' if self.state['count'] >= DAY_LIMIT else 'Request limit reached for this run.')
            except (Stop, robots.RobotsRefused) as error:
                self.error = str(error)
            finally:
                self.state['note'] = self.error
                _save(self.site, self.state)
