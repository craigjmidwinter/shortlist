"""Role family: is a posting the kind of work the user searches for?

The family is a setting (preferences.role_family). A software-engineering family (or none set) uses the
software title and duty lists below. Any other family matches the words of the setting in the title and
description, and sorts everything else as 'ambiguous'.
"""
import re

from . import ranking
T = ranking.text
# Business development is checked before the software list: 'Business Developer' and 'New Business Developer (Software)'
# carry the word developer, and BDR/SDR/BD titles carry no software word at all (FIX-AUDIT2 #16).
BUSINESS_DEVELOPMENT = ('business development', '\\b(business develop(?:er|ment)s?|biz ?dev|bdr|sdr|bdm|bd (?:manager|lead|director|representative|rep|executive|associate|specialist)|(?:sales|account|market|lead) development (?:representative|rep|manager|lead|executive)|(?:strategic )?partnerships? (?:manager|lead|director|associate|specialist|executive|development)|(?:head|director|vp|vice president) of partnerships|strategic partnerships|alliances? (?:manager|lead|director)|channel (?:manager|partner manager|sales))\\b')
OTHER_TITLES = [BUSINESS_DEVELOPMENT, ('mobile', '\\b(ios|android|mobile|swift|swiftui|kotlin|react native|flutter|xamarin)\\b'), ('support', '\\b(technical support|customer support|support (?:engineer|manager|director|operations)|help ?desk|service desk|desktop support|it (?:support|operations|manager|director)|network administrator|systems administrator)\\b'), ('sales', '\\b(sales engineer|solutions? (?:engineer|architect|consultant)|pre-?sales|customer success|field engineer|account (?:manager|executive)|business development)\\b'), ('pm', '\\b(product manager|product owner|project manager|program manager|programme manager|scrum master|delivery manager|technical program manager|tpm)\\b'), ('analyst', '\\b(data analyst|business analyst|bi analyst|reporting analyst|analytics manager|financial analyst)\\b'), ('non-software engineering', '\\b(mechanical|electrical|civil|structural|chemical|process|manufacturing|industrial|piping|hvac|geotechnical|mining|petroleum|controls|instrumentation|municipal|geomatics) engineer(?:ing)?\\b')]
SOFTWARE_TITLE = re.compile('\\b(software|backend|back-end|frontend|front-end|full[- ]?stack|platform|infrastructure|site reliability|sre|devops|cloud|developer|programmer|machine learning|ml|ai|data engineer|member of technical staff|mts|web)\\b', re.I)
LEAD_TITLE = re.compile('\\b(engineering manager|manager,? (?:software )?engineering|software development manager|director,? (?:of )?(?:software )?engineering|(?:director|vp|vice president|head|svp|evp)\\b[^.]{0,40}\\bengineering|head of engineering|cto|chief technology officer|engineering (?:director|lead))\\b', re.I)
SOFT_DUTIES = re.compile('\\b(software|codebase|code review|pull requests?|apis?|microservices?|distributed systems?|kubernetes|k8s|docker|ci/cd|python|golang|\\bgo\\b|java|typescript|javascript|rust|c\\+\\+|react|aws|gcp|azure|backend|frontend|sdk|saas|llms?|machine learning|deploy(?:ment)?s?)\\b', re.I)
MOBILE_DUTIES = re.compile('\\b(ios|android|swift|swiftui|kotlin|jetpack compose|objective-c|xcode|react native|flutter|mobile apps?|app store|play store|mvvm)\\b', re.I)
NONSOFT_DUTIES = re.compile('\\b(manufactur\\w+|plant|piping|hvac|p\\.?\\s?eng|professional engineer|hse|health,? safety|pressure (?:equipment|vessels?)|equipment selection|site design|field service|commissioning|fabrication|welding|oil (?:and|&) gas|mechanical|electrical systems|civil works|construction|ticket queues?|sla|escalations? queue|municipal|wastewater|water resources|transit|roadways?|bridges|land development)\\b', re.I)

def is_software(prefs=None):
    fam = T(ranking.preferences(prefs)['role_family']).lower()
    return not fam or bool(re.search('software|developer|programm|devops|web|machine learning|\\bit\\b|tech', fam))


def disciplines(prefs):
    fam = T(ranking.preferences(prefs)['role_family']).lower()
    ignore = {'and', 'the', 'for', 'work', 'role', 'roles', 'senior', 'staff', 'principal', 'director',
              'head', 'manager', 'lead', 'leadership', 'management', 'vice', 'president', 'executive', 'chief'}
    return [w for w in re.findall('[a-z][a-z+#.]*', fam) if len(w) >= 3 and w not in ignore]


def family(c, prefs=None):
    """(group, note): group is software, leadership, target, ambiguous or other."""
    title = T(c.get('title'))
    desc = T(c.get('description')) or T(c.get('_jd'))
    if not is_software(prefs):
        # Crude stem so nursing matches nurse.
        words = [w if len(w) < 6 else w[:max(4, len(w) - 3)] for w in disciplines(prefs)]
        if not words:
            return ('ambiguous', 'no role family set')
        rx = re.compile('\\b(?:' + '|'.join(re.escape(w) for w in words) + ')', re.I)
        if rx.search(title):
            return ('target', '')
        return ('target', '') if len(rx.findall(desc)) >= 3 else ('ambiguous', 'title outside the target family')
    t = title.lower()
    for fam, rx in OTHER_TITLES:
        if re.search(rx, t, re.I):
            return ('other', fam)
    soft = len(SOFT_DUTIES.findall(desc))
    nonsoft = len(NONSOFT_DUTIES.findall(desc))
    mobile = len(MOBILE_DUTIES.findall(desc))
    if mobile >= 5 and mobile >= soft:
        return ('other', 'mobile (duties)')
    if nonsoft >= 4 and nonsoft >= 2 * max(soft, 1):
        return ('other', 'non-software engineering (duties)')
    if LEAD_TITLE.search(title):
        return ('leadership', '') if soft >= 3 else ('ambiguous', 'leadership title, few software duties')
    if SOFTWARE_TITLE.search(title):
        return ('software', '') if soft >= 2 or not desc else ('ambiguous', 'software title, few software duties')
    return ('software', '') if soft >= 8 else ('ambiguous', 'title outside the target families')
