"""Capture the local demo editor and compare its labels with Chrome exports."""
import base64
import json
import os
from pathlib import Path
import re
import statistics
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import render_resume as rr, resume_style, resume_design
from tools import pdf_probe
from server.resume_preview import block_minimum


def geometry(path, style, profile):
    """Measure main-column wrapped bullet pitches and printable box baselines in pt."""
    pages, _ = pdf_probe.read(path)
    rows = [pdf_probe.text_lines(page) for page in pages]
    result = dict(pdf_pages=len(rows), pdf_fill=round(100 * (pages[-1]['box'][3] - 36 - rows[-1][-1][0])
                                                      / (pages[-1]['box'][3] - 72), 2))
    if len(rows) == 2:
        left = 43.2 if style == resume_style.PRESETS['Folio'] else 39.6
        indent = 12 if style['markers'] else 10
        pitches = []
        for page in rows:
            # A continuation begins at the hanging indent. A new item starts at its marker.
            steps = [a[0] - b[0] for a, b in zip(page, page[1:])
                     if abs(b[1] - left - indent) < 1 and left - 1 <= a[1] <= left + indent + 1]
            pitches.append(round(statistics.mean(steps), 3))
        def letters(text):
            return re.sub('[^a-z]', '', text.lower())
        start = letters(rows[1][0][2])
        role = any(letters(r['company']) and start.startswith(letters(r['company']))
                   for r in profile['roles'])
        # The first line has a marker (or starts at the margin for Index).
        # Wrapped lines alone start at the hanging indent.
        lines = 1
        for _, x, _ in rows[1][3 if role else 1:]:
            if abs(x - left - indent) >= 1:
                break
            lines += 1
        result.update(first_gap=round(rows[0][-1][0] - 36, 2), next_role=role, pitch=pitches,
                      bullet_lines=lines, legal_lines=lines if lines <= 3 else 2,
                      block_min=block_minimum(style, role, lines, pitches[1]))
        if role:
            result['role_min'] = result['block_min']
    return result


def capture(br, base, out):
    ready = """document.querySelector('.style-preview:not([aria-busy]) iframe') &&
               document.querySelector('.style-editor').textContent.includes('Preview updated')"""
    def shot(name):
        br.shot(out, name + '.png', 1200)
        (out / (name + '.png')).chmod(0o600)

    br.goto(base + '#/settings')
    br.wait(ready, timeout=120)
    br.wait("document.body.textContent.includes('Sample content.')")
    shot('first-run')
    br.send('Fetch.enable', {'patterns': [{'urlPattern': '*/api/resume-preview'}]})
    br.click('input[name=columns][value=two-column]')
    held = br.paused.get(timeout=20)
    br.wait("""document.querySelector('.style-preview>div').style.opacity === '0.6' &&
               document.body.textContent.includes('Updating preview…')""")
    shot('loading')
    br.send('Fetch.continueRequest', {'requestId': held['requestId']})
    br.wait(ready, timeout=120)
    br.wait("document.querySelector('.style-preview iframe').srcdoc.includes('<aside>')")
    shot('two-column')
    br.click('input[name=columns][value=single]')
    held = br.paused.get(timeout=20)
    br.send('Fetch.fulfillRequest', {'requestId': held['requestId'], 'responseCode': 500,
            'responseHeaders': [{'name': 'Content-Type', 'value': 'application/json'}],
            'body': base64.b64encode(b'{"error":"Preview render failed."}').decode()})
    br.send('Fetch.disable')
    br.wait("""document.querySelector('.style-preview iframe') &&
               document.querySelector('.style-editor [data-error]') && document.body.textContent.includes('Retry')""")
    shot('error-retry')
    br.js("""Array.from(document.querySelectorAll('.style-editor button')).find(b => b.textContent === 'Retry').click()""")
    br.wait(ready, timeout=120)
    shot('single')
    br.click('input[name=preset][value=Margin]')
    br.wait(ready, timeout=120)
    before = len(br.problems)
    br.js("""for (let i=0; i<20; i++) document.querySelector('input[name=columns]:not(:checked)').click()""")
    br.wait(ready, timeout=120)
    br.wait("""document.querySelector('input[name=columns]:checked').value === 'two-column' &&
               document.querySelector('.style-preview iframe').srcdoc.includes('<aside>')""")
    shot('after-20')
    if br.problems[before:]:
        raise RuntimeError(br.problems[before:])
    br.click('.style-editor > button.primary')
    br.wait("document.body.textContent.includes('Design saved for all jobs.')", timeout=120)
    shot('updated')


def run(out, browser):
    from tools import screenshots
    from core import paths, postings, profile
    from sources.base import Posting
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=out.resolve()) as tmp:
        os.environ['TMPDIR'] = tmp
        os.environ['SHORTLIST_DATA'] = str(Path(tmp) / 'data')
        data = paths.data_dir()
        data.mkdir(mode=0o700)
        port = screenshots.free_port()
        base = 'http://127.0.0.1:%d/' % port
        proc = screenshots.start_app(data, port, screenshots.FAKE_CLI)
        br = None
        try:
            br = screenshots.Browser(browser, Path(tmp) / 'browser', rr._sandbox_flags())
            capture(br, base, out)
            pid = postings.add(Posting('paste', 'demo', 'Example Corp', 'Software Engineer', '',
                                       'Springfield', 'Software development.', ''), 'paste')[0].id
            results = []
            for label, fixture in [('demo', 'fixtures/robin-profile.json'), ('long', 'tests/fixtures/robin-long.json')]:
                p = json.loads((ROOT / fixture).read_text())
                profile.save(p)
                if label == 'demo':
                    br.goto(base + '?job#/pick/' + pid)
                    br.wait("document.querySelector('.layout-row span')?.textContent === 'Design: Margin'")
                    br.shot(out, 'job-design.png', 1200)
                    (out / 'job-design.png').chmod(0o600)
                for name, style in resume_style.PRESETS.items():
                    opts = dict(style=style)
                    if style['image'] != 'off':
                        opts['rgb'] = base64.b64encode(bytes([80, 140, 155]) * 160 * 160).decode()
                    resume_design.design(opts)
                    url = base + '?case=%d#/settings' % len(results)
                    br.goto(url)
                    br.wait("location.href === %s && document.querySelector('.style-editor')?.textContent.includes('%% full')"
                            % json.dumps(url), timeout=180)
                    summary = br.js("document.querySelector('.style-editor').textContent")
                    match = re.search(r'(\d+) pages? · page \d+ (\d+)% full', summary)
                    if not match or 'Estimated ·' in summary:
                        raise RuntimeError('Expected a measured preview')
                    frames = br.js("document.querySelectorAll('.style-preview iframe').length")
                    if frames != int(match[1]) or frames != (1 if label == 'demo' else 2):
                        raise RuntimeError('Unexpected fitted page count for %s %s' % (name, label))
                    br.js("JK.api('POST', '/api/postings/%s/export-untailored', {}).then(r => window.exportResult = r); void 0" % pid)
                    br.wait('window.exportResult', timeout=180)
                    response = br.js('window.exportResult')
                    if not response['ok']:
                        raise RuntimeError(response['body']['error'])
                    measured = geometry(data / 'out' / response['body']['file'], style, p)
                    results.append(dict(design=name, profile=label, preview_pages=frames,
                                        preview_fill=int(match[2]), **measured))
                    resume_design._write(out / 'parity.json', results)
            if any(r['preview_pages'] != r['pdf_pages'] or abs(r['preview_fill'] - r['pdf_fill']) > 3 for r in results):
                raise RuntimeError('Preview mismatch. See parity.json')
        finally:
            if br:
                br.close()
            proc.terminate()
            proc.wait()


if __name__ == '__main__':
    os.umask(0o077)
    browser = rr.find_browser()
    if not browser:
        sys.exit('No print browser available. Set CHROME_BIN.')
    os.environ['CHROME_BIN'] = str(Path(browser).resolve())
    run(Path(sys.argv[1]), os.environ['CHROME_BIN'])
