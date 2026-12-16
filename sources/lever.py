import urllib.parse
from datetime import datetime, timezone
from sources.base import Source, SourceTerms, Posting, matches
from sources.greenhouse import to_text


def body_of(j):
    """The posting text. Lever sends a plain-text body; if only the HTML one is there it is turned into text."""
    return to_text(j.get('descriptionPlain') or '') or to_text(j.get('description') or '')


def company_of(j, slug):
    """Lever's posting reply carries no company name of its own; when one is there it is used, else the slug."""
    name = j.get('company') if isinstance(j, dict) else None
    return name.strip() if isinstance(name, str) and name.strip() else slug


class Lever(Source):
    id = 'lever'
    needs = ['boards']  # list of company slugs

    def terms(self):
        return SourceTerms(url='https://github.com/lever/postings-api', date_checked='unverified',
                           attribution='none known; confirm on the terms page', rate_limit=1.0)

    HOSTS = ('jobs.lever.co',)

    @classmethod
    def parse_url(cls, url):
        """(company slug, posting id) from a public posting URL on a Lever host, else None."""
        u = urllib.parse.urlsplit(url.strip())
        parts = [x for x in u.path.split('/') if x]
        if u.scheme == 'https' and (u.hostname or '').lower() in cls.HOSTS and len(parts) in (2, 3) \
                and (len(parts) == 2 or parts[2] == 'apply'):
            if parts[0] in ('.', '..') or parts[1] in ('.', '..'):
                return None
            return parts[0], parts[1]
        return None

    def fetch_posting(self, board, job_id):
        j = self.fetch('https://api.lever.co/v0/postings/%s/%s'
                       % (urllib.parse.quote(board, safe=''), urllib.parse.quote(job_id, safe='')))
        if not isinstance(j, dict) or not j.get('text'):
            return None
        ms = j.get('createdAt')
        when = datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if isinstance(ms, (int, float)) else ''
        return Posting(source=self.id, id=str(j.get('id', job_id)), company=company_of(j, board), title=j.get('text', ''),
                       url=j.get('hostedUrl', ''), location=(j.get('categories') or {}).get('location', ''),
                       description=body_of(j), posted_at=when)

    def list_postings(self, query=''):
        for company in self.config.get('boards', []):
            data = self.fetch('https://api.lever.co/v0/postings/%s?mode=json' % urllib.parse.quote(company, safe=''))
            for j in data if isinstance(data, list) else []:
                loc = (j.get('categories') or {}).get('location', '')
                text = body_of(j)
                ms = j.get('createdAt')
                when = datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if isinstance(ms, (int, float)) else ''
                if matches(query, j.get('text', ''), text, loc):
                    yield Posting(source=self.id, id=str(j.get('id', '')), company=company_of(j, company), title=j.get('text', ''),
                                  url=j.get('hostedUrl', ''), location=loc, description=text, posted_at=when)
