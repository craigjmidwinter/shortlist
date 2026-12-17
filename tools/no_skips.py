#!/usr/bin/env python3
"""Fail when a unittest run reports any skipped test (CI runs this on the unittest log, after the run).

  python3 tools/no_skips.py unittest.log

Reads the run's summary: the last "Ran N tests" line and the result line after it ("OK", "OK (skipped=2)",
"FAILED (failures=1, skipped=3)"). Passes only for a run that finished with no skip; a log with no summary fails.
"""
import re
import sys

RAN = re.compile(r'^Ran (\d+) tests? in ')
RESULT = re.compile(r'^(OK|FAILED)(?: \((.*)\))?\s*$')


def summary(text):
    """(tests run, result word, {counter: n}) of the last summary in a unittest log, or None."""
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        m = RAN.match(lines[i])
        if not m:
            continue
        for line in lines[i + 1:]:
            r = RESULT.match(line.strip())
            if r:
                counts = {k.strip(): int(v) for k, v in (p.split('=') for p in (r.group(2) or '').split(',') if '=' in p)}
                return int(m.group(1)), r.group(1), counts
        return None
    return None


def check(text):
    """('', ok) or (reason, not ok)."""
    got = summary(text)
    if got is None:
        return 'no unittest summary line was found'
    ran, word, counts = got
    if counts.get('skipped'):
        return '%d of %d tests were skipped; every test must run' % (counts['skipped'], ran)
    if word != 'OK':
        return 'the unittest run did not pass'
    return ''


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip())
        return 2
    with open(argv[0], encoding='utf-8', errors='replace') as fh:
        text = fh.read()
    why = check(text)
    if why:
        print('NO-SKIPS FAIL: ' + why)
        return 1
    print('NO-SKIPS PASS: %d tests ran, none skipped' % summary(text)[0])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
