import html, re, urllib.parse
from sources.base import Source, SourceTerms, Posting, matches

_DROP_RX = re.compile(r'<(script|style)\b.*?</\1\s*>', re.I | re.S)
_ITEM_RX = re.compile(r'<li\b[^>]*>', re.I)
_BREAK_RX = re.compile(r'<br\s*/?>|</(p|div|li|ul|ol|h[1-6]|tr|table|section|blockquote)\s*>|<(p|div|ul|ol|h[1-6]|tr|section)\b[^>]*>', re.I)
_TAG_RX = re.compile(r'</?[A-Za-z][^<>]*>')


def to_text(content):
    """A posting body as plain text. Greenhouse sends HTML with its markup escaped ('&lt;p&gt;', '&amp;nbsp;',
    '&quot;'): unescape it, turn paragraphs and list items into lines ('- ' before each item), drop every tag,
    and unescape what is left. Text that was already plain comes back unchanged."""
    s = html.unescape(content or '')
    if not _TAG_RX.search(s) and '&' not in s:
        return s.replace('\xa0', ' ').strip()
    s = _DROP_RX.sub(' ', s)
    s = _ITEM_RX.sub('\n- ', s)
    s = _BREAK_RX.sub('\n', s)
    s = html.unescape(_TAG_RX.sub('', s)).replace('\xa0', ' ').replace('\u200b', '')
    lines = [re.sub(r'[ \t\r\f\v]+', ' ', ln).strip() for ln in s.split('\n')]
    out = []
    for ln in lines:
        if ln == '-':
            continue
        if ln or (out and out[-1]):
            out.append(ln)
    tight = [ln for i, ln in enumerate(out)   # no empty line between two items of one list
             if ln or not (0 < i < len(out) - 1 and out[i - 1].startswith('- ') and out[i + 1].startswith('- '))]
    return '\n'.join(tight).strip()


def company_of(j, token):
    """The company's own name when the reply carries one; the board token only when it does not."""
    name = j.get('company_name') if isinstance(j, dict) else None
    return name.strip() if isinstance(name, str) and name.strip() else token


class Greenhouse(Source):
    id = 'greenhouse'
    needs = ['boards']  # list of company board tokens

    def terms(self):
        return SourceTerms(url='https://developers.greenhouse.io/job-board.html', date_checked='unverified',
                           attribution='none known; confirm on the terms page', rate_limit=1.0)

    HOSTS = ('boards.greenhouse.io', 'job-boards.greenhouse.io')

    @classmethod
    def parse_url(cls, url):
        """(board token, job id) from a public posting URL on a Greenhouse host, else None."""
        u = urllib.parse.urlsplit(url.strip())
        parts = [x for x in u.path.split('/') if x]
        if u.scheme == 'https' and (u.hostname or '').lower() in cls.HOSTS and len(parts) == 3 \
                and parts[1] == 'jobs' and parts[2].isdigit():
            if parts[0] in ('.', '..') or parts[2] in ('.', '..'):
                return None
            return parts[0], parts[2]
        return None

    def fetch_posting(self, board, job_id):
        j = self.fetch('https://boards-api.greenhouse.io/v1/boards/%s/jobs/%s'
                       % (urllib.parse.quote(board, safe=''), urllib.parse.quote(job_id, safe='')))
        if not isinstance(j, dict) or not j.get('title'):
            return None
        return Posting(source=self.id, id=str(j.get('id', job_id)), company=company_of(j, board), title=j.get('title', ''),
                       url=j.get('absolute_url', ''), location=(j.get('location') or {}).get('name', ''),
                       description=to_text(j.get('content')), posted_at=j.get('updated_at', ''))

    def list_postings(self, query=''):
        for token in self.config.get('boards', []):
            data = self.fetch('https://boards-api.greenhouse.io/v1/boards/%s/jobs?content=true'
                              % urllib.parse.quote(token, safe=''))
            for j in data.get('jobs', []):
                loc = (j.get('location') or {}).get('name', '')
                text = to_text(j.get('content'))
                if matches(query, j.get('title', ''), text, loc):
                    yield Posting(source=self.id, id=str(j.get('id', '')), company=company_of(j, token),
                                  title=j.get('title', ''), url=j.get('absolute_url', ''), location=loc,
                                  description=text, posted_at=j.get('updated_at', ''))
