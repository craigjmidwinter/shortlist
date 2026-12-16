"""Stack fit: does a posting hard-require a language outside the user's own?

The user's languages come from the profile (preferences.languages). With none listed there is nothing to
compare against and primary_mismatch() returns None.
"""
import re

from . import ranking

T = ranking.text
# name -> pattern. A language the user lists counts as theirs; every other entry here counts as "outside".
LANGUAGES = {
    'python': '\\bpython\\b',
    'javascript': '\\b(javascript|node\\.?js)\\b',
    'typescript': '\\btypescript\\b',
    'go': '\\b(golang|go)\\b',
    'c#': '(?<!\\w)(c#|\\.net)\\b',
    'php': '\\bphp\\b',
    'java': '\\b(java(?!\\s*script)|jvm|spring boot|spring framework)\\b',
    'kotlin': '\\bkotlin\\b',
    'scala': '\\bscala\\b',
    'c++': '\\bc\\+\\+',
    'rust': '\\brust\\b',
    'ruby': '\\b(ruby|rails)\\b',
    'elixir': '\\b(elixir|erlang)\\b',
    'clojure': '\\bclojure\\b',
}
_SAME = {'node': 'javascript', 'nodejs': 'javascript', 'node.js': 'javascript', 'js': 'javascript', 'ts': 'typescript',
         'golang': 'go', 'csharp': 'c#', '.net': 'c#', 'cpp': 'c++'}
HARD = re.compile('(\\d+\\+?\\s*(?:\\+\\s*)?years?|proficien\\w+|expert\\w*|expertise|strong|deep|extensive|required|must have|must be|solid|advanced|mastery|fluency|fluent)', re.I)


def _sentences(text):
    return [s for s in re.split('(?<=[.!?])\\s+|\\n+', text) if s.strip()]


def _own(prefs):
    langs = ranking.preferences(prefs)['languages']
    out = set()
    for x in langs if isinstance(langs, list) else []:
        k = T(x).lower()
        out.add(_SAME.get(k, k))
    return out


def primary_mismatch(c, prefs=None):
    """The name of the outside language the posting leans on hardest, or None."""
    own = _own(prefs)
    if not own:
        return None
    desc = T(c.get('description')) or T(c.get('_jd'))
    title = T(c.get('title'))
    his = [re.compile(LANGUAGES[k], re.I) if k in LANGUAGES else re.compile(re.escape(k), re.I) for k in own]
    outside = {k: re.compile(v, re.I) for k, v in LANGUAGES.items() if k not in own}
    hard = [s for s in _sentences(desc) if HARD.search(s)]
    his_hard = sum((1 for s in hard if any(rx.search(s) for rx in his)))
    best, best_n = (None, 0)
    for lang, rx in outside.items():
        n = sum((1 for s in hard if rx.search(s))) + (2 if rx.search(title) else 0)
        if n > best_n:
            best, best_n = (lang, n)
    if best and best_n >= 1 and (best_n > his_hard):
        return best
    return None
