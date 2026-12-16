import urllib.parse
from sources.base import Source, SourceTerms, Posting, matches
from sources.greenhouse import to_text


def body_of(j):
    """The posting text. Ashby sends a plain-text body; if only the HTML one is there it is turned into text."""
    return to_text(j.get('descriptionPlain') or '') or to_text(j.get('descriptionHtml') or '')


class Ashby(Source):
    id = 'ashby'
    needs = ['boards']  # list of organisation board names
    HOSTS = ('jobs.ashbyhq.com',)

    def terms(self):
        return SourceTerms(url='https://developers.ashbyhq.com/docs/public-job-posting-api', date_checked='unverified',
                           attribution='none known; confirm on the terms page', rate_limit=1.0)

    @classmethod
    def parse_url(cls, url):
        """(organisation, posting id) from a public posting URL on an Ashby host, else None."""
        u = urllib.parse.urlsplit(url.strip())
        parts = [x for x in u.path.split('/') if x]
        if u.scheme == 'https' and (u.hostname or '').lower() in cls.HOSTS and len(parts) in (2, 3) \
                and (len(parts) == 2 or parts[2] == 'application'):
            if parts[0] in ('.', '..') or parts[1] in ('.', '..'):
                return None
            return parts[0], parts[1]
        return None

    def _board(self, org):
        data = self.fetch('https://api.ashbyhq.com/posting-api/job-board/%s?includeCompensation=false'
                          % urllib.parse.quote(org, safe=''))
        return data.get('jobs', []) if isinstance(data, dict) else []

    def _map(self, org, j):
        return Posting(source=self.id, id=str(j.get('id', '')), company=org, title=j.get('title', ''),
                       url=j.get('jobUrl', ''), location=j.get('location') or '',
                       description=body_of(j), posted_at=j.get('publishedAt') or '')

    def fetch_posting(self, board, job_id):
        """The public API lists a whole board; one GET, then pick the posting by id."""
        for j in self._board(board):
            if str(j.get('id', '')) == job_id and j.get('title'):
                return self._map(board, j)
        return None

    def list_postings(self, query=''):
        for org in self.config.get('boards', []):
            for j in self._board(org):
                if matches(query, j.get('title', ''), body_of(j), j.get('location') or ''):
                    yield self._map(org, j)
