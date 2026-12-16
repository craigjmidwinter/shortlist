#!/usr/bin/env python3
"""Regenerate every screenshot in docs/img/ux from demo data. Standard library only; POSIX only.

    CHROME_BIN=/path/to/chrome python3 tools/screenshots.py [--check] [--out DIR]

What it does, all on this computer:
  - makes a temporary folder, with a temporary data folder seeded with Robin Example (fixtures/robin-profile.json)
    and invented postings whose links are on example.com;
  - starts the app on 127.0.0.1 on a free port with that data folder, and with tests/fake_cli first on its PATH, so
    "Use Claude Code" and "Test connection" run the stand-in script and never a real CLI or a model;
  - drives a headless Chrome over a pipe (no debugging port is opened), with a fresh temporary browser data
    folder, and saves a PNG per screen;
  - stops both and deletes the temporary folder, browser data included.

--check also fails (exit 1) when any page script throws or logs an error, so it doubles as a smoke test.
It fetches nothing from the network: no source is turned on and no posting link is opened.
"""
import base64, datetime, fcntl, json, os, queue, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
FAKE_CLI = ROOT / 'tests' / 'fake_cli'
WIDTH, HEIGHT = 1280, 800


def days_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


def _req(*lines):
    return 'Requirements:\n' + '\n'.join('- ' + x for x in lines)


# (source, company, title, location, days since posted, added days ago, description). Every company is invented.
POSTINGS = [
    ('greenhouse', 'Example Corp', 'Senior Backend Engineer', 'Springfield', 2, 0,
     'Example Corp builds small web services for local businesses. You will own backend services and help a team of five stay in code.\n\n'
     + _req('5+ years of experience building backend software', 'Strong Python and SQL skills', 'Experience with automated testing and continuous delivery',
            'Led a team through a migration from a monolith to services', 'Wrote documentation such as an on-call guide')
     + '\n\nNice to have:\n- Kubernetes\n- Reduced support load with clear error messages\n\nHybrid in Springfield, three days a week in the office.\n'),
    ('lever', 'Sample Labs', 'Staff Platform Engineer', 'Remote', 1, 0,
     'Sample Labs runs laboratory scheduling for research groups. This role is fully remote.\n\n'
     + _req('Python services in production', 'Cut build or deploy times for a whole engineering group', 'SQL and reporting tools',
            'Automated testing', 'Kubernetes and Terraform') + '\n\nWe write things down and review them.\n'),
    ('ashby', 'Demo Systems', 'Engineering Manager, Internal Tools', 'Springfield', 3, 0,
     'Demo Systems makes tools for people who run warehouses. This role is on-site in Springfield, five days in office.\n\n'
     + _req('Led a team of four or more engineers', 'Built internal tools used by staff every week', 'Python', 'Budget ownership') + '\n'),
    ('greenhouse', 'Placeholder Inc', 'Senior Software Engineer, Reliability', 'Remote', 6, 5,
     'Placeholder Inc hosts booking pages for small clinics. This role is fully remote.\n\n'
     + _req('On-call experience and writing the guide for it', 'Python', 'SQL', 'Migrations with no downtime', 'Go') + '\n'),
    ('lever', 'Northwind Example', 'Backend Engineer', 'Shelbyville', 9, 5,
     'Northwind Example ships parcels for local shops. Hybrid work model, two days a week in the office in Shelbyville.\n\n'
     + _req('Python and SQL', 'Automated testing', 'Clear error messages for support staff', 'Java') + '\n'),
    ('ashby', 'Sample Labs', 'Software Engineer, Reporting', 'Springfield', 4, 5,
     'Sample Labs runs laboratory scheduling for research groups.\n\n'
     + _req('Built reporting tools used by staff', 'SQL', 'Python', 'Reduced support tickets') + '\n\nThis role is hybrid, two days a week in the office.\n'),
    ('greenhouse', 'Demo Systems', 'Principal Engineer', 'Remote', 12, 5,
     'Demo Systems makes tools for people who run warehouses. Remote role.\n\n'
     + _req('10+ years building distributed systems', 'Rust', 'Kubernetes', 'Python', 'Led a migration from a monolith') + '\n'),
    ('lever', 'Placeholder Inc', 'Data Analyst', 'Springfield', 5, 5,
     'Placeholder Inc hosts booking pages for small clinics.\n\n' + _req('SQL', 'Dashboards', 'Spreadsheets', 'Stakeholder reporting') + '\n'),
    ('paste', 'Example Corp', 'Developer Experience Engineer', '', 1, 0,
     'Developer Experience Engineer at Example Corp.\n\n'
     + _req('Cut build time with caching', 'Python', 'Automated testing', 'Wrote guides the whole engineering group uses', 'Continuous integration pipelines for several services') + '\n\nThe role is remote within the region.\n'),
    ('ashby', 'Northwind Example', 'Senior Engineer, Integrations', 'Remote', 20, 5,
     'Northwind Example ships parcels for local shops. Fully remote.\n\n' + _req('Python', 'SQL', 'REST integrations with partners', 'PHP') + '\n'),
]
UNPLACED = [{'section': 'Experience', 'text': 'Volunteer treasurer, Springfield Makers Club, 2019 to 2021'},
            {'section': 'Skills', 'text': 'Conference talk: testing without tears'},
            {'section': 'Resume', 'text': 'References available on request'}]
REREAD = """Robin Example
robin@example.com | +1 555 0100 | Springfield

EXPERIENCE
Senior Software Engineer, Example Corp
Mar 2021 - Present
- Cut nightly build time from 40 minutes to 12 by caching dependencies and splitting test suites.
- Started a weekly review of failed deploys that halved repeat incidents.

Platform Engineer, Demo Systems
Jan 2015 - May 2017
- Ran the build servers for three product teams.

SKILLS
Python, SQL, Docker, Terraform
"""


STAND_IN = 'Demo picture. %s came from the stand-in CLI in tests/fake_cli, not from a model.'


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def seed(data):
    """Write Robin's profile and the demo postings into the data folder, using the app's own store code."""
    os.environ['SHORTLIST_DATA'] = str(data)
    from core import postings
    from sources.base import Posting
    shutil.copy(ROOT / 'fixtures' / 'robin-profile.json', data / 'profile.json')
    added = {}
    for i, (src, company, title, loc, posted, added_days, desc) in enumerate(POSTINGS):
        url = '' if src == 'paste' else 'https://jobs.example.com/%s/%d' % (company.lower().replace(' ', '-'), 1000 + i)
        sp, _new = postings.add(Posting(src, 'demo-%d' % i, company, title, url, loc, desc, days_ago(posted)), 'paste' if src == 'paste' else 'source:' + src)
        added[sp.id] = added_days
    store = postings.store_path()
    rows = json.loads(store.read_text('utf-8'))
    now = datetime.datetime.now(datetime.timezone.utc)
    for r in rows:
        r['added_at'] = (now - datetime.timedelta(days=added.get(r['id'], 0), minutes=5)).strftime('%Y-%m-%dT%H:%M:%SZ')
    store.write_text(json.dumps(rows, indent=1), 'utf-8')


class Browser:
    """A headless Chrome driven over --remote-debugging-pipe: messages are JSON, each ended by a zero byte."""

    def __init__(self, path, profile_dir, extra=()):
        to_r, to_w = os.pipe()
        from_r, from_w = os.pipe()
        # the browser reads commands on fd 3 and answers on fd 4; the child puts our pipe ends there before it starts
        child_r = fcntl.fcntl(to_r, fcntl.F_DUPFD, 20)
        child_w = fcntl.fcntl(from_w, fcntl.F_DUPFD, 20)

        def place():
            os.dup2(child_r, 3)
            os.dup2(child_w, 4)
        os.close(to_r)
        os.close(from_w)
        args = [path, '--headless', '--remote-debugging-pipe', '--user-data-dir=' + str(profile_dir), '--no-first-run',
                '--no-default-browser-check', '--disable-gpu', '--hide-scrollbars', '--disable-extensions', '--disable-background-networking',
                '--disable-component-update', '--disable-sync', '--metrics-recording-only', '--window-size=%d,%d' % (WIDTH, HEIGHT)] + list(extra) + ['about:blank']
        self.proc = subprocess.Popen(args, preexec_fn=place, pass_fds=(3, 4, child_r, child_w), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(child_r)
        os.close(child_w)
        self.w, self.r = to_w, from_r
        self.next_id, self.replies, self.events, self.problems = 0, {}, queue.Queue(), []
        self.session = None
        self.paused = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        target = self.send('Target.createTarget', {'url': 'about:blank'}, session=False)['targetId']
        self.session = self.send('Target.attachToTarget', {'targetId': target, 'flatten': True}, session=False)['sessionId']
        for dom in ('Page', 'Runtime', 'Log', 'DOM'):
            self.send(dom + '.enable')
        self.size(HEIGHT)

    def _pump(self):
        buf = b''
        while True:
            try:
                chunk = os.read(self.r, 1 << 16)
            except OSError:
                chunk = b''
            if not chunk:
                self.events.put(None)
                return
            buf += chunk
            while b'\0' in buf:
                raw, buf = buf.split(b'\0', 1)
                msg = json.loads(raw.decode('utf-8'))
                if 'id' in msg:
                    self.replies.setdefault(msg['id'], queue.Queue()).put(msg)
                    continue
                m, p = msg.get('method'), msg.get('params') or {}
                if m == 'Runtime.exceptionThrown':
                    d = p.get('exceptionDetails') or {}
                    self.problems.append('exception: %s %s' % (d.get('text', ''), ((d.get('exception') or {}).get('description') or '')[:400]))
                elif m == 'Runtime.consoleAPICalled' and p.get('type') == 'error':
                    self.problems.append('console.error: ' + ' '.join(str(a.get('value', a.get('description', ''))) for a in p.get('args', []))[:400])
                elif m == 'Log.entryAdded' and (p.get('entry') or {}).get('level') == 'error':
                    e = p['entry']
                    # a pick with no draft yet answers 404 by design; the page shows "not tailored yet"
                    if not ('/api/drafts/' in e.get('url', '') and '404' in e.get('text', '')):
                        self.problems.append('log: %s %s' % (e.get('text', ''), e.get('url', '')))
                elif m == 'Fetch.requestPaused':
                    self.paused.put(p)

    def send(self, method, params=None, session=True, timeout=30):
        self.next_id += 1
        i = self.next_id
        msg = {'id': i, 'method': method, 'params': params or {}}
        if session and self.session:
            msg['sessionId'] = self.session
        q = self.replies.setdefault(i, queue.Queue())
        os.write(self.w, json.dumps(msg).encode('utf-8') + b'\0')
        try:
            reply = q.get(timeout=timeout)
        except queue.Empty:
            raise RuntimeError('the browser did not answer %s' % method)
        del self.replies[i]
        if 'error' in reply:
            raise RuntimeError('%s: %s' % (method, reply['error'].get('message')))
        return reply.get('result') or {}

    def size(self, height):
        self.send('Emulation.setDeviceMetricsOverride', {'width': WIDTH, 'height': height, 'deviceScaleFactor': 1, 'mobile': False})

    def theme(self, name):
        self.send('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': name}]})

    def js(self, expr):
        r = self.send('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': True})
        if r.get('exceptionDetails'):
            raise RuntimeError('script failed: %s: %s' % (expr[:120], (r['exceptionDetails'].get('exception') or {}).get('description', r['exceptionDetails'].get('text'))))
        return (r.get('result') or {}).get('value')

    def wait(self, expr, what=None, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.js('!!(%s)' % expr):
                return
            time.sleep(0.1)
        raise RuntimeError('timed out waiting for ' + (what or expr))

    def goto(self, url):
        self.send('Page.navigate', {'url': url})
        self.wait('document.readyState === "complete"', 'the page to load')

    def click(self, sel):
        self.wait('document.querySelector(%s)' % json.dumps(sel), sel)
        self.js('document.querySelector(%s).click()' % json.dumps(sel))

    def fill(self, sel, value):
        self.wait('document.querySelector(%s)' % json.dumps(sel), sel)
        self.js('(function(){var n=document.querySelector(%s);n.value=%s;n.dispatchEvent(new Event("input",{bubbles:true}));n.dispatchEvent(new Event("change",{bubbles:true}));})()'
                % (json.dumps(sel), json.dumps(value)))

    def key(self, k):
        self.js('document.dispatchEvent(new KeyboardEvent("keydown",{key:%s,bubbles:true}))' % json.dumps(k))

    def files(self, sel, paths):
        doc = self.send('DOM.getDocument', {'depth': 0})['root']['nodeId']
        node = self.send('DOM.querySelector', {'nodeId': doc, 'selector': sel})['nodeId']
        self.send('DOM.setFileInputFiles', {'nodeId': node, 'files': [str(p) for p in paths]})

    def note(self, text):
        """Put a plain notice at the top of the page for the next picture (text='' takes it away). The app itself
        cannot know a stand-in answered, so the tool says it on screen where a picture shows stand-in output."""
        self.js('(function(){var o=document.getElementById("shot-note");if(o)o.remove();var t=%s;if(!t)return;'
                'var n=document.createElement("p");n.id="shot-note";n.textContent=t;'
                'n.style.cssText="margin:0 0 .8rem;padding:.4rem .7rem;border:2px dashed var(--warn);border-radius:6px;color:var(--fg);background:var(--bg);font-weight:600";'
                'var m=document.querySelector("main");m.insertBefore(n,m.firstChild);})()' % json.dumps(text))

    def shot(self, out, name, height=HEIGHT):
        self.size(height)
        time.sleep(0.25)
        data = self.send('Page.captureScreenshot', {'format': 'png'})['data']
        (out / name).write_bytes(base64.b64decode(data))
        self.size(HEIGHT)
        print('  wrote %s' % name)

    def close(self):
        try:
            self.send('Browser.close', session=False, timeout=5)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        for fd in (self.w, self.r):
            try:
                os.close(fd)
            except OSError:
                pass


def start_app(data, port, cli_dir):
    env = dict(os.environ, SHORTLIST_DATA=str(data), SHORTLIST_PORT=str(port), SHORTLIST_HOST='127.0.0.1',
               PATH=os.pathsep.join([str(cli_dir), os.path.dirname(sys.executable), '/usr/bin', '/bin']))
    for k in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY'):
        env.pop(k, None)
    for k in ('TOKEN', 'ALLOWED_HOSTS', 'PROVIDER_BASE_URL', 'PROVIDER_MODEL', 'EXTRA_PROGRAMS'):
        env.pop('SHORTLIST_' + k, None)
        env.pop('JOBKIT_' + k, None)   # the older names are still read
    proc = subprocess.Popen([sys.executable, str(ROOT / 'server' / 'app.py')], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
    end = time.time() + 30
    while time.time() < end:
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d/api/health' % port, timeout=2) as r:
                if r.status == 200:
                    return proc
        except OSError:
            time.sleep(0.2)
        if proc.poll() is not None:
            break
    proc.kill()
    raise RuntimeError('the app did not start')


PAGE_W, PAGE_H = 816, 1056          # US Letter at 96 pixels to the inch
MARGIN_TOP, MARGIN_SIDE = 48, 59.52  # the classic layout's 0.5in and 0.62in
COVER_TEXT = ['I have spent eight years building small, reliable web services and the tools around them, most recently at Example Corp.',
              'At Example Corp I cut nightly build time from 40 minutes to 12 and wrote the on-call guide the engineering group still uses.',
              'I would like to bring the same care to your platform team, and I can start after a four-week notice period.']


def document_pages(br, out, tmp, doc, stem, margin_top=MARGIN_TOP, margin_side=MARGIN_SIDE):
    """Pictures of a printed document, one per page, at 100% and 200%.

    The PDF is made by the same browser call as an export. Its pages are then drawn from the same HTML in print
    media at the PDF's page width, with each page break put where the PDF has it (read from the PDF's own text
    positions by tools/pdf_probe.py). Before any picture is taken, every text element must compute to pure black,
    and the text of each page must end inside its page, or this raises."""
    from core import render_resume
    import pdf_probe
    pdf, page = tmp / (stem + '.pdf'), tmp / (stem + '.html')
    render_resume.export_pdf(doc, pdf)
    pages, fonts = pdf_probe.read(str(pdf))
    if not all(emb for _n, emb in fonts):
        raise RuntimeError('%s: a font is not embedded in the PDF: %s' % (stem, fonts))
    firsts = [pdf_probe.text_lines(pg)[0][2].strip() for pg in pages[1:]]
    page.write_text(doc, 'utf-8')
    br.send('Emulation.setEmulatedMedia', {'media': 'print'})
    made = []
    try:
        for scale, tag in ((1, ''), (2, '-200')):
            br.send('Emulation.setDeviceMetricsOverride', {'width': PAGE_W, 'height': PAGE_H, 'deviceScaleFactor': scale, 'mobile': False})
            br.goto(page.as_uri())
            bad = br.js('(function(){var out=[];document.querySelectorAll("body *").forEach(function(n){'
                        'var own=Array.prototype.some.call(n.childNodes,function(c){return c.nodeType===3&&c.textContent.trim();});'
                        'if(own&&getComputedStyle(n).color!=="rgb(0, 0, 0)")out.push(n.tagName+" "+getComputedStyle(n).color);});return out;})()')
            if bad:
                raise RuntimeError('%s: text that is not pure black: %s' % (stem, bad[:5]))
            br.js('(function(){var s=document.createElement("style");s.textContent='
                  '"html{background:#fff}body{width:%dpx;margin:0;padding:%dpx %.2fpx 0;box-sizing:border-box}";document.head.appendChild(s);})()'
                  % (PAGE_W, margin_top, margin_side))
            for k, first in enumerate(firsts, start=1):
                moved = br.js('(function(){var want=%s.toLowerCase().replace(/\\s+/g," ");var all=document.querySelectorAll("body li, body p, body h2, body h3");'
                              'for(var i=0;i<all.length;i++){var n=all[i];var t=n.textContent.toLowerCase().replace(/\\s+/g," ").trim();'
                              'if(t.indexOf(want)===0&&!n.hasAttribute("data-break")){n.setAttribute("data-break","1");'
                              'var top=n.getBoundingClientRect().top+window.scrollY;var gap=%d-top;if(gap<0)return "late";'
                              'n.style.marginTop=(parseFloat(getComputedStyle(n).marginTop)+gap)+"px";'
                              'var now=n.getBoundingClientRect().top+window.scrollY;n.style.marginTop=(parseFloat(n.style.marginTop)+(%d-now))+"px";return "ok";}}return "none";})()'
                              % (json.dumps(first[:60]), k * PAGE_H + margin_top, k * PAGE_H + margin_top))
                if moved != 'ok':
                    raise RuntimeError('%s: page %d of the PDF starts with "%s" and that place was not found in the page (%s)' % (stem, k + 1, first[:40], moved))
            for k in range(len(pages)):
                name = '%s%s%s.png' % (stem, '-p%d' % (k + 1) if len(pages) > 1 else '', tag)
                data = br.send('Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': True,
                                                          'clip': {'x': 0, 'y': k * PAGE_H, 'width': PAGE_W, 'height': PAGE_H, 'scale': 1}})['data']
                (out / name).write_bytes(base64.b64decode(data))
                made.append(name)
                print('  wrote %s' % name)
            # the text ends above the last page's bottom margin: the breaks really are where the PDF has them
            height = br.js('document.body.getBoundingClientRect().height')
            over = ['the last page runs %dpx past its bottom margin' % (height - (len(pages) * PAGE_H - margin_top))] if height > len(pages) * PAGE_H - margin_top + 4 else []
            if over:
                raise RuntimeError('%s: %s' % (stem, over))
    finally:
        br.send('Emulation.setEmulatedMedia', {'media': ''})
        br.size(HEIGHT)
    return made, len(pages)


def resume_pictures(br, out, tmp):
    """The default resume and cover note as printed: the long fixture runs to a second page and is not cut."""
    from core import render_cover, render_resume, tailor
    prof = json.loads((ROOT / 'tests' / 'fixtures' / 'robin-long.json').read_text('utf-8'))
    fitted, _, _ = tailor.fit_export(tailor.whole_draft(prof), prof, 2, tailor.measured(prof, 'classic'))
    _made, n = document_pages(br, out, tmp, tailor.render(fitted, prof, 'classic'), '16-resume-classic')
    if n != 2:
        raise RuntimeError('the long fixture should print on 2 pages, and printed on %d' % n)
    draft = tailor.Draft(cover=[{'text': t, 'cites': ['role-1']} for t in COVER_TEXT])
    posting = {'title': 'Platform Engineer', 'company': 'Northwind Example'}
    _made, n = document_pages(br, out, tmp, render_cover.render_cover_html(draft, prof, posting, options={'date': '2026-12-11'}), '17-cover-classic', 72, 86.4)
    if n != 1:
        raise RuntimeError('the cover note should print on 1 page, and printed on %d' % n)
    # depth: a senior profile tailored from a short model reply, before fill() (as drafted) and after it
    sr = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
    reply = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-reply.json').read_text('utf-8'))
    posting = {'posting_id': 'demo', 'company': 'Northwind Example', 'title': 'Principal Platform Engineer',
               'description': 'Requirements\n- Kubernetes and Terraform at scale\n- Kafka\n- reliability and incident response\n- Python or Go\n- mentoring'}
    before = tailor.build_draft(sr, posting, reply)
    measure = tailor.measured(sr, 'classic')
    fitted, _, _ = tailor.fit_export(before, sr, 2, measure)
    _made, n = document_pages(br, out, tmp, tailor.render(fitted, sr, 'classic'), '19-resume-depth-before')
    if n != 2:   # one page and a stub: the second page holds only the end of the skills and the education
        raise RuntimeError('the senior draft before fill should print on 1 page and a stub, and printed on %d' % n)
    after, _, _ = tailor.fit_export(tailor.fill(before, sr, 2, pages=measure), sr, 2, measure)
    _made, n = document_pages(br, out, tmp, tailor.render(after, sr, 'classic'), '19-resume-depth-after')
    if n != 2:
        raise RuntimeError('the senior draft after fill should print on 2 pages, and printed on %d' % n)


def run(out, browser_path):
    from core import render_resume
    tmp = Path(tempfile.mkdtemp(prefix='shortlist-shots-'))
    app = br = None
    try:
        data = tmp / 'data'
        data.mkdir()
        # a copy of the stand-in CLI, so the path the page shows is in the temporary folder
        shutil.copytree(FAKE_CLI, tmp / 'bin')
        (tmp / 'reread.txt').write_text(REREAD, 'utf-8')
        port = free_port()
        base = 'http://127.0.0.1:%d/' % port
        app = start_app(data, port, tmp / 'bin')
        br = Browser(browser_path, tmp / 'browser', render_resume._sandbox_flags())
        br.theme('light')

        # 1. first run, on an empty data folder
        br.goto(base)
        br.wait('document.querySelector("[data-screen=onboarding]")', 'the first-run screen')
        br.wait('document.querySelector("#first-clis button.choice")', 'the CLI choices')
        br.wait('!document.querySelector("#first-sources").hasAttribute("aria-busy")')
        br.files('#files', [ROOT / 'tests' / 'fixtures' / 'onboarding' / 'resume.txt'])
        br.wait('document.querySelector("#resume-state.ok")', 'the resume to be read')
        br.fill('#kw', 'engineer\nengineering manager')
        br.shot(out, '01-first-run.png', 900)
        br.click('#extract')
        br.wait('document.querySelector("[data-screen=home]") && document.querySelector("#empty-picks")', 'the list after first run')
        br.shot(out, '02-first-list.png')

        # the rest uses Robin's full demo profile and the demo postings
        seed(data)
        yesterday = int((time.time() - 86400) * 1000)
        br.js('localStorage.removeItem("jobkit-list"); localStorage.setItem("jobkit-last-visit", "%d"); localStorage.setItem("jobkit-unplaced", %s)' % (yesterday, json.dumps(json.dumps(UNPLACED))))

        # 2. loading: hold the list request to show the waiting state
        br.send('Fetch.enable', {'patterns': [{'urlPattern': '*/api/picks*'}]})
        br.send('Page.reload')
        held = br.paused.get(timeout=20)
        br.wait('document.querySelector("#list-empty .skeleton")', 'the skeleton rows')
        br.shot(out, '03-loading.png')
        br.send('Fetch.continueRequest', {'requestId': held['requestId']})
        br.send('Fetch.disable')
        br.wait('document.querySelectorAll("#rows .row").length >= 6', 'the ranked rows')
        br.wait('document.querySelector(".posting-text")', 'the posting text')

        # 3. provider: detect, one click, test
        br.goto(base + '#/provider')
        br.wait('document.querySelector(".use-cli[data-cli=claude]:not([disabled])")', 'the detected CLI')
        br.click('.use-cli[data-cli=claude]')
        br.wait('document.querySelector("#provider-status").getAttribute("data-kind") === "command"', 'the preset to be saved')
        br.click('#provider-test')
        br.wait('document.querySelector("#provider-test-ok")', 'the test reply')
        br.note(STAND_IN % 'The reply "OK" below')
        br.shot(out, '10-provider.png', 1000)
        br.note('')

        # 4. home
        br.goto(base + '#/new')
        br.wait('document.querySelectorAll("#rows .row").length >= 6 && document.querySelector(".posting-text")', 'the list')
        br.shot(out, '04-home.png')
        br.theme('dark')
        br.shot(out, '14-home-dark.png')
        br.theme('light')

        # 5. filters: remote only, a salary floor, the rest open
        br.click('[data-filter=mode-remote]')
        br.js('document.querySelector("#more-filters").open = true')
        br.fill('#f-salary', '120000')
        br.wait('document.querySelector(".badge.nosalary")', 'the no-salary mark')
        br.shot(out, '05-filters.png', 1000)
        br.click('#f-reset')
        br.js('document.querySelector("#more-filters").open = false')

        # 6. pick and tailor in one key, then skip the next with Undo showing
        br.key('p')
        br.wait('document.querySelector(".row .rowstatus[data-kind=ok] .open-pick")', 'the pick to be tailored', 60)
        br.key('j')
        br.key('j')
        br.key('x')
        br.wait('document.querySelector(".row .undo")', 'the Undo button')
        br.shot(out, '06-pick-and-skip.png')
        br.key('u')
        br.wait('!document.querySelector(".row .undo")', 'the skip to be undone')

        # 7. add a posting
        br.click('#add-open')
        br.wait('document.querySelector("#add-dialog[open]")')
        br.shot(out, '07-add.png')
        br.click('#add-close')

        # 8. my picks and the pick's page
        br.goto(base + '#/picks')
        br.wait('document.querySelector(".pickcard .pick-state.ok")', 'the pick card')
        br.shot(out, '08-my-picks.png')
        br.click('.pickcard a')
        br.wait('document.querySelector("#draft") && document.querySelector("#left-out li")', 'the draft')
        br.note(STAND_IN % 'The tailored resume and cover note below')
        br.shot(out, '09-pick.png', 1150)
        br.note('')
        # fit questions on the pick: a gap, the question, and an answer being typed (not saved, so the demo data stays)
        br.wait('document.querySelector("#fit-questions .fitq, #fitq-none")', 'the fit questions')
        br.js('(function(){var t=document.querySelector("#fit-questions .fitq-text");if(t){t.value="Set up CI for 6 services on GitHub Actions, cutting merge waits from 30 to 8 minutes.";}'
              'document.querySelector("#fit-questions").scrollIntoView();})()')
        br.shot(out, '20-fit-questions.png')

        # 9. sources
        br.goto(base + '#/sources')
        br.wait('document.querySelector("#src-boards .source")', 'the sources')
        br.wait('/stored/.test(document.querySelector(".src-facts").textContent)', 'the counts')
        br.shot(out, '11-sources.png', 1150)

        # 10. profile, then a re-read as a reviewed merge
        br.goto(base + '#/profile')
        br.wait('document.querySelector(".rolecard") && /cited by/.test(document.querySelector("#profile-body").textContent)', 'the profile with its citations')
        # the role picker for an unplaced line starts empty, and its button waits for a choice
        br.wait('document.querySelector(".place-role").value === "" && document.querySelector(".place-bullet").disabled', 'an empty role picker with its button off')
        br.js('(function(){var s=document.querySelectorAll(".place-role")[1];s.value=s.options[1].value;s.dispatchEvent(new Event("change",{bubbles:true}));})()')
        br.wait('!document.querySelectorAll(".place-bullet")[1].disabled && document.querySelectorAll(".place-bullet")[0].disabled', 'the button to turn on only for the chosen line')
        br.shot(out, '12-profile.png', 1500)
        br.files('#reread-file', [tmp / 'reread.txt'])
        br.wait('document.querySelector("#merge .merge-list li")', 'the merge review')
        br.js('document.querySelector("main").scrollTop = 0')
        br.shot(out, '13-profile-merge.png', 900)
        br.click('#merge-cancel')

        # 10b. the same re-read by the provider (the stand-in): the review with each field's source, the places
        # where it and the built-in reader differ, and Retry
        br.js('document.querySelector("#reread-model").checked = true')
        br.files('#reread-file', [ROOT / 'tests' / 'fixtures' / 'import' / 'resume-model.txt'])
        br.wait('document.querySelector("#merge #import-review")', 'the provider import review', 60)
        br.wait('document.querySelector("#import-review .src") && document.querySelector("#import-retry")', 'the sources and Retry')
        br.note(STAND_IN % 'The fields read below')
        br.js('(function(){var r=document.querySelector("#import-review");r.parentNode.insertBefore(document.getElementById("shot-note"),r);r.previousSibling.scrollIntoView();})()')
        br.shot(out, '18-import-review.png', 1100)
        br.note('')
        br.click('#merge-cancel')
        br.js('document.querySelector("#reread-model").checked = false')

        # 11. is it working?
        br.goto(base + '#/working')
        br.wait('document.querySelector("#source-table") && document.querySelector("#week-table") && !document.querySelector("#checks [aria-busy]")', 'the health page')
        br.shot(out, '15-working.png', 900)

        # 12. the resume and cover note as printed: one column, pure black, the long fixture on two pages
        resume_pictures(br, out, tmp)
        return list(br.problems)
    except RuntimeError:
        # say what the page reported, and what it showed, before the temporary folder goes
        if br:
            for prob in br.problems:
                print('  PAGE PROBLEM ' + prob)
            try:
                print('  page text: ' + (br.js('document.querySelector("main").innerText') or '')[:600].replace('\n', ' | '))
            except RuntimeError:
                pass
        raise
    finally:
        if br:
            br.close()
        if app:
            app.terminate()
            try:
                app.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv):
    if os.name != 'posix':
        print('screenshots.py drives the browser over a pipe and needs a POSIX system.')
        return 2
    from core import render_resume
    out = ROOT / 'docs' / 'img' / 'ux'
    if '--out' in argv:
        out = Path(argv[argv.index('--out') + 1]).resolve()
    browser = render_resume.find_browser()
    if not browser:
        print('No Chrome was found. Set CHROME_BIN to a Chrome, Chromium or headless shell binary.')
        return 2
    out.mkdir(parents=True, exist_ok=True)
    try:
        problems = run(out, browser)
    except RuntimeError as e:
        print('FAIL: %s' % e)
        return 1
    for p in problems:
        print('  PAGE PROBLEM ' + p)
    print('screenshots: %d files in %s, %d page problems' % (len(list(out.glob('*.png'))), out, len(problems)))
    return 1 if problems and '--check' in argv else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
