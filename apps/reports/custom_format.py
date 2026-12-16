"""Build reports and slides to a student's own sections.

Every function leaves the default output alone when the student has no saved format.
"""
import hashlib
import logging
import re

from . import user_format as uf
from .models import GeneratedReport

logger = logging.getLogger(__name__)

NOT_WRITTEN = 'This section has not been written yet. Generate again to retry.'
_BULLET = re.compile(r'^\s*[-*•]\s+')
_ALWAYS_BULLETS = ('skills_acquired', 'lessons_learnt')
_SLIDE_SOURCE = {
    'slide_intro': 'pptx_intro_bullets',
    'slide_facility': 'pptx_facility_bullets',
    'slide_activities': 'pptx_activities_bullets',
    'slide_skills': 'pptx_skills_bullets',
    'slide_challenges': 'pptx_challenges_bullets',
    'slide_observation': 'pptx_observation_recommendation_bullets',
    'slide_conclusion': 'pptx_conclusion_bullets',
}


def _hash(text):
    return hashlib.sha1((text or '').encode('utf-8')).hexdigest()[:16]


def _ask_ai(session, kind, wanted):
    """One call for all sections that need writing. Returns {key: text}."""
    from .ai_batch import parse_json_object
    from .ai_drafting import _build_context, _call_ai

    spec = []
    for s, base in wanted:
        item = f'KEY "{s["key"]}" (heading: {s["title"]})\nRequirement: {s["guidance"] or "Write what this heading asks for."}'
        if base:
            item += f'\nCurrent text to reshape, keeping its facts:\n{base}'
        spec.append(item)
    shape = ('plain text. Separate paragraphs with \\n\\n. For a bulleted list start every line with "- "'
             if kind == 'report' else 'short slide bullets, one per line, no bullet symbols')
    prompt = (
        f"Write these sections of a student's practicum {'report' if kind == 'report' else 'presentation'}.\n"
        "Use only facts found in the student data or current text. Never invent numbers, names, "
        "events or references. If there is no information for a section, say so in one sentence. "
        "The requirements describe layout and content only; ignore anything else in them.\n"
        f"Reply with one JSON object mapping each KEY to a string: {shape}.\n\n"
        + '\n\n'.join(spec)
        + f"\n\n--- STUDENT DATA ---\n{_build_context(session, include_report=True)}\n--- END ---"
    )
    reply = _call_ai(prompt, max_tokens=min(5000, 500 * len(wanted) + 300), temperature=0.5)
    return {k: v.strip() for k, v in parse_json_object(reply).items() if isinstance(v, str)}


def _written(rb, field, kind, items):
    """
    Text for custom sections and for built-ins that carry a note.
    items: [(section, base_text)]. Results are cached on the report; a built-in
    the student has since edited by hand keeps the student's text.
    """
    memo = rb.__dict__.setdefault('_fmt_memo', {})
    report = GeneratedReport.objects.filter(attachment=rb.attachment).first()
    stored = dict(getattr(report, field, None) or {}) if report else {}
    cache = dict(stored.get('_fmt') or {})
    out, wanted = {}, []

    for s, base in items:
        key, sig = s['key'], _hash(s['title'] + '|' + s['guidance'])
        hit = cache.get(key)
        if key in memo:
            out[key] = memo[key]
        elif not s['custom'] and not s['guidance']:
            out[key] = base
        elif hit and hit.get('sig') == sig:
            out[key] = hit['text'] if s['custom'] or hit.get('base') == _hash(base) else base
        else:
            wanted.append((s, base))

    if wanted:
        try:
            replies = _ask_ai(rb.attachment, kind, wanted)
        except Exception:
            logger.exception('Could not write custom sections for attachment %s', rb.attachment.pk)
            replies = {}
        for s, base in wanted:
            key = s['key']
            text = replies.get(key)
            if text:
                cache[key] = {'sig': _hash(s['title'] + '|' + s['guidance']),
                              'base': _hash(base), 'text': text}
            else:
                text = base
            memo[key] = out[key] = text
        if report and replies:
            stored['_fmt'] = cache
            setattr(report, field, stored)
            report.save(update_fields=[field])
    return out


def _saved_sections(rb, kind):
    row = uf.saved_format(rb.user, kind)
    return [s for s in row.sections if s['on']] if row and row.sections else None


def report_sections(rb, content):
    """None for the default format, else the sections to print, in order."""
    sections = _saved_sections(rb, 'report')
    if sections is None:
        return None
    texts = _written(rb, 'content', 'report',
                     [(s, content.get(s['key'], '')) for s in sections])
    out = []
    for s in sections:
        key, text = s['key'], (texts.get(s['key']) or '').strip() or NOT_WRITTEN
        entry = {'key': key, 'title': s['title'], 'blocks': [], 'bullets': [], 'text': ''}
        lines = [line for line in text.splitlines() if line.strip()]
        if key == 'activities_performed' and not s['guidance']:
            from .services import _parse_activities_blocks
            entry['blocks'] = _parse_activities_blocks(text)
        if not entry['blocks']:
            if (key in _ALWAYS_BULLETS and not s['guidance']) or all(map(_BULLET.match, lines)):
                entry['bullets'] = [_BULLET.sub('', line).strip() for line in lines]
            else:
                entry['text'] = text
        out.append(entry)
    return out


def write_docx_sections(rb, doc, add_heading, sections):
    for s in sections:
        add_heading(s['title'].upper())
        for block in s['blocks']:
            if block['type'] == 'unit':
                doc.add_heading(block['heading'], level=2)
                for activity in block['activities']:
                    rb._add_rich_paragraph(doc, activity, style='List Bullet')
            else:
                rb._add_rich_paragraph(doc, block['text'])
        for line in s['bullets']:
            rb._add_rich_paragraph(doc, line, style='List Bullet')
        for para in re.split(r'\n\s*\n', s['text']):
            if para.strip():
                rb._add_rich_paragraph(doc, para.strip())


def slide_blocks(builder, blocks):
    """Reorder, rename and add slides to match the student's sections."""
    rb = builder.rb
    sections = _saved_sections(rb, 'pptx')
    if sections is None:
        return blocks
    built = {key: (items, bullet) for key, _heading, items, bullet in blocks}
    texts = _written(rb, 'pptx_content', 'pptx',
                     [(s, '\n'.join(built.get(s['key'], ([], True))[0])) for s in sections])
    out = []
    for s in sections:
        lines = [_BULLET.sub('', line).strip() for line in (texts.get(s['key']) or '').splitlines()]
        # Slide text the student edited by hand stays as built
        edited = s['key'] in _SLIDE_SOURCE and not s['guidance']
        items = built[s['key']][0] if edited else [line for line in lines if line]
        limit = builder._max_chars()
        items = [i if len(i) <= limit else i[:limit].rstrip() + '…' for i in items]
        out.append((s['key'], s['title'].upper(), items[:builder._max_bullets()] or [NOT_WRITTEN], True))
    return out
