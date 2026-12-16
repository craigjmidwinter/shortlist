"""Deny patterns matched in linear time, never by backtracking.

A deny pattern from claims.json is the person's own data, but it is still run against every resume line, so a
pattern such as (a+)+$ must not be able to stall the app. This module parses the regular-expression syntax people
write in deny patterns (literals, escapes, classes, '.', '^', '$', \\b, groups with '|', '?', '*', '+' and bounded
{m,n} repeats), builds a Thompson NFA from it, and simulates that NFA as a DFA built lazily, one state per set of
NFA states. Each character of the text costs one table lookup once its state is cached, so a match is linear in the
text, whatever the pattern. Matching is case-insensitive (the deny list always was).

Bounds, each failing closed (the caller counts the line as denied):
- the text is at most MAX_TEXT characters; a longer one is not matched;
- a match runs for at most BUDGET seconds;
- a pattern whose NFA would be larger than MAX_STATES (for example a nest of large {m,n}) is refused.

Refused, with a reason, because a DFA cannot express them: back-references, look-arounds, atomic groups,
possessive repeats, conditionals and inline flags other than (?i). The caller keeps a refused pattern as literal
text and lists it on the review screen; it is never dropped silently.
"""
import re
import time

MAX_TEXT = 20000
MAX_STATES = 4000
MAX_DFA = 4000
BUDGET = 0.25

_CHAR, _SPLIT, _ASSERT, _MATCH = range(4)


class Refused(ValueError):
    """A pattern this engine will not run; str(e) is the plain-English reason."""


def _word(c):
    return c.isalnum() or c == '_'


def _space(c):
    return c.isspace()


def _digit(c):
    return c.isdecimal()


_CATS = {'d': (_digit, False), 'D': (_digit, True), 'w': (_word, False), 'W': (_word, True),
         's': (_space, False), 'S': (_space, True)}
_CTRL = {'n': '\n', 't': '\t', 'r': '\r', 'f': '\f', 'v': '\v', 'a': '\a'}


class _Parser:
    """Pattern text to a tree: ('lit', c), ('set', items, negate), ('any',), ('cat', [..]), ('alt', [..]),
    ('rep', node, lo, hi), ('assert', code), ('empty',)."""

    def __init__(self, src):
        self.s, self.i = src, 0

    def parse(self):
        node = self.alt()
        if self.i < len(self.s):
            raise Refused('it has an unmatched ")"')
        return node

    def peek(self, k=0):
        return self.s[self.i + k] if self.i + k < len(self.s) else ''

    def alt(self):
        opts = [self.cat()]
        while self.peek() == '|':
            self.i += 1
            opts.append(self.cat())
        return opts[0] if len(opts) == 1 else ('alt', opts)

    def cat(self):
        items = []
        while self.i < len(self.s) and self.peek() not in '|)':
            atom = self.atom()
            if atom is not None:
                items.append(self.repeat(atom))
        return ('empty',) if not items else items[0] if len(items) == 1 else ('cat', items)

    def repeat(self, atom):
        while True:
            c = self.peek()
            if c in ('*', '+', '?'):
                lo, hi = {'*': (0, None), '+': (1, None), '?': (0, 1)}[c]
                self.i += 1
            elif c == '{':
                m = re.match(r'\{(\d*)(,?)(\d*)\}', self.s[self.i:])
                if not m or (not m.group(1) and not m.group(3)) or (not m.group(2) and not m.group(1)):
                    return atom            # not a repeat: '{' stays a literal character, as in Python
                lo = int(m.group(1) or 0)
                hi = None if m.group(2) and not m.group(3) else int(m.group(3) or m.group(1))
                if hi is not None and hi < lo:
                    raise Refused('a {m,n} repeat has n smaller than m')
                self.i += len(m.group(0))
            else:
                return atom
            if self.peek() == '+':
                raise Refused('it uses a possessive repeat, which this checker cannot run')
            if self.peek() == '?':
                self.i += 1                # lazy or greedy match the same lines; only the span differs
            atom = ('rep', atom, lo, hi)

    def atom(self):
        c = self.peek()
        self.i += 1
        if c == '(':
            return self.group()
        if c == '[':
            return self.charset()
        if c == '.':
            return ('any',)
        if c == '^':
            return ('assert', 'bol')
        if c == '$':
            return ('assert', 'eol')
        if c == '\\':
            return self.escape(in_set=False)
        if c in '*+?':
            raise Refused('a repeat has nothing to repeat')
        return ('lit', c)

    def group(self):
        if self.peek() == '?':
            rest = self.s[self.i + 1:]
            if rest.startswith(':'):
                self.i += 2
            elif rest.startswith('P<'):
                end = self.s.find('>', self.i)
                if end < 0:
                    raise Refused('a named group is not closed')
                self.i = end + 1
            elif rest[:1] in ('=', '!') or rest.startswith('<=') or rest.startswith('<!'):
                raise Refused('it uses a look-ahead or look-behind, which this checker cannot run')
            elif rest.startswith('P='):
                raise Refused('it uses a back-reference, which this checker cannot run')
            elif rest.startswith('>'):
                raise Refused('it uses an atomic group, which this checker cannot run')
            elif rest.startswith('('):
                raise Refused('it uses a conditional group, which this checker cannot run')
            elif rest.startswith('#'):
                end = self.s.find(')', self.i)
                self.i = len(self.s) if end < 0 else end + 1
                return None
            else:
                m = re.match(r'([a-zA-Z-]*)([:)])', rest)
                if not m or set(m.group(1)) - {'i'}:
                    raise Refused('it uses an inline flag other than (?i), which this checker cannot run')
                self.i += 1 + len(m.group(0))
                if m.group(2) == ')':
                    return None            # (?i): matching is case-insensitive already
        node = self.alt()
        if self.peek() != ')':
            raise Refused('a group is not closed')
        self.i += 1
        return node

    def escape(self, in_set):
        e = self.peek()
        if not e:
            raise Refused('it ends with a backslash')
        self.i += 1
        if e in _CATS:
            return ('cat_', e)
        if e in _CTRL:
            return ('lit', _CTRL[e])
        if e in 'xuU':
            n = {'x': 2, 'u': 4, 'U': 8}[e]
            h = self.s[self.i:self.i + n]
            if len(h) != n or not re.fullmatch(r'[0-9a-fA-F]+', h):
                raise Refused('a \\%s escape is not complete' % e)
            self.i += n
            return ('lit', chr(int(h, 16)))
        if not in_set and e in 'bB':
            return ('assert', e)
        if not in_set and e in 'AZ':
            return ('assert', 'bol' if e == 'A' else 'eol')
        if e == 'b':
            return ('lit', '\b')
        if e.isdigit():
            raise Refused('it uses a back-reference or an octal escape, which this checker cannot run')
        if e.isalnum():
            raise Refused('it uses the escape \\%s, which this checker does not know' % e)
        return ('lit', e)

    def charset(self):
        negate = self.peek() == '^'
        self.i += negate
        items, first = [], True
        while True:
            c = self.peek()
            if not c:
                raise Refused('a character class is not closed')
            if c == ']' and not first:
                self.i += 1
                break
            first = False
            self.i += 1
            lo = self.escape(in_set=True) if c == '\\' else ('lit', c)
            if lo[0] == 'lit' and self.peek() == '-' and self.peek(1) not in (']', ''):
                self.i += 1
                c2 = self.peek()
                self.i += 1
                hi = self.escape(in_set=True) if c2 == '\\' else ('lit', c2)
                if hi[0] != 'lit' or hi[1] < lo[1]:
                    raise Refused('a character range in a class is not valid')
                items.append(('range', lo[1], hi[1]))
            else:
                items.append(lo)
        return ('set', tuple(items), negate)


def _size(node):
    """How many NFA states the tree needs (an upper bound), so a huge {m,n} nest is refused before it is built."""
    k = node[0]
    if k in ('lit', 'set', 'any', 'cat_', 'assert'):
        return 1
    if k == 'empty':
        return 0
    if k in ('cat', 'alt'):
        return sum(_size(x) for x in node[1]) + 1
    sub = _size(node[1]) + 1
    lo, hi = node[2], node[3]
    return sub * (max(lo, 1) + 1 if hi is None else max(hi, 1))


def _pred(node):
    """A test for one lower-cased character of the text, case ignored."""
    k = node[0]
    if k == 'lit':
        want = {node[1], node[1].lower(), node[1].upper()}
        return lambda c: c in want
    if k == 'any':
        return lambda c: c != '\n'
    if k == 'cat_':
        fn, neg = _CATS[node[1]]
        return (lambda c: not fn(c)) if neg else fn
    items, negate = node[1], node[2]
    tests = []
    for it in items:
        if it[0] == 'range':
            tests.append(lambda c, a=it[1], b=it[2]: a <= c <= b)
        elif it[0] == 'lit':
            tests.append(lambda c, x=it[1]: c == x)
        else:
            fn, neg = _CATS[it[1]]
            tests.append((lambda c, f=fn: not f(c)) if neg else fn)

    def member(c):
        for x in {c, c.lower(), c.upper()}:
            if len(x) == 1 and any(t(x) for t in tests):
                return True
        return False
    return (lambda c: not member(c)) if negate else member


class Pattern:
    """A compiled deny pattern. search(text) -> ('hit', end) | ('miss', -1) | ('long', -1) | ('budget', i)."""

    def __init__(self, src, max_states=MAX_STATES):
        if not isinstance(src, str):
            raise Refused('it is not text')
        tree = _Parser(src).parse()
        if _size(tree) > max_states:
            raise Refused('it would need more than %d states to check safely (a large {m,n} repeat)' % max_states)
        self.kind, self.arg, self.outs = [], [], []
        self.match = self._new(_MATCH, None, ())
        self.start = self._build(tree, self.match)
        self._cache = {}

    def _new(self, kind, arg, outs):
        self.kind.append(kind)
        self.arg.append(arg)
        self.outs.append(outs)
        return len(self.kind) - 1

    def _build(self, node, nxt):
        """The start state of `node`, whose way out leads to `nxt` (Thompson construction, built back to front)."""
        k = node[0]
        if k == 'empty':
            return nxt
        if k == 'assert':
            return self._new(_ASSERT, node[1], (nxt,))
        if k in ('lit', 'set', 'any', 'cat_'):
            return self._new(_CHAR, _pred(node), (nxt,))
        if k == 'cat':
            for x in reversed(node[1]):
                nxt = self._build(x, nxt)
            return nxt
        if k == 'alt':
            return self._new(_SPLIT, None, tuple(self._build(x, nxt) for x in node[1]))
        sub, lo, hi = node[1], node[2], node[3]
        if hi is None:
            loop = self._new(_SPLIT, None, ())
            self.outs[loop] = (self._build(sub, loop), nxt)
            tail = loop
        else:
            tail = nxt
            for _ in range(hi - lo):
                tail = self._new(_SPLIT, None, (self._build(sub, tail), nxt))
        for _ in range(lo):
            tail = self._build(sub, tail)
        return tail

    def _closure(self, kernel, prev, nxt_word, at_end):
        """Every NFA state reachable without reading a character, from the kernel and the start (an unanchored
        search starts a match at every position). prev: None at the start of the text, else whether the previous
        character is a word character."""
        kind, arg, outs = self.kind, self.arg, self.outs
        pw = bool(prev)
        seen, stack = set(), list(kernel)
        stack.append(self.start)
        while stack:
            s = stack.pop()
            if s in seen:
                continue
            seen.add(s)
            k = kind[s]
            if k == _SPLIT:
                stack.extend(outs[s])
            elif k == _ASSERT:
                a = arg[s]
                if ((a == 'bol' and prev is None) or (a == 'eol' and at_end) or (a == 'b' and pw != nxt_word)
                        or (a == 'B' and pw == nxt_word)):
                    stack.append(outs[s][0])
        return seen

    def _state(self, kernel, prev):
        key = (kernel, prev)
        st = self._cache.get(key)
        if st is None:
            if len(self._cache) >= MAX_DFA:
                self._cache.clear()        # memory stays bounded; each step stays bounded by the NFA's size
            st = self._cache[key] = [kernel, prev, {}, None]
        return st

    def _step(self, st, c):
        w = _word(c)
        clo = self._closure(st[0], st[1], w, False)
        hit = self.match in clo
        kind, arg, outs = self.kind, self.arg, self.outs
        nk = frozenset(outs[s][0] for s in clo if kind[s] == _CHAR and arg[s](c))
        t = st[2][c] = (hit, self._state(nk, w))
        return t

    def search(self, text):
        text = text or ''
        if len(text) > MAX_TEXT:
            return 'long', -1
        low = text.lower()
        if len(low) != len(text):
            low = ''.join(ch.lower() if len(ch.lower()) == 1 else ch for ch in text)
        t0 = time.perf_counter()
        st = self._state(frozenset(), None)
        for i, c in enumerate(low):
            t = st[2].get(c)
            if t is None:
                t = self._step(st, c)
            if t[0]:
                return 'hit', i
            st = t[1]
            if not i & 1023 and i and time.perf_counter() - t0 > BUDGET:
                return 'budget', i
        if st[3] is None:
            st[3] = self.match in self._closure(st[0], st[1], False, True)
        return ('hit', len(low)) if st[3] else ('miss', -1)


def problem(src):
    """'' when the engine runs the pattern, else the plain-English reason it is refused."""
    try:
        Pattern(src)
    except Refused as e:
        return str(e)
    except RecursionError:
        return 'it is nested too deeply to check safely'
    return ''
