"""
Local (non-AI) fallback for PPTX slide drafting.

Derives slide bullets from the already-generated report content.
The report is guaranteed complete after Phase A (AI or local fallback),
so this module always has good source material.

Each drafter returns a newline-separated string of bullet lines matching
the same format that the AI path produces, so pptx_builder.py consumes
both paths identically.
"""

import logging
import re

logger = logging.getLogger(__name__)


def _text(content, key):
    if not content:
        return ''
    return (content.get(key) or '').strip()


def _sentences(text, max_n=None):
    parts = re.split(r'(?<=[.!?])\s+', (text or '').strip())
    parts = [p.strip() for p in parts if p.strip() and len(p.split()) >= 3]
    return parts[:max_n] if max_n else parts


def _to_bullet(sentence, max_words=15):
    s = ' '.join((sentence or '').split()).strip().rstrip('.').rstrip()
    if not s:
        return ''
    words = s.split()
    if len(words) > max_words:
        s = ' '.join(words[:max_words])
    return s[0].upper() + s[1:]


def _bullets_from(text, max_n=3, max_words=15):
    return [_to_bullet(s, max_words) for s in _sentences(text, max_n)][:max_n]


# ============================================================
# Per-slide drafters
# ============================================================

def _intro_bullets(session, content):
    bullets = _bullets_from(_text(content, 'introduction'), max_n=3, max_words=14)
    if len(bullets) < 3:
        fac = getattr(session, 'facility', None)
        fac_name = _tidy_name(getattr(fac, 'name', '')) if fac else ''
        if fac_name and not any(fac_name in b for b in bullets):
            bullets.append(_to_bullet(f"Attachment at {fac_name}", 14))
    return '\n'.join(bullets[:3])


_LOWER_WORDS = {'of', 'and', 'the', 'for', 'in', 'at', 'on', 'de'}


def _tidy_name(name):
    """'diaso health centre' -> 'Diaso Health Centre'. Mixed-case names are untouched."""
    name = ' '.join((name or '').split())
    if not name or name != name.lower():
        return name
    return ' '.join(
        w if (i > 0 and w in _LOWER_WORDS) else w[:1].upper() + w[1:]
        for i, w in enumerate(name.split(' '))
    )


def _region_label(region):
    r = re.sub(r'\s*region\s*$', '', (region or '').strip(), flags=re.IGNORECASE).strip()
    return f'{r} Region' if r else ''


def _short_list(text, n=3, lower=False):
    items, seen = [], set()
    for line in re.split(r'[\n;]+', text or ''):
        line = re.sub(r'^\s*[-*\u2022\d.)]+\s*', '', line).strip().rstrip('.')
        if not line or line.lower() in seen:
            continue
        seen.add(line.lower())
        if lower:
            line = ' '.join(w if (len(w) > 1 and w.isupper()) else w.lower() for w in line.split())
        items.append(line)
    items = items[:n]
    if not items:
        return ''
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def _facility_bullets(session, content):
    """3 bullets about the FACILITY: identity and place, departments, services."""
    fac = getattr(session, 'facility', None)
    bullets = []
    if fac:
        name = _tidy_name(getattr(fac, 'name', '') or '')
        ftype = (getattr(fac, 'facility_type', '') or '').strip().lower() or 'health facility'
        district = (getattr(fac, 'district', '') or '').strip()
        place = district or _region_label(getattr(fac, 'region', ''))
        if name:
            line = f"{name}: {ftype}" + (f" in {place}" if place else '')
            bullets.append(_to_bullet(line, 16))
        depts = _short_list(getattr(fac, 'departments_text', ''), 3)
        if depts:
            bullets.append(_to_bullet(f"Departments: {depts}", 16))
        services = _short_list(getattr(fac, 'services_offered_text', ''), 3, lower=True)
        if services:
            bullets.append(_to_bullet(f"Services: {services}", 16))
    if len(bullets) < 3:
        # Fill from the Facility Profile text itself (never from the student's observations).
        for s in _sentences(_text(content, 'facility_profile'), 6):
            if s.startswith(('Vision and Mission:', 'Organisational Structure:')):
                s = s.split(':', 1)[1].strip()
            b = _to_bullet(s, 14)
            if b and not any(b[:25].lower() == x[:25].lower() for x in bullets):
                bullets.append(b)
            if len(bullets) >= 3:
                break
    return '\n'.join(bullets[:3])


def _activity_bullets(session, content):
    activities = _text(content, 'activities_performed')
    lines = activities.splitlines()
    current_unit = ''
    bullets = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line[-1] not in '.!?' and len(line.split()) <= 8:
            current_unit = line
            continue
        text = line.rstrip('.')
        words = text.split()
        if len(words) > 10:
            text = ' '.join(words[:10])
        bullet = f"{current_unit}: {text}" if current_unit else text
        bullets.append(_to_bullet(bullet, 14))
        if len(bullets) >= 6:
            break
    return '\n'.join(bullets)


def _skills_bullets(session, content):
    skills = _text(content, 'skills_acquired')
    lines = [l.strip() for l in skills.splitlines() if l.strip()]
    bullets = []
    for line in lines[:5]:
        stripped = re.sub(
            r'^I (?:learnt how to|learned how to|was able to|gained the ability to|'
            r'developed the skill of)\s+',
            '', line, flags=re.IGNORECASE,
        ).strip().rstrip('.').rstrip()
        if stripped:
            bullets.append(_to_bullet(stripped[0].upper() + stripped[1:], 10))
    return '\n'.join(bullets[:5])


def _challenges_bullets(session, content):
    ch = _text(content, 'challenges')
    low = ch.lower()
    if 'no major challenge' in low or 'did not encounter' in low:
        return "No major challenges were recorded"
    bullets = _bullets_from(ch, max_n=3, max_words=14)
    return '\n'.join(bullets) or "No major challenges were recorded"


def _observation_recommendation_bullets(session, content):
    obs_bullets = _bullets_from(_text(content, 'observation'), max_n=2, max_words=14)
    rec_bullets = _bullets_from(_text(content, 'recommendations'), max_n=2, max_words=14)
    bullets = obs_bullets + rec_bullets
    while len(bullets) < 4:
        bullets.append("Further detail noted during the practicum")
    return '\n'.join(bullets[:4])


def _conclusion_bullets(session, content):
    bullets = _bullets_from(_text(content, 'conclusion'), max_n=3, max_words=14)
    while len(bullets) < 3:
        bullets.append("Overall, the practicum provided valuable professional experience")
    return '\n'.join(bullets[:3])


SLIDE_TITLES = (
    'Introduction',
    'Facility Profile',
    'Activities Performed',
    'Skills Acquired',
    'Challenges Faced',
    'Observation and Recommendation',
    'Conclusion',
)

_NOTES_SOURCE = {
    'Introduction': 'introduction',
    'Facility Profile': 'facility_profile',
    'Activities Performed': 'activities_performed',
    'Skills Acquired': 'skills_acquired',
    'Challenges Faced': 'challenges',
    'Observation and Recommendation': 'recommendations',
    'Conclusion': 'conclusion',
}


def _speaker_notes(session, content):
    lines = []
    for title in SLIDE_TITLES:
        src_key = _NOTES_SOURCE[title]
        sentences = _sentences(_text(content, src_key), 2)
        if not sentences:
            sentences = [f"This slide summarises the {title.lower()} of the practicum."]
        if len(sentences) == 1:
            sentences.append("The key points are presented on the slide.")
        body = ' '.join(sentences[:2])
        lines.append(f"{title}: {body}")
    return '\n'.join(lines)


DRAFTERS = {
    'pptx_intro_bullets': _intro_bullets,
    'pptx_facility_bullets': _facility_bullets,
    'pptx_activities_bullets': _activity_bullets,
    'pptx_skills_bullets': _skills_bullets,
    'pptx_challenges_bullets': _challenges_bullets,
    'pptx_observation_recommendation_bullets': _observation_recommendation_bullets,
    'pptx_conclusion_bullets': _conclusion_bullets,
    'pptx_speaker_notes': _speaker_notes,
}


def draft_local_pptx_section(session, key, content):
    """Draft one slide section locally. Never raises; returns '' only if key unknown."""
    fn = DRAFTERS.get(key)
    if fn is None:
        return ''
    try:
        return (fn(session, content) or '').strip()
    except Exception:
        logger.exception('local_pptx_drafter failed for %s', key)
        return ''


def draft_local_pptx_sections(session, content, keys=None):
    """Draft every slide (or just the given keys). Returns {key: text}."""
    keys = keys or list(DRAFTERS.keys())
    return {k: draft_local_pptx_section(session, k, content) for k in keys}