"""Work-mode classifier: is a posting remote, hybrid or on-site, and is it near the user's home area.

The home area comes from the profile's preferences (home_location.city_pattern, else the city name).
`prefs` is optional everywhere: a preferences dict, a whole profile, or None to read the saved profile.
"""
import re

from . import ranking
_N = '(?:\\d|one|two|three|four|five)'
ONSITE = [re.compile('\\b(?:fully|100%|5 days|five days)[\\s-]+(?:on[\\s-]?site|in[\\s-](?:the[\\s-])?office)\\b', re.I), re.compile('\\b(?:this|the) (?:role|position|job) is (?:an? )?(?:based )?(?:on[\\s-]?site|in[\\s-]office|office[\\s-]based)\\b', re.I), re.compile('\\bon[\\s-]?site (?:role|position|environment)\\b', re.I), re.compile('\\b(?:this|the) (?:role|position) is not (?:a )?remote\\b', re.I), re.compile('\\bnot (?:a )?(?:fully )?remote (?:role|position|opportunity)\\b', re.I), re.compile('\\bno remote (?:work|option)', re.I), re.compile('\\bmust (?:be able to )?(?:work|report) (?:on[\\s-]?site|in[\\s-](?:the[\\s-])?office) (?:daily|every day|full[\\s-]time)\\b', re.I)]
HYBRID = [re.compile(f'\\b{_N}(?:\\s*(?:-|to)\\s*{_N})? days? (?:a|per|each|every) week (?:in|at|from) (?:the |our |a )?(?:office|hub|studio|site|campus)', re.I), re.compile(f'\\b{_N}(?:\\s*(?:-|to)\\s*{_N})? days? (?:per week |a week )?in[\\s-](?:the[\\s-])?office\\b', re.I), re.compile(f'\\b(?:in[\\s-]office|on[\\s-]?site) {_N}(?:\\s*(?:-|to)\\s*{_N})? days\\b', re.I), re.compile(f'\\b(?:office|on[\\s-]?site)(?: presence)? {_N}\\s*x\\s*(?:/|per|a)\\s*week\\b', re.I), re.compile(f'\\bin[\\s-](?:the[\\s-])?office (?:for )?(?:a minimum of |at least )?{_N} days\\b', re.I), re.compile('\\bin[\\s-]office\\b[^.]{0,40}\\b(?:monday|tuesday)\\s*(?:-|–|to|through)\\s*(?:wednesday|thursday|friday)\\b', re.I), re.compile('\\bhybrid (?:work(?:ing)? )?(?:model|arrangement|schedule|policy|environment|setting)\\b', re.I), re.compile('\\bhybrid (?:role|position)\\b[^.]{0,40}\\b(?:office|on[\\s-]?site|days|working|work from)', re.I), re.compile('\\b(?:this|the) (?:role|position) is hybrid\\b', re.I), re.compile('\\b(?:this|it) is (?:a )?(?:deliberately|intentionally|primarily) (?:a )?hybrid (?:role|position)\\b', re.I), re.compile(f'\\b(?:go|come|work|are) (?:into|in to|in|at) (?:the |our )?office {_N}(?:\\s*(?:-|to)\\s*{_N})? days\\b', re.I), re.compile('\\b(?:commutable|commuting|reasonable commuting) distance (?:from|of|to) (?:the |our |a )?(?:\\w+ ){0,3}(?:office|hub|campus|site)\\b', re.I), re.compile('\\bmust (?:live|reside|be (?:located|based)) within (?:a )?(?:commutable|commuting|reasonable)\\b', re.I), re.compile('\\b(?:at least |a minimum of )?(?:half|\\d{2}%)\\s*(?:\\(\\d{2}%\\)\\s*)?of (?:their |your |our )?time[^.]{0,50}\\bin (?:the |our )?office\\b', re.I), re.compile('\\bhybrid\\s*[-–(:]\\s*(?:\\w+[\\s,]*){0,3}(?:office|on[\\s-]?site)\\b', re.I)]
REMOTE = [re.compile('\\b(?:fully|100%|completely|entirely) remote\\b', re.I), re.compile('\\bremote[\\s-]first\\b', re.I), re.compile('\\bremote[\\s-]only\\b', re.I), re.compile('\\b(?:this|the) (?:role|position|job) (?:is|can be|will be) (?:fully )?remote\\b', re.I), re.compile('\\bremote (?:role|position|opportunity)\\b', re.I), re.compile('\\b(?:work|working) (?:remotely )?from anywhere\\b(?!\\s+(?:month|week|day|period))', re.I), re.compile('\\bremote (?:within|in|across|from anywhere in) (?:north america|the americas)\\b', re.I), re.compile('\\bremote\\s*[-–(,]\\s*(?:north america|noram)\\b', re.I), re.compile('\\b(?:a )?distributed (?:team|company) since\\b', re.I)]
US_ONLY = [re.compile('\\bmust (?:be )?(?:based|located|reside|live|residing)(?: \\w+){0,4} (?:in|within) the (?:united states|u\\.?s\\.?(?:a\\.?)?)\\b(?!\\s*or\\b)', re.I), re.compile('\\bremote\\s*[-–(,]\\s*(?:us|usa|u\\.s\\.|united states)(?: only)?\\b', re.I), re.compile('\\b(?:us|u\\.s\\.|united states)[\\s-]only\\b', re.I), re.compile('\\bopen (?:only )?to (?:candidates|applicants) (?:located|based|residing) in the (?:us|u\\.s\\.|united states)\\b', re.I), re.compile('\\bremote (?:within|in|across) the (?:us|u\\.s\\.|united states)\\b(?!\\s*(?:or|and) canada)', re.I)]
_MODE_WORD = '(remote|hybrid|on[\\s-]?site|in[\\s-]office)'
DECLARED = re.compile('(?:\\b(?:work(?:place)?[\\s-]*(?:model|type|arrangement|location|style|setting|environment)|location|job type|type de milieu de travail)\\W{0,6}' + _MODE_WORD + '\\b|#LI-' + _MODE_WORD + '\\b|\\(' + _MODE_WORD + '\\)|^\\W{0,4}' + _MODE_WORD + '\\W{0,4}$|categori[sz]ed as ' + _MODE_WORD + ')', re.I | re.M)
HYBRID_SOFT = [re.compile('\\bhybrid[\\s-](?:organi[sz]ation|team|company|workplace|working culture|work schedules?|flexible|first)\\b', re.I), re.compile('\\bhybrid work (?:from|at|in) (?:our|the)\\b', re.I), re.compile('\\b(?:require|expect)s? [^.]{0,30}\\bin[\\s-]office (?:days|attendance|collaboration)\\b', re.I), re.compile('\\bin[\\s-]office days\\b', re.I)]
TITLE_MODE = [('onsite', re.compile('\\b(?:on[\\s-]?site|in[\\s-]office)\\b', re.I)), ('hybrid', re.compile('\\bhybrid\\b', re.I)), ('remote', re.compile('\\bremote\\b', re.I))]
MODES = ('remote', 'hybrid', 'onsite', 'unknown')

def _text(v):
    return v if isinstance(v, str) else ''

def _sentence(text, m):
    a = max(text.rfind('.', 0, m.start()), text.rfind('\n', 0, m.start())) + 1
    b = min([i for i in (text.find('.', m.end()), text.find('\n', m.end())) if i >= 0] or [len(text)])
    return text[a:b]
_PERK = re.compile('\\b(?:up to )?(?:\\d+|one|two|three|four|five|six|eight|ten|twelve)\\s+weeks?\\s+(?:a|per|each)\\s+year\\b|\\b(?:\\d+|one|two|three|four|five|six|eight|ten|twelve)\\s+weeks?\\s+of\\s+(?:remote|work from anywhere)', re.I)

def _boilerplate(sentence):
    return bool(re.search('\\bwhether\\b', sentence, re.I) or _PERK.search(sentence))

def _first(patterns, text):
    best = None
    for rx in patterns:
        for m in rx.finditer(text):
            if _boilerplate(_sentence(text, m)):
                continue
            if best is None or m.start() < best.start():
                best = m
            break
    return _around(text, best) if best else None

def _around(text, best):
    a = max(0, best.start() - 60)
    b = min(len(text), best.end() + 60)
    snip = re.sub('\\s+', ' ', text[a:b]).strip()
    snip = re.sub('[*_`#]', '', snip)
    return ('…' if a else '') + snip + ('…' if b < len(text) else '')
_MEMO = {}
_US_NAMES = ('us', 'usa', 'u.s.', 'u.s.a.', 'united states', 'united states of america')


def _home(prefs):
    """(local regex or None, country-remote regex or None, user_is_in_us) from the profile preferences."""
    h = ranking.preferences(prefs)['home_location']
    pat = ranking.text(h.get('city_pattern'))
    city = ranking.text(h.get('city'))
    local = None
    try:
        if pat:
            local = re.compile(pat, re.I)
        elif city:
            local = re.compile('\\b' + re.escape(city) + '\\b', re.I)
    except re.error:
        local = re.compile('\\b' + re.escape(city) + '\\b', re.I) if city else None
    country = ranking.text(h.get('country')).lower()
    in_us = country in _US_NAMES
    remote_home = None
    if country and not in_us:
        c = re.escape(country)
        remote_home = re.compile('\\bremote\\b[^.\\n]{0,20}\\b' + c + '\\b|\\b' + c + '\\b[^.\\n]{0,10}\\bremote\\b|anywhere in ' + c, re.I)
    return local, remote_home, in_us


def classify(c, prefs=None):
    local_rx, remote_home, in_us = _home(prefs)
    key = (_text(c.get('description')) or _text(c.get('_jd')), _text(c.get('location')), _text(c.get('title')),
           c.get('is_remote') is True, local_rx.pattern if local_rx else '', remote_home.pattern if remote_home else '', in_us)
    hit = _MEMO.get(key)
    if hit is None:
        if len(_MEMO) > 4096:
            _MEMO.clear()
        hit = _MEMO[key] = _classify(c, local_rx, remote_home, in_us)
    return dict(hit)


def _classify(c, local_rx, remote_home, in_us):
    desc = _text(c.get('description')) or _text(c.get('_jd'))
    loc = _text(c.get('location'))
    local = bool(local_rx and local_rx.search(loc))
    # "US only" matters only to someone who lives outside the US and has said where they live.
    us = None
    if remote_home is not None:
        us = _first(US_ONLY, desc) or (_first(US_ONLY, loc) if loc else None)
        if us and (remote_home.search(desc) or remote_home.search(loc)):
            us = None
    title = _text(c.get('title'))
    for mode, rx in TITLE_MODE:
        if rx.search(title):
            return {'mode': mode, 'source': 'posting', 'evidence': f'title: {title}', 'us_only': bool(us) and mode == 'remote', 'us_evidence': us or '', 'local': local}
    m = next((m for m in DECLARED.finditer(desc) if not _boilerplate(_sentence(desc, m))), None)
    if m:
        word = next((g for g in m.groups() if g)).lower()
        mode = 'remote' if word == 'remote' else 'hybrid' if word == 'hybrid' else 'onsite'
        return {'mode': mode, 'source': 'posting', 'evidence': _around(desc, m), 'us_only': bool(us) and mode == 'remote', 'us_evidence': us or '', 'local': local}
    for mode, pats in (('onsite', ONSITE), ('hybrid', HYBRID), ('remote', REMOTE), ('listing', None), ('hybrid', HYBRID_SOFT)):
        if mode == 'listing':
            if 'remote' in loc.lower():
                return {'mode': 'remote', 'source': 'listing', 'evidence': f'location: {loc}', 'us_only': bool(us), 'us_evidence': us or '', 'local': local}
            continue
        ev = _first(pats, desc)
        if ev:
            return {'mode': mode, 'source': 'posting', 'evidence': ev, 'us_only': bool(us) and mode == 'remote', 'us_evidence': us or '', 'local': local}
    if c.get('is_remote') is True or 'remote' in loc.lower():
        return {'mode': 'remote', 'source': 'board', 'evidence': 'tagged remote by the board' if c.get('is_remote') is True else f'location: {loc}', 'us_only': bool(us), 'us_evidence': us or '', 'local': local}
    return {'mode': 'unknown', 'source': '', 'evidence': '', 'us_only': bool(us), 'us_evidence': us or '', 'local': local}

def label(w, location=''):
    where = re.split(',', location or '')[0].strip()
    if w['mode'] == 'remote':
        if w['us_only']:
            return 'remote · US only'
        if w['source'] in ('posting', 'listing'):
            return 'remote'
        return 'remote per board tag, location listed' if where and 'remote' not in where.lower() else 'remote (board tag)'
    if w['mode'] in ('hybrid', 'onsite'):
        return f'{w['mode']} · {where}' if where else w['mode']
    return 'local' if w['local'] else 'arrangement unstated'

def signal(w):
    if w['mode'] == 'remote':
        return -1.5 if w['us_only'] else 1.0
    if w['local']:
        return 0.5
    if w['mode'] in ('hybrid', 'onsite') and w['source'] == 'posting':
        return -1.0
    return 0.0
