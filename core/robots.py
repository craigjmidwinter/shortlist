"""robots.txt decisions for optional modules that would visit a site. Pure: it parses text it is handed and never
fetches anything. A module must ask before every path it uses and must refuse, and say why, when the answer is no."""
from string import ascii_letters, digits, hexdigits

from core import appinfo

# The product token of appinfo.user_agent(). Matching is case-insensitive and ignores the /<version> part.
AGENT = appinfo.NAME


class RobotsRefused(Exception):
    """The site's robots.txt does not allow this path for our agent."""


def status_rule(status):
    """RFC fallback only. The optional module requires a readable 200 response."""
    if status is None or 500 <= status < 600:
        return 'disallow-all'
    if 400 <= status < 500:
        return 'allow-all'
    return None


def _normalize(value):
    result = []
    i = 0
    while i < len(value):
        char = value[i]
        if char == '%' and i + 2 < len(value) and value[i+1] in hexdigits and value[i+2] in hexdigits:
            pair = value[i+1:i+3]
            decoded = chr(int(pair, 16))
            result.append(decoded if decoded in ascii_letters + digits + '-._~' else '%' + pair.upper())
            i += 2
        elif char.isascii():
            result.append(char)
        else:
            result.extend('%%%02X' % byte for byte in char.encode('utf-8'))
        i += 1
    return ''.join(result)


def _matches(pattern, path):
    anchored = pattern.endswith('$')
    parts = (pattern[:-1] if anchored else pattern).split('*')
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    if anchored:
        if len(parts) == 1:
            return pos == len(path)
        # Reserve the suffix so an earlier occurrence cannot consume it.
        suffix = parts.pop()
        if not path.endswith(suffix, pos):
            return False
        path = path[:len(path) - len(suffix)]
    for part in parts[1:]:
        start = path.find(part, pos)
        if start < 0:
            return False
        pos = start + len(part)
    return True


class _Group:
    def __init__(self):
        self.rules = []
        self.delay = None
        self.has_directive = False


class _Policy:
    def __init__(self):
        self.entries = {}
        self.default_entry = None

    def _groups(self, agent):
        return self.entries.get(agent.lower(), self.default_entry or ())

    def can_fetch(self, agent, path):
        path = _normalize(path.partition('#')[0])
        if path.partition('?')[0] == '/robots.txt':
            return True
        # Normalized patterns are ASCII. Tuple order gives Allow the tie.
        matches = ((len(pattern), permit) for group in self._groups(agent)
                   for pattern, permit in group.rules if _matches(pattern, path))
        return max(matches, default=(0, True))[1]

    def crawl_delay(self, agent):
        return next((g.delay for g in self._groups(agent) if g.delay is not None), None)


def parse(text):
    """Index shared groups by product token, keeping wildcard groups as fallback."""
    policy = _Policy()
    group = None
    for line in (text or '').lstrip('\ufeff').splitlines():
        key, sep, value = line.partition('#')[0].partition(':')
        key, value = key.strip().lower(), value.strip()
        if not sep:
            continue
        if key == 'user-agent':
            if group is None or group.has_directive:
                group = _Group()
            # Even an empty product token establishes a group boundary.
            product = value.partition('/')[0].split(None, 1)
            if product:
                token = product[0].lower()
                groups = policy.entries.setdefault(token, [])
                if not groups or groups[-1] is not group:
                    groups.append(group)
                if token == '*':
                    policy.default_entry = groups
        elif group is not None and key in ('allow', 'disallow'):
            if not value or value.startswith('/'):
                group.has_directive = True
                if value:
                    group.rules.append((_normalize(value), key == 'allow'))
        elif group is not None and key == 'crawl-delay' and value.isascii() and value.isdigit():
            seconds = float(value)
            if seconds < float('inf'):
                group.delay = seconds
    return policy


def allowed(text, path, agent=AGENT):
    """True only when robots.txt text was supplied and permits the path. No text at all means unknown, so no."""
    if text is None or not str(text).strip():
        return False
    return parse(text).can_fetch(agent, path)


def delay(text, agent=AGENT):
    """The site's crawl delay in seconds for our agent, or None."""
    if text is None or not str(text).strip():
        return None
    d = parse(text).crawl_delay(agent)
    return float(d) if d is not None else None


def require_allowed(site, text, path, agent=AGENT):
    """Raise RobotsRefused with a plain sentence unless robots.txt allows the path. Never reported as a bug."""
    if text is None or not str(text).strip():
        raise RobotsRefused('%s: no robots.txt was read, so nothing is visited.' % site)
    if not parse(text).can_fetch(agent, path):
        raise RobotsRefused('%s: its robots.txt does not allow %s for this tool, so it is not visited.' % (site, path))
