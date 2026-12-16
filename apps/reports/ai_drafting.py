"""
AI drafting with per-section local fallback and serialized calls.

v15 (Phase C — unique intros + bulleted lessons + short conclusions)
--------------------------------------------------------------------
* Introduction uses 6 rotating structural variants + seed jitter + a
  regeneration-ban block so EVERY user gets a distinct opening/sentence
  flow and every regeneration produces a fresh draft.
* Lessons Learnt is now a BULLET section (same layout as Skills Acquired).
* Conclusion is capped at 4 sentences / 40–55 words on 4 tight lines.

v16 (robust uniqueness + web-profiled facilities)
-------------------------------------------------
* Introductions come from intro_variety: a random plan per call, cross-user
  memory of recent openings, a similarity gate, a stock-phrase ban and a
  combinatorial local fallback.
* New 'facility_profile' AI section built from the FACILITY lines, which
  apps.facilities.profiler now fills from live web research.
* _build_context runs profiler.ensure_profiled(), builds the location
  without empty parts, and computes ATTACHMENT DURATION in code.

Phase 2 (multi-school)
----------------------
* _build_context adds a SCHOOL line (the student's own school).
* Prompts no longer say "COHY"; they point at the SCHOOL line instead.
* source_fingerprint includes the school for non-Yamfo schools only, so
  Yamfo's existing hashes (and saved drafts) stay valid.

Carried forward from v14:
* AI calls SERIALISED with delay (rate-limit safe).
* Per-section local fallback — no section is ever empty or raw log copy.
* Per-section temperature varies prose on regeneration.
* _section_status {key: 'ai'|'local'} for UI retry.
* retry_keys param → retry only selected sections.
"""

import concurrent.futures as cf
import hashlib
import json
import logging
import os
import random
import re
import time

from django.conf import settings

from . import local_drafter
from . import local_pptx_drafter
from . import ai_gateway
from . import intro_variety

from apps.core.school import is_yamfo, school_for_attachment, school_names

logger = logging.getLogger(__name__)

PROMPT_VERSION = 'v16'
DEFAULT_MAX_SECONDS = 120
DEFAULT_INTER_CALL_DELAY = 0.8


def _school_line(session):
    """The student's school name for the AI context ('' if it can't be found)."""
    try:
        names = school_names(school_for_attachment(session))
        return (names.get('formal') or names.get('name') or '').strip()
    except Exception:
        logger.exception('Could not resolve school name for AI context')
        return ''


# ============================================================
# Shared prompt fragments
# ============================================================

_COMMON_RULES = (
    "RULES (apply to every section):\n"
    "1. Write as the student, in the first person ('I'). Never say 'the student' "
    "or 'the intern' (the Abstract and the Facility Profile are the only exceptions).\n"
    "2. The daily logs, workshops and competency areas in the STUDENT DATA are the "
    "ONLY source of facts (for the Facility Profile the FACILITY lines also count). Never invent units, activities, workshops, dates, patient "
    "numbers, systems or people.\n"
    "3. NEVER copy log text. Rewrite every item into polished, official English. "
    "Every sentence and every bullet starts with a capital letter, 'I' is always a "
    "capital, grammar and punctuation are correct, and finished work is in the past "
    "tense.\n"
    "4. Field mapping: ACTIVITY feeds Activities Performed; SKILL feeds Skills Acquired "
    "and Lessons Learnt; CHALLENGE feeds Challenges; SOLUTION feeds Recommendations "
    "only (rephrase it, never copy it). Obstacles, delays, congestion, shortages, "
    "network problems and their solutions must NEVER appear in Activities Performed "
    "or Skills Acquired.\n"
    "5. Plain text only: no markdown, no asterisks, no '#', no angle brackets "
    "'< >', no square brackets '[ ]', no bullet symbols, no em dashes.\n"
    "6. Be concise and direct, like a good student report. No filler such as 'It is "
    "worth noting that'. No heading. No closing remark. No explanation of what you "
    "did.\n"
    "7. Use the SCHOOL name only for the school, and the FACILITY name only for the "
    "attachment site. Never interchange them.\n"
)

_STYLE_EXAMPLES_NOTE = (
    "The examples below show STYLE ONLY. Never reuse their facts.\n"
)


# ============================================================
# Introduction structural variants (hardened uniqueness)
# ============================================================

_INTRO_VARIANTS = [
    # 0 — start with self
    ("Write ONE paragraph of 80 to 130 words. OPEN with your name, level and "
     "department, for example 'I am Ama Mensah, a Level 100 Health Information "
     "Management student.' Then state the facility name and location, the period, "
     "the units you worked in, and the practical areas from your competency areas. "
     "End with one fresh sentence on the guidance and supervision you received "
     "from the staff, in your own words."),

    # 1 — start with facility
    ("Write ONE paragraph of 80 to 130 words. OPEN with the facility and its "
     "location, for example 'My attachment took place at Example Hospital, a "
     "district hospital in the Central Region.' Then introduce yourself (name, "
     "level, department), the period, the units you rotated through, and the "
     "practical areas from your competency areas. End with a sentence thanking the "
     "staff for their supervision."),

    # 2 — start with purpose
    ("Write ONE paragraph of 80 to 130 words. OPEN with the purpose of the "
     "attachment, for example 'The purpose of my practicum was to apply Health "
     "Information Management theory in a real clinical setting.' Then name "
     "yourself, the facility and location, the period, the units you worked in, "
     "and the practical areas from your competency areas. End with a sentence on "
     "the support you received from staff."),

    # 3 — start with period
    ("Write ONE paragraph of 80 to 130 words. OPEN with the period of the "
     "attachment, for example 'From January to February 2026, I completed my "
     "clinical attachment at Example Hospital.' Then introduce yourself, the "
     "facility location, the units you worked in, and the practical areas from "
     "your competency areas. End with a sentence acknowledging the staff's "
     "supervision."),

    # 4 — start with units
    ("Write ONE paragraph of 80 to 130 words. OPEN with the units you rotated "
     "through, for example 'During my practicum at Example Hospital, I rotated "
     "through the Records Unit, the OPD and the RCH Unit.' Then introduce "
     "yourself, the facility location, the period, and the practical areas from "
     "your competency areas. End with a sentence on the supervision received."),

    # 5 — start with a defining statement
    ("Write ONE paragraph of 80 to 130 words. OPEN with a one-sentence framing "
     "statement about the practicum as a bridge between classroom theory and "
     "hospital practice. Then introduce yourself (name, level, department), the "
     "facility and location, the period, the units you worked in, and the "
     "practical areas from your competency areas. End with a sentence on the "
     "support of the staff."),
]


def _pick_intro_variant(session, previous_intro=''):
    """Choose a structural variant; avoid repeating the previous opener."""
    if not previous_intro:
        return random.choice(_INTRO_VARIANTS)

    prev = previous_intro.strip().lower()
    head = prev[:120]

    skip = set()
    if head.startswith('i am ') or 'my name is' in prev[:80]:
        skip.add(0)
    if 'my attachment took place' in prev[:120] or 'attachment was at' in prev[:120]:
        skip.add(1)
    if 'the purpose of my practicum' in prev[:120] or 'purpose of this attachment' in prev[:120]:
        skip.add(2)
    if re.match(r'^(from|between)\s+\w+\s+(to|and)\s', prev):
        skip.add(3)
    if 'i rotated through' in prev[:120] or 'rotated through the' in prev[:120]:
        skip.add(4)

    candidates = [v for i, v in enumerate(_INTRO_VARIANTS) if i not in skip] or list(_INTRO_VARIANTS)
    return random.choice(candidates)


def _intro_uniqueness_block(previous_intro=''):
    """Force different sampling + ban repeated openings/sentences."""
    parts = []
    parts.append(f"[uniqueness-seed: {random.randint(10000, 99999)}]")

    if previous_intro:
        words = previous_intro.split()
        if len(words) >= 6:
            opening = ' '.join(words[:6])
            prev_sentences = [
                s.strip()[:70] for s in re.split(r'[.!?]', previous_intro)
                if len(s.strip()) > 15
            ][:3]
            block = (
                f"REGENERATION - CRITICAL: The previous draft of this section "
                f"began with '{opening}'. Your new draft MUST start with a "
                f"COMPLETELY DIFFERENT opening phrase and use different sentence "
                f"structure. Do NOT reuse any of these sentences: "
                f"{' | '.join(prev_sentences) if prev_sentences else '(none)'}"
            )
            parts.append(block)

    parts.append(
        "SENTENCE VARIETY: deliberately vary sentence length (short and long). "
        "Avoid starting more than one sentence with the same word. Do NOT use "
        "stock phrases such as 'In this regard', 'Furthermore', 'Moreover', "
        "'It is worth noting that', 'Through this experience', "
        "'In the context of this attachment'."
    )
    return '\n'.join(parts)


# ============================================================
# Section prompts
# ============================================================

DRAFT_SECTIONS = [
    # introduction — instruction is REPLACED at call time with a variant.
    # The value here is a fallback if _pick_intro_variant is bypassed.
    ('introduction', 'Introduction', _INTRO_VARIANTS[0]),

    ('facility_profile', 'Facility Profile',
     "Write the Facility Profile in the THIRD person (this section describes the "
     "facility, so do not use 'I'). Use ONLY the FACILITY lines in the STUDENT DATA "
     "(name, type, ownership, location, background, vision and mission, structure, "
     "departments, services). Write 2 to 4 short paragraphs:\n"
     "  (1) what the facility is: its type, ownership if given, and where it is;\n"
     "  (2) its history and background;\n"
     "  (3) the departments it runs and the services it offers, as flowing prose "
     "(no bullets, no lists);\n"
     "  (4) ONLY if FACILITY VISION AND MISSION is present, a paragraph starting "
     "'Vision and Mission:'; ONLY if FACILITY STRUCTURE is present, a paragraph "
     "starting 'Organisational Structure:'.\n"
     "If a fact is missing, leave it out. Never invent a date, founder, number, "
     "department or service. Rewrite in your own words and vary your sentence "
     "openings."),

    ('activities_performed', 'Activities Performed',
     "Write the activities as BULLET LINES grouped under plain UNIT HEADINGS, "
     "exactly in this layout (the renderer adds the bullets):\n\n"
     "Records Unit\n"
     "Registered new patients by capturing their personal details in LHIMS.\n"
     "Booked and rescheduled patient appointments using the scheduling module.\n\n"
     "Reproductive and Child Health (RCH) Unit\n"
     "Registered infants younger than three months under their mother's insurance.\n\n"
     "START RULE: begin immediately with the first unit heading. No opening "
     "paragraph, no introduction. A unit heading is a short line with no full stop. "
     "Never wrap a unit name in < > or [ ].\n"
     "Use ONE heading per unit that appears in the logs (merge spellings of the same "
     "unit, for example 'RCH' and 'Reproductive and Child Health').\n"
     "Every activity line is ONE clear sentence of 10 to 25 words that starts with a "
     "past-tense action verb (Registered, Booked, Captured, Updated, Verified, "
     "Printed, Recorded, Prepared, Calculated). Write one line per distinct logged "
     "activity; you may split one rich log into at most two lines. Where useful add "
     "brief professional context that is true to the log (the system used such as "
     "LHIMS, or the data-quality check applied). Do NOT invent extra activities to "
     "reach a length."),

    ('skills_acquired', 'Skills Acquired',
     "Write 4 to 8 bullet lines, one skill per line. Each line is ONE sentence of "
     "8 to 22 words that starts with 'I learnt how to', 'I was able to', 'I gained "
     "the ability to' or 'I developed the skill of' (vary the openers) and names the "
     "skill together with the activity it came from. Follow the same order as the "
     "Activities Performed section. Every skill must trace back to an activity in the "
     "logs. No introduction, no obstacles.\n"
     + _STYLE_EXAMPLES_NOTE +
     "Style examples: 'I learnt how to use LHIMS to register patients.' / "
     "'I was able to book and reschedule patient appointments.' / "
     "'I learnt how to register newborn babies using their mother's insurance.'"),

    ('workshops', 'Workshops',
     "Write one short paragraph for each workshop, tutorial, meeting or training "
     "session in the data. Each paragraph: state the date and the clean topic in one "
     "sentence ('On 4th November 2026, I attended a tutorial on the use of protective "
     "equipment.'), then add one or two sentences explaining in clear English what "
     "such a session covers and how it supported your practicum work. Keep it general "
     "and truthful; do not invent speakers, numbers or details. Never repeat words "
     "such as 'tutorial on Tutorial on'.\n"
     "If NO workshop was recorded, write one short paragraph saying that no formal "
     "workshop was attended and that you received practical guidance from the staff "
     "while working."),

    # ── Lessons Learnt is now BULLETS ──────────────────────
    ('lessons_learnt', 'Lessons Learnt',
     "Write 4 to 6 BULLET LINES, one lesson per line. Each bullet is ONE sentence "
     "of 10 to 22 words that starts with 'I learnt that', 'I realised that', "
     "'I understood that' or 'I came to appreciate that' (vary the openers). "
     "Each bullet must CONNECT a real activity or skill from the logs to a "
     "Health Information Management principle such as accurate data capture at "
     "registration, patient confidentiality, record integrity, the value of "
     "electronic health information systems, or how classroom theory applies in "
     "the hospital. Do NOT restate activities or skills - state what you gained "
     "from them. Every bullet must trace back to a real event in the logs.\n"
     "Output ONLY the bullet lines, ONE per line, no bullet symbols, no numbering, "
     "no introduction, no closing sentence, no obstacles.\n"
     + _STYLE_EXAMPLES_NOTE +
     "Style examples: 'I learnt that accurate patient data capture at registration "
     "directly protects the integrity of the hospital's health records.' / "
     "'I came to appreciate that patient confidentiality is a duty every health "
     "information officer carries into every task.'"),

    ('observation', 'Observations',
     "Write 1 or 2 short paragraphs (80 to 140 words in total) describing HOW the "
     "facility works: its record systems, the use of electronic and manual records, "
     "staff support, data quality and coordination between units. Base it on the logs "
     "and competency areas; general Health Information Management observations are "
     "allowed but do not invent facility-specific facts. Do NOT describe problems "
     "or obstacles here; those belong to Challenges."),

    ('challenges', 'Challenges',
     "Write 2 to 4 short paragraphs (70 to 150 words in total), one paragraph per "
     "challenge, each 1 or 2 sentences in the first person, describing what happened "
     "and how it affected your work. Use ONLY the CHALLENGE entries in the logs, "
     "rewritten in polished English. If the logs contain no challenge, write one "
     "short paragraph saying you met no major challenge. Do not invent challenges. "
     "No activities and no solutions here."),

    ('recommendations', 'Recommendations',
     "Write 1 or 2 short paragraphs (80 to 150 words in total). The first paragraph "
     "gives recommendations to the facility, the second (if needed) gives "
     "recommendations to the College or to future students. Base every "
     "recommendation on a challenge or observation in this report and say what "
     "should be done and why. Rephrase any SOLUTION entries; never copy them. Write "
     "professionally ('I recommend that the hospital ...'). No labels, no bullets.\n"
     + _STYLE_EXAMPLES_NOTE +
     "Style example: 'I recommend that the hospital continue to provide reliable "
     "internet connectivity and enough computers for the Health Information "
     "Department.'"),

    # ── Conclusion is hard-capped at 4 short sentences ─
    ('conclusion', 'Conclusion',
     "Write EXACTLY 4 SHORT SENTENCES on FOUR lines (total 40 to 55 words, never "
     "more than 4 lines). The four sentences must:\n"
     "  (1) summarise the experience and the facility,\n"
     "  (2) name the main skills you gained,\n"
     "  (3) state how the practicum prepared you for professional practice,\n"
     "  (4) thank the staff of the facility for their guidance.\n"
     "Each line is one complete, grammatically correct, first-person English "
     "sentence. Do NOT write a flowing paragraph. Do NOT merge two points into one "
     "sentence. Do NOT add a fifth sentence. Do NOT use filler.\n"
     + _STYLE_EXAMPLES_NOTE +
     "Style example line 1: 'I completed my practicum at Example Hospital over a "
     "period of eight weeks.'"),

    ('abstract', 'Abstract',
     "Write ONE academic paragraph of 90 to 130 words in the THIRD person "
     "('The student ...'). Cover the purpose, facility, units, main skills and the "
     "overall outcome, and name at least two competency areas. Do not copy logs."),

    ('acknowledgments', 'Acknowledgments',
     "Write 1 or 2 short formal paragraphs in the first person thanking the "
     "facility, the clinical supervisor (only if one is named in the data), the staff "
     "of the units you worked in, and the school named on the SCHOOL line. "
     "Keep it sincere and brief."),
]


# ── lessons_learnt moved into _BULLET_KEYS ───────────────
# (conclusion is still listed in _PROSE_KEYS so its fallback never becomes
#  a no-op — the dedicated branch in finalize_section() runs FIRST though.)
_PROSE_KEYS = frozenset({
    'introduction', 'workshops', 'observation', 'observations',
    'challenges', 'recommendations', 'conclusion', 'abstract', 'acknowledgments',
    'facility_profile',
})
_BULLET_KEYS = frozenset({'skills_acquired', 'lessons_learnt'})

_SECTION_MAX_TOKENS = {
    'activities_performed': 1100,
    'skills_acquired': 600,
    'lessons_learnt': 400,
    'abstract': 400,
    'conclusion': 300,
    'introduction': 500,
    'facility_profile': 800,
}
_DEFAULT_MAX_TOKENS = 700

# Prose sections that get a light random style directive on every call.
_VARIETY_KEYS = frozenset({'observation', 'recommendations', 'acknowledgments'})

_SECTION_FLOORS = {
    'introduction': 60,
    'facility_profile': 30,
    'activities_performed': 40,
    'skills_acquired': 40,
    'workshops': 25,
    'lessons_learnt': 40,
    'observation': 50,
    'challenges': 25,
    'recommendations': 50,
    'conclusion': 30,
    'abstract': 60,
    'acknowledgments': 40,
}

_SECTION_TEMPERATURE = {
    'introduction':         0.88,
    'facility_profile':     0.70,
    'activities_performed': 0.50,
    'skills_acquired':      0.60,
    'workshops':            0.50,
    'lessons_learnt':       0.75,
    'observation':          0.75,
    'challenges':           0.60,
    'recommendations':      0.70,
    'conclusion':           0.85,
    'abstract':             0.70,
    'acknowledgments':      0.60,
}
_DEFAULT_TEMPERATURE = 0.65

_BUDGET_DISTRIBUTION = {
    'acknowledgments':       0.030,
    'introduction':          0.065,
    'facility_profile':      0.080,
    'activities_performed':  0.150,
    'skills_acquired':       0.090,
    'workshops':             0.030,
    'lessons_learnt':        0.070,
    'observation':           0.080,
    'challenges':            0.075,
    'recommendations':       0.075,
    'conclusion':            0.035,
}


# ============================================================
# Presentation drafting
# ============================================================

PPTX_SLIDE_TITLES = (
    'Introduction', 'Facility Profile', 'Activities Performed',
    'Skills Acquired', 'Challenges Faced',
    'Observation and Recommendation', 'Conclusion',
)

_PPTX_RULES = (
    "RULES:\n"
    "1. Every line is one standalone bullet. Output ONE bullet per line with no "
    "bullet symbols, numbers, markdown or headings.\n"
    "2. Word limits are absolute.\n"
    "3. Refine, never copy: write clean, properly capitalised presentation English "
    "(first letter of every bullet capital, 'I' capital).\n"
    "4. Use the PAST tense for things already done ('Completed', 'Registered', "
    "'Worked'). Never write 'I complete' or 'I rotate'.\n"
    "5. Do not use dashes as separators. Use a colon or rephrase.\n"
    "6. Use ONLY facts from the STUDENT DATA. Do not invent units, workshops or "
    "activities. Name each unit once (merge 'RCH' and 'Reproductive and Child "
    "Health').\n"
    "7. Do not put obstacles, delays or their solutions on the Activities or Skills "
    "slides.\n"
)

PPTX_DRAFT_SECTIONS = [
    ('pptx_intro_bullets', 'Slide: Introduction',
     "Write 3 bullets, each 12 words or fewer, in the first person and past tense: "
     "the purpose of the attachment, the facility name and location, and the units "
     "worked in.\n"
     "Style example: 'Completed a one month attachment at Example Hospital'"),
    ('pptx_facility_bullets', 'Slide: Facility Profile',
     "Write 3 bullets, each 12 words or fewer, describing the FACILITY (not the "
     "student). Bullet 1: type and location. Bullet 2: the main departments or "
     "units (FACILITY DEPARTMENTS). Bullet 3: the main services (FACILITY SERVICES). "
     "If a list is missing, use the FACILITY background, structure or vision instead. "
     "Use only the FACILITY facts in the data. Do not use 'I'."),
    ('pptx_activities_bullets', 'Slide: Activities Performed',
     "Write 4 to 6 bullets, each 10 words or fewer, in the form 'Unit: key "
     "activity' using ONLY the ACTIVITY entries of the logs.\n"
     "Style example: 'Records: registered new patients in LHIMS'"),
    ('pptx_skills_bullets', 'Slide: Skills Acquired',
     "Write 4 or 5 bullets, each 8 words or fewer, naming skills gained from the "
     "logged activities.\n"
     "Style example: 'Patient registration using LHIMS'"),
    ('pptx_challenges_bullets', 'Slide: Challenges Faced',
     "Write 1 to 3 bullets, each 12 words or fewer, one per distinct CHALLENGE in "
     "the logs, in clean English. If the logs record no challenge, write one bullet: "
     "'No major challenges were recorded'. Challenges only: no activities and no "
     "solutions."),
    ('pptx_observation_recommendation_bullets', 'Slide: Observation and Recommendation',
     "Write exactly 4 bullets, each 14 words or fewer. The first 2 are observations "
     "about workflows, staff support or record systems (from the OBSERVATION text). "
     "The last 2 are actionable recommendations for the facility or the College "
     "(from the RECOMMENDATIONS text)."),
    ('pptx_conclusion_bullets', 'Slide: Conclusion',
     "Write 3 bullets, each 12 words or fewer, in the first person and past tense: "
     "the overall experience, the key skills or lesson gained, and readiness for "
     "professional practice."),
    ('pptx_speaker_notes', 'Speaker Notes for All Slides',
     "Write 2 short sentences of speaker notes (what the presenter says aloud) for "
     "each of these 7 slides, using EXACTLY these slide names, one slide per line, "
     "in this order: " + ', '.join(PPTX_SLIDE_TITLES) + ".\n"
     "Format of each line: 'Slide Name: sentence one. sentence two.'\n"
     "Exactly 7 lines. No bullets, no markdown."),
]

_PPTX_MAX_BULLETS = {
    'pptx_intro_bullets': 3,
    'pptx_facility_bullets': 3,
    'pptx_activities_bullets': 6,
    'pptx_skills_bullets': 5,
    'pptx_challenges_bullets': 3,
    'pptx_observation_recommendation_bullets': 4,
    'pptx_conclusion_bullets': 3,
}


# ============================================================
# Quality enforcement constants
# ============================================================

_VERBATIM_NGRAM_SIZE = 7

_QUALITY_STOPWORDS = frozenset({
    'a', 'an', 'the', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'by', 'as',
    'is', 'was', 'were', 'be', 'been', 'being', 'have', 'has', 'had', 'do', 'does', 'did',
    'i', 'me', 'my', 'we', 'our', 'this', 'that', 'these', 'those', 'from', 'into', 'within',
    'also', 'other', 'some', 'various', 'including', 'included', 'such', 'it', 'its',
    'but', 'so', 'if', 'when', 'while', 'than', 'then', 'there', 'their', 'they', 'them',
    'he', 'she', 'his', 'her', 'him', 'you', 'your', 'will', 'would', 'can', 'could',
    'should', 'may', 'might', 'must', 'not', 'no', 'yes', 'very', 'just', 'only',
})

_PLACEHOLDER_TOKENS = (
    '[insert', '[your name', '[facility name', '[date]', '[name]',
    'lorem ipsum', '<insert', 'todo:', 'placeholder:', 'xxxx', 'tbd',
)

_OBSTACLE_MARKERS = (
    'challeng', 'difficult', 'struggl', 'obstacle', 'barrier',
    'hinder', 'disrupt', 'delay', 'congest', 'overcrowd', 'shortage',
    'lack of', 'insufficient', 'bottleneck', 'downtime', 'slowdown',
    'high patient volume', 'heavy patient volume',
    'extended working hours', 'extended hours', 'long hours',
    'cope with', 'manage high', 'manage heavy', 'manage large',
    'despite the', 'in spite of', 'under pressure',
    'forced to', 'had to contend',
)

_SOLUTION_MARKERS = (
    'recommend', 'solution', 'should extend', 'should be extended',
    'mitigate', 'streamlin', 'enhance the workflow',
)

_FILLER_PATTERNS = [
    re.compile(r'It is worth noting that\s+', re.IGNORECASE),
    re.compile(r'It can be observed that\s+', re.IGNORECASE),
    re.compile(r'It is important to note that\s+', re.IGNORECASE),
    re.compile(r'It should be noted that\s+', re.IGNORECASE),
    re.compile(r'Through this experience,?\s+', re.IGNORECASE),
    re.compile(r'In the context of this attachment,?\s+', re.IGNORECASE),
    re.compile(r'As a matter of fact,?\s+', re.IGNORECASE),
]

_DUP_PHRASE_RE = re.compile(
    r'\b(tutorial on|workshop on|meeting on|training on|session on)\s+\1\b',
    re.IGNORECASE,
)
_SPACE_BEFORE_PUNCT_RE = re.compile(r'\s+([.,;:!?])')
_LOWER_I_RE = re.compile(r'\bi\b')


# ============================================================
# Text polish helpers
# ============================================================

def _polish_english(text):
    return local_drafter._polish_english(text)


def _strip_filler(text):
    if not text:
        return text
    for pat in _FILLER_PATTERNS:
        text = pat.sub('', text)
    text = re.sub(r'  +', ' ', text)
    return _polish_english(text)


def _clean_unit_heading(heading):
    return local_drafter._canonical_unit_label(heading)


def _ensure_period(line):
    return local_drafter._ensure_period(line)


def _capitalise_first(line):
    return local_drafter._capitalise_first(line)


def _to_base_verb(word):
    return local_drafter._base_verb(word)


def _is_past_verb(word):
    return local_drafter._is_past_verb(word)


def _convert_following_verbs(text):
    return local_drafter._convert_following_verbs(text)


def fallback_activity_line(raw):
    return local_drafter._to_past_start(raw)


def fallback_skill_line(raw):
    return _fallback_skill_line_impl(raw)


def _fallback_skill_line_impl(raw):
    text = ' '.join((raw or '').split()).strip().rstrip('.')
    if not text:
        return ''
    text = re.sub(r'^(?:i\s+(?:was able to|learnt how to|learned how to)\s+)', '', text, flags=re.IGNORECASE)
    text = re.sub(r'^(?:i\s+)', '', text, flags=re.IGNORECASE)
    first, _, rest = text.partition(' ')
    if local_drafter._is_past_verb(first.lower()):
        base = local_drafter._base_verb(first.lower())
        rest = local_drafter._convert_following_verbs(rest)
        return _ensure_period(f"I learnt how to {base} {rest}".strip())
    return _ensure_period(f"I learnt about {text[0].lower() + text[1:]}")


def fallback_lessons_bullets(skill_lines, comp_areas=None):
    """
    Produce bullet-format lessons from the skill lines and competency areas.
    Each bullet connects one skill to a Health Information Management principle.
    """
    bullets = []
    seen = set()

    for line in skill_lines or []:
        m = re.match(r'^I learnt (?:how to|to)\s+(.*?)\.?$', (line or '').strip(), re.IGNORECASE)
        if not m or not m.group(1):
            continue
        skill = m.group(1).strip()
        key = skill.lower()[:40]
        if key in seen:
            continue
        seen.add(key)
        bullet = _ensure_period(
            f"I learnt that {skill} is important for accurate patient records"
        )
        bullets.append(bullet)
        if len(bullets) >= 3:
            break

    if comp_areas:
        for area in comp_areas[:2]:
            area_clean = ' '.join((area or '').split()).strip().rstrip('.')
            if not area_clean:
                continue
            key = area_clean.lower()[:40]
            if key in seen:
                continue
            seen.add(key)
            bullets.append(_ensure_period(
                f"I came to appreciate that {area_clean[0].lower() + area_clean[1:]} "
                f"is central to quality health information management"
            ))
            if len(bullets) >= 5:
                break

    if not bullets:
        bullets = [
            "I learnt that accurate patient data capture at registration protects the "
            "integrity of the hospital's health records.",
            "I came to appreciate that patient confidentiality is a duty every health "
            "information officer carries into every task.",
            "I understood that electronic health information systems improve continuity "
            "of care when used correctly.",
            "I realised that classroom theory becomes practical only through supervised "
            "hands-on hospital work.",
        ]
    return '\n'.join(bullets[:6])


# Kept for backward compatibility
def fallback_lessons_text(skill_lines):
    return fallback_lessons_bullets(skill_lines).replace('\n', ' ')


# ---------------- unit canonicalisation ----------------

def canonical_unit_key(name):
    return local_drafter._canonical_unit_key(name)


def canonical_unit_label(name):
    return local_drafter._canonical_unit_label(name)


# ============================================================
# Structure normalisers
# ============================================================

_UNICODE_FIXES = {
    '\u2011': '-', '\u2010': '-', '\u00a0': ' ', '\u200b': '', '\ufeff': '',
}


def _normalize_unicode(text):
    for bad, good in _UNICODE_FIXES.items():
        text = text.replace(bad, good)
    return text


_KNOWN_HTML_TAG_RE = re.compile(
    r'</?(?:b|i|u|p|br|div|span|strong|em|ul|ol|li|h[1-6])\b[^>]*>', re.IGNORECASE)


def _looks_like_activity_line(line):
    words = (line or '').split()
    if not words:
        return False
    first = re.sub(r'[^A-Za-z]', '', words[0]).lower()
    return first == 'i' or _is_past_verb(first)


def _normalize_activities(text, fallback_unit=''):
    lines = [l.strip() for l in (text or '').splitlines() if l.strip()]
    blocks = []
    cur_head, cur = None, []

    for line in lines:
        words = len(line.split())
        is_heading = (
            line[-1] not in '.!?'
            and words <= 8
            and len(line) < 80
            and not _looks_like_activity_line(line)
        )
        if is_heading:
            if cur_head is not None or cur:
                blocks.append((cur_head, cur))
            cur_head, cur = canonical_unit_label(line), []
        else:
            cur.append(_ensure_period(_capitalise_first(line)))
    if cur_head is not None or cur:
        blocks.append((cur_head, cur))

    out_blocks, seen_heads = [], {}
    for head, bullets in blocks:
        if not bullets:
            continue
        head = head or canonical_unit_label(fallback_unit) or 'Other Activities'
        key = canonical_unit_key(head)
        if key in seen_heads:
            seen_heads[key][1].extend(bullets)
            continue
        entry = [head, list(bullets)]
        seen_heads[key] = entry
        out_blocks.append(entry)

    rendered = []
    for head, bullets in out_blocks:
        uniq, seen = [], set()
        for b in bullets:
            k = b.lower()
            if k not in seen:
                seen.add(k)
                uniq.append(b)
        rendered.append('\n'.join([head] + uniq))
    return '\n\n'.join(rendered)


def _normalize_bullets(text):
    lines, seen = [], set()
    for raw in (text or '').splitlines():
        line = _ensure_period(_capitalise_first(raw.strip()))
        if len(line) < 4:
            continue
        k = line.lower()
        if k in seen:
            continue
        seen.add(k)
        lines.append(line)
    return '\n'.join(lines)


def _normalize_prose(text):
    paras = [p.strip() for p in re.split(r'\n\s*\n', text or '') if p.strip()]
    if len(paras) == 1 and '\n' in paras[0]:
        lines = [l.strip() for l in paras[0].splitlines() if l.strip()]
        if all(l[-1] in '.!?"\u201d' for l in lines):
            paras = lines
        else:
            paras = [' '.join(lines)]
    paras = [' '.join(p.split()) for p in paras]
    return '\n\n'.join(paras)


def _strip_obstacle_content(text, section_key):
    if section_key not in ('activities_performed', 'skills_acquired', 'lessons_learnt'):
        return text, []
    if not text:
        return text, []

    removed, kept = [], []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            kept.append(line)
            continue
        lowered = stripped.lower()
        hit = None
        for marker in _OBSTACLE_MARKERS:
            if marker in lowered:
                hit = ('obstacle', marker)
                break
        if not hit:
            for marker in _SOLUTION_MARKERS:
                if marker in lowered:
                    hit = ('solution', marker)
                    break
        if hit:
            removed.append((hit[0], stripped[:100]))
            continue
        kept.append(line)
    return '\n'.join(kept), removed


def _clean_draft_text(text, section_title=''):
    if not text:
        return ''
    text = _normalize_unicode(text)
    text = re.sub(r'^[ \t]*#+[ \t]*.*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'__(.+?)__', r'\1', text)
    text = re.sub(r'(?<!\w)\*(?!\s)([^*\n]+?)\*(?!\w)', r'\1', text)
    text = re.sub(r'^[ \t]*[<\[][ \t]*([^<>\[\]\n]+?)[ \t]*[>\]][ \t]*:?[ \t]*$',
                  r'\1', text, flags=re.MULTILINE)
    text = _KNOWN_HTML_TAG_RE.sub('', text)
    text = re.sub(r'^[ \t]*[<>]+[ \t]*|[ \t]*[<>]+[ \t]*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'^\s*[*\-\u2022\u00b7]\s+', '', text, flags=re.MULTILINE)
    text = re.sub(r'^\s*\d+[\.\)]\s+', '', text, flags=re.MULTILINE)
    if section_title:
        text = re.sub(
            r'^\s*' + re.escape(section_title) + r'\s*:?\s*\n+', '', text,
            count=1, flags=re.IGNORECASE)
    text = re.sub(r'\s+[\u2013\u2014]\s+', ', ', text)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = _strip_filler(text)
    return text.strip()


def finalize_section(key, text, fallback_unit='', section_title=''):
    text = _clean_draft_text(text or '', section_title)
    text, _removed = _strip_obstacle_content(text, key)
    if not text.strip():
        return ''
    if key == 'activities_performed':
        return _normalize_activities(text, fallback_unit)
    if key in _BULLET_KEYS:
        return _normalize_bullets(text)
    # ── PATCH B: conclusion must stay as ≤4 tight lines (single newlines),
    #    never converted to blank-line-separated paragraphs.
    if key == 'conclusion':
        lines = [
            _ensure_period(_capitalise_first(l.strip()))
            for l in text.splitlines()
            if l.strip()
        ]
        return '\n'.join(lines[:4])
    if key in _PROSE_KEYS:
        return _normalize_prose(text)
    return text.strip()


# ============================================================
# AI client
# ============================================================

def _ai_setting(name, default=None):
    value = getattr(settings, name, None)
    return value or os.environ.get(name) or default


def _ai_provider():
    explicit = str(_ai_setting('REPORT_AI_PROVIDER') or '').lower().strip()
    if explicit:
        return explicit
    if _ai_setting('ANTHROPIC_API_KEY'):
        return 'anthropic'
    if _ai_setting('OPENAI_API_KEY'):
        return 'openai'
    if _ai_setting('GEMINI_API_KEY') or _ai_setting('GOOGLE_API_KEY'):
        return 'gemini'
    return ''


def _ai_configured():
    return bool(_ai_setting('REPORT_AI_CALLABLE') or _ai_provider()
                or ai_gateway.configured())


def _http_json(url, headers, payload, timeout):
    import requests
    last = None
    for attempt in range(2):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except Exception as exc:
            last = exc
            logger.warning('AI HTTP error (attempt %d): %s', attempt + 1, exc)
            time.sleep(1.5)
            continue
        if resp.status_code in (429, 500, 502, 503, 529) and attempt == 0:
            logger.warning('AI HTTP %s — retrying once after 5s', resp.status_code)
            time.sleep(5.0)
            continue
        if resp.status_code >= 400:
            logger.error('AI HTTP %s: %s', resp.status_code, resp.text[:300])
            return None
        try:
            return resp.json()
        except Exception:
            logger.error('AI returned non-JSON body')
            return None
    if last:
        logger.error('AI call failed after retry: %s', last)
    return None


def _call_ai(prompt, max_tokens=None, temperature=None):
    max_tokens = max_tokens or _DEFAULT_MAX_TOKENS
    if temperature is None:
        temperature = _DEFAULT_TEMPERATURE
    timeout = float(_ai_setting('REPORT_AI_CALL_TIMEOUT', 60))

    if ai_gateway.configured():
        reply = ai_gateway.chat(prompt, max_tokens=max_tokens, temperature=temperature)
        if reply:
            return reply

    dotted = _ai_setting('REPORT_AI_CALLABLE')
    if dotted:
        try:
            from django.utils.module_loading import import_string
            fn = import_string(dotted)
            try:
                result = fn(prompt, max_tokens=max_tokens, temperature=temperature)
            except TypeError:
                try:
                    result = fn(prompt, max_tokens=max_tokens)
                except TypeError:
                    result = fn(prompt)
            return (result or '').strip() or None
        except Exception:
            logger.exception('REPORT_AI_CALLABLE %s failed', dotted)
            return None

    provider = _ai_provider()
    model = _ai_setting('REPORT_AI_MODEL')

    try:
        if provider == 'anthropic':
            data = _http_json(
                'https://api.anthropic.com/v1/messages',
                {
                    'x-api-key': _ai_setting('ANTHROPIC_API_KEY'),
                    'anthropic-version': '2023-06-01',
                    'content-type': 'application/json',
                },
                {
                    'model': model or 'claude-sonnet-4-6',
                    'max_tokens': max_tokens,
                    'temperature': temperature,
                    'messages': [{'role': 'user', 'content': prompt}],
                },
                timeout,
            )
            if not data:
                return None
            text = ''.join(b.get('text', '') for b in data.get('content', [])
                           if b.get('type') == 'text')
            return text.strip() or None

        if provider == 'openai':
            data = _http_json(
                'https://api.openai.com/v1/chat/completions',
                {
                    'Authorization': f"Bearer {_ai_setting('OPENAI_API_KEY')}",
                    'Content-Type': 'application/json',
                },
                {
                    'model': model or 'gpt-4o-mini',
                    'max_tokens': max_tokens,
                    'temperature': temperature,
                    'messages': [{'role': 'user', 'content': prompt}],
                },
                timeout,
            )
            if not data:
                return None
            return (data['choices'][0]['message']['content'] or '').strip() or None

        if provider == 'gemini':
            key = _ai_setting('GEMINI_API_KEY') or _ai_setting('GOOGLE_API_KEY')
            gem_model = model or 'gemini-2.0-flash'
            data = _http_json(
                f'https://generativelanguage.googleapis.com/v1beta/models/{gem_model}:generateContent?key={key}',
                {'Content-Type': 'application/json'},
                {
                    'contents': [{'parts': [{'text': prompt}]}],
                    'generationConfig': {'temperature': temperature, 'maxOutputTokens': max_tokens},
                },
                timeout,
            )
            if not data:
                return None
            parts = data['candidates'][0]['content']['parts']
            return ''.join(p.get('text', '') for p in parts).strip() or None
    except Exception:
        logger.exception('AI call failed (provider=%s)', provider)
        return None

    logger.error('No AI provider configured (set REPORT_AI_CALLABLE or an API key)')
    return None


# ============================================================
# Student-data context
# ============================================================

def _clean_workshop_topic(text):
    t = ' '.join((text or '').split())
    t = re.sub(r'^(?:on\s+)+', '', t, flags=re.IGNORECASE)
    t = re.sub(r'\b(\w+(?:\s+\w+){0,2}?\s+on)\s+\1\b', r'\1', t, flags=re.IGNORECASE)
    return t.strip()


def _fmt_date(value):
    return local_drafter._fmt_date(value)


def _session_units(session):
    return local_drafter._units(session)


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


def _location_text(facility):
    """'Town, District, Region, Ghana' with no empty or doubled parts."""
    if facility is None:
        return 'Ghana'
    region = (getattr(facility, 'region', '') or '').strip()
    region = re.sub(r'\s*region\s*$', '', region, flags=re.IGNORECASE).strip()
    parts = [
        (getattr(facility, 'town', '') or '').strip(),
        (getattr(facility, 'district', '') or '').strip(),
        f'{region} Region' if region else '',
    ]
    seen, out = set(), []
    for p in parts:
        if p and p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return ', '.join(out + ['Ghana'])


def _intro_facts(session):
    """Facts for the combinatorial local introduction."""
    user = getattr(session, 'user', None)
    facility = getattr(session, 'facility', None)
    name = dept = level = ''
    if user is not None:
        name = (user.get_full_name() or user.username) if hasattr(user, 'get_full_name') else str(user)
        try:
            dept = user.get_department_display()
        except Exception:
            dept = getattr(user, 'department', '') or ''
        level = str(getattr(user, 'level', '') or '').strip()
        if level and not level.lower().startswith('level'):
            level = f'Level {level}'
    try:
        competencies = list(session.competencies.values_list('text', flat=True))[:3]
    except Exception:
        competencies = []
    return {
        'name': name, 'level': level, 'dept': dept,
        'facility': _tidy_name(getattr(facility, 'name', '')) if facility is not None else '',
        'location': _location_text(facility) if facility is not None else '',
        'period': (f"{_fmt_date(getattr(session, 'start_date', ''))} to "
                   f"{_fmt_date(getattr(session, 'end_date', ''))}"),
        'units': [u for u, _d in _session_units(session)],
        'competencies': competencies,
    }


def _vary_local_intro(session, drafts, previous_content):
    """Swap a stock local introduction for a unique combinatorial one."""
    if 'introduction' not in drafts:
        return
    try:
        ign = intro_variety.name_tokens(session)
        fresh = intro_variety.local_intro(
            _intro_facts(session), (previous_content or {}).get('introduction', ''), ign)
        if fresh:
            drafts['introduction'] = fresh
            intro_variety.register(fresh, ign)
    except Exception:
        logger.exception('Could not vary the local introduction')


def _build_context(session, include_report=False):
    lines = []
    user = getattr(session, 'user', None)
    facility = getattr(session, 'facility', None)

    if user is not None:
        name = (user.get_full_name() or user.username) if hasattr(user, 'get_full_name') else str(user)
        try:
            dept = user.get_department_display()
        except Exception:
            dept = getattr(user, 'department', '')
        lines.append(f"STUDENT NAME: {name}")
        lines.append(f"LEVEL: {getattr(user, 'level', '')}")
        lines.append(f"DEPARTMENT: {dept}")

    school_text = _school_line(session)
    if school_text:
        lines.append(f"SCHOOL: {school_text}")

    if facility is not None:
        # Safety net: profile a new/thin facility from live web research now.
        try:
            from apps.facilities import profiler
            facility = profiler.ensure_profiled(facility)
        except Exception:
            logger.exception('Facility profiling safety net failed')
        lines.append(f"FACILITY NAME: {_tidy_name(getattr(facility, 'name', ''))}")
        lines.append(f"FACILITY TYPE: {getattr(facility, 'facility_type', '')}")
        ownership = (getattr(facility, 'ownership', '') or '').strip()
        if ownership:
            lines.append(f"FACILITY OWNERSHIP: {ownership}")
        lines.append(f"FACILITY LOCATION: {_location_text(facility)}")
        for attr, label in (
            ('history_and_background', 'FACILITY BACKGROUND'),
            ('vision_mission', 'FACILITY VISION AND MISSION'),
            ('organogram_description', 'FACILITY STRUCTURE'),
            # AI-profiled facility data flows in automatically when present
            ('departments_text', 'FACILITY DEPARTMENTS'),
            ('services_offered_text', 'FACILITY SERVICES'),
        ):
            val = (getattr(facility, attr, '') or '').strip()
            if val:
                lines.append(f"{label}: {val[:1500]}")

    lines.append(f"ATTACHMENT PERIOD: {_fmt_date(getattr(session, 'start_date', ''))} "
                 f"to {_fmt_date(getattr(session, 'end_date', ''))}")
    try:
        _days = (session.end_date - session.start_date).days + 1
        _weeks = max(1, round(_days / 7))
        lines.append(f"ATTACHMENT DURATION: about {_weeks} week{'s' if _weeks != 1 else ''} "
                     f"({_days} days). Use exactly this when stating the length; never work it out yourself.")
    except Exception:
        pass
    supervisor = (getattr(session, 'assigned_supervisor_name', '') or '').strip()
    if supervisor:
        lines.append(f"CLINICAL SUPERVISOR: {supervisor}")

    units = _session_units(session)
    if units:
        lines.append("UNITS ROTATED: " + '; '.join(
            f"{u} ({d} day{'s' if d != 1 else ''})" for u, d in units))

    logs = list(session.daily_logs.filter(is_deleted=False).order_by('date'))
    if logs:
        lines.append("\nDAILY LOGS:")
    for i, log in enumerate(logs, start=1):
        parts = [f"Log {i} | {_fmt_date(log.date)} | UNIT: {canonical_unit_label(log.unit_sub_department or '')}"]
        for attr, label in (
            ('activity_summary', 'ACTIVITY'),
            ('skills_acquired', 'SKILL'),
            ('challenges_faced', 'CHALLENGE'),
            ('solutions_applied', 'SOLUTION'),
        ):
            val = (getattr(log, attr, '') or '').strip()
            if val:
                parts.append(f"{label}: {val}")
        lines.append(' | '.join(parts))

    try:
        workshops = list(session.workshops.all().order_by('date'))
    except Exception:
        workshops = []
    if workshops:
        lines.append("\nWORKSHOPS:")
        for w in workshops:
            lines.append(
                f"{_fmt_date(w.date)} | TYPE: {(getattr(w, 'type', '') or '').strip() or 'session'} "
                f"| TOPIC: {_clean_workshop_topic(getattr(w, 'activity', ''))}")
    else:
        lines.append("\nWORKSHOPS: none recorded")

    try:
        competencies = list(session.competencies.values_list('text', flat=True))
    except Exception:
        competencies = []
    if competencies:
        lines.append("\nCOMPETENCY AREAS:")
        lines.extend(f"- {c}" for c in competencies)

    if include_report:
        try:
            from .models import GeneratedReport
            report = GeneratedReport.objects.filter(attachment=session).first()
            content = (report.content or {}) if report else {}
        except Exception:
            content = {}
        for key, label in (
            ('observation', 'OBSERVATION'),
            ('recommendations', 'RECOMMENDATIONS'),
            ('challenges', 'REPORT CHALLENGES'),
            ('conclusion', 'REPORT CONCLUSION'),
        ):
            val = (content.get(key) or '').strip()
            if val:
                lines.append(f"\n{label} (from the written report):\n{val[:1200]}")

    return '\n'.join(lines)


# ============================================================
# Fingerprint + quality gates
# ============================================================

def source_fingerprint(session):
    try:
        logs = list(session.daily_logs.filter(is_deleted=False).order_by('date'))
        competencies = list(session.competencies.values_list('text', flat=True))
        workshops = [
            {'date': str(w.date), 'activity': w.activity or '',
             'type': getattr(w, 'type', '') or ''}
            for w in session.workshops.all().order_by('date')
        ]
        fac = getattr(session, 'facility', None)
        facility_sig = [
            str(getattr(fac, f, '') or '') for f in (
                'name', 'facility_type', 'ownership', 'town', 'district', 'region',
                'history_and_background', 'vision_mission', 'organogram_description',
                'departments_text', 'services_offered_text')
        ] if fac is not None else []
        payload = {
            'prompt_version': PROMPT_VERSION,
            'facility': session.facility_id,
            'facility_data': facility_sig,
            'start': str(session.start_date),
            'end': str(session.end_date),
            'logs': [
                {
                    'date': str(l.date),
                    'unit': l.unit_sub_department or '',
                    'activity': l.activity_summary or '',
                    'skills': l.skills_acquired or '',
                    'challenges': l.challenges_faced or '',
                    'solutions': l.solutions_applied or '',
                }
                for l in logs
            ],
            'competencies': competencies,
            'workshops': workshops,
        }
        # Yamfo's hash stays exactly as before; other schools add their id,
        # so changing a student's school triggers a fresh draft.
        _school = school_for_attachment(session)
        if _school is not None and not is_yamfo(_school):
            payload['school'] = getattr(_school, 'pk', None)
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode('utf-8')
        ).hexdigest()
    except Exception:
        logger.exception('source_fingerprint failed — using empty hash')
        return ''


def _build_log_ngrams(session, n=_VERBATIM_NGRAM_SIZE):
    ngrams = set()
    try:
        for log in session.daily_logs.filter(is_deleted=False):
            for field in ('activity_summary', 'skills_acquired',
                          'challenges_faced', 'solutions_applied'):
                text = (getattr(log, field, '') or '').strip()
                if not text:
                    continue
                words = tuple(re.findall(r'\w+', text.lower()))
                if len(words) < n:
                    continue
                for i in range(len(words) - n + 1):
                    window = words[i:i + n]
                    if len([w for w in window if w not in _QUALITY_STOPWORDS]) < 3:
                        continue
                    ngrams.add(window)
    except Exception:
        logger.exception('Could not build log n-grams for verbatim-copy detection')
    return ngrams


def _find_verbatim_copy(text, log_ngrams, n=_VERBATIM_NGRAM_SIZE):
    if not log_ngrams or not text:
        return None
    words = tuple(re.findall(r'\w+', text.lower()))
    for i in range(len(words) - n + 1):
        window = words[i:i + n]
        if window in log_ngrams:
            return ' '.join(window)
    return None


def _quality_issues(section_key, text, log_ngrams, min_word_floor=0, max_word=0):
    if not text or not text.strip():
        return [('empty', 'AI returned empty text')]

    issues = []

    copied = _find_verbatim_copy(text, log_ngrams)
    if copied:
        issues.append(('verbatim_copy', f'copied raw log phrase: "{copied}"'))

    lowered = text.lower()
    for token in _PLACEHOLDER_TOKENS:
        if token in lowered:
            issues.append(('placeholder', f'contains placeholder: "{token}"'))
            break

    actual_words = len(text.split())
    if min_word_floor and actual_words < int(min_word_floor * 0.5):
        issues.append(('too_short',
                       f'only {actual_words} words (minimum {int(min_word_floor * 0.5)} expected)'))
    if max_word and actual_words > max_word:
        issues.append(('too_long', f'{actual_words} words (target max {max_word})'))

    if '<' in text or '>' in text:
        issues.append(('angle_brackets', 'contains < or > characters'))
    if '**' in text:
        issues.append(('markdown_noise', 'contains ** markers'))
    if section_key == 'activities_performed' and '\n' not in text:
        issues.append(('bad_structure',
                       'needs a unit heading line followed by activity lines'))

    # conclusion must be <= 4 lines
    if section_key == 'conclusion':
        line_count = len([l for l in text.splitlines() if l.strip()])
        if line_count > 4:
            issues.append(('too_long', f'{line_count} lines (max 4)'))

    return issues


def _build_retry_prompt(original_prompt, section_title, issues):
    problems = '\n'.join(f'  - {code}: {detail}' for code, detail in issues)
    return (
        f"{original_prompt}\n\n"
        f"REVISION REQUIRED FOR '{section_title}':\n"
        f"Your previous draft had these issues:\n{problems}\n"
        f"Fix every issue while keeping all facts accurate, properly capitalised, "
        f"and free of raw log copying. Follow the required layout exactly."
    )


def _compute_word_budget(target_pages, log_count=0, competency_count=0):
    try:
        target_pages = int(target_pages) if target_pages else 0
    except (TypeError, ValueError):
        target_pages = 0

    if target_pages >= 3:
        effective_pages = target_pages
    elif log_count < 5:
        effective_pages = 3
    elif log_count < 10:
        effective_pages = 5
    elif log_count < 20:
        effective_pages = 8
    else:
        effective_pages = 12

    requested = int(effective_pages * 300)
    source_capacity = 300 + log_count * 150 + competency_count * 60
    total_prose_words = min(requested, max(source_capacity, 600))

    budgets = {
        section: max(int(total_prose_words * pct), _SECTION_FLOORS.get(section, 0))
        for section, pct in _BUDGET_DISTRIBUTION.items()
    }
    return budgets


# ============================================================
# Parallel runner — kept for PPTX path
# ============================================================

def _run_parallel(tasks, max_seconds, workers):
    results = {}
    if not tasks:
        return results
    ex = cf.ThreadPoolExecutor(max_workers=max(1, min(workers, len(tasks))))
    futures = {ex.submit(fn): key for key, fn in tasks}
    try:
        done, not_done = cf.wait(list(futures), timeout=max_seconds)
        for fut in done:
            key = futures[fut]
            try:
                results[key] = fut.result()
            except Exception:
                logger.exception('AI drafting task %r raised', key)
        for fut in not_done:
            logger.warning('AI drafting task %r did not finish in %ds', futures[fut], max_seconds)
    finally:
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            ex.shutdown(wait=False)
    return results


def _section_prompt(title, instruction, context, extras):
    return (
        f"You are an expert academic editor drafting the '{title}' section of a "
        f"health-information practicum report for the student's college (named "
        f"on the SCHOOL line of the data).\n\n"
        f"{_COMMON_RULES}\n"
        f"{extras}"
        f"Section instructions (authoritative):\n{instruction}\n\n"
        f"--- STUDENT DATA ---\n{context}\n-------------------\n"
    )


# ============================================================
# Report drafting — SERIAL with per-section local fallback
# ============================================================

def _draft_one_section(
    session, key, title, instruction, context, extras, budgets, log_ngrams,
    fallback_unit, previous_text='',
):
    """
    Try AI for one section; fall back to local drafter on ANY failure.
    For 'introduction' the instruction is replaced with a structural
    variant and a uniqueness block (seed + regen-ban) is appended to extras.
    Returns (text, source) where source is 'ai' or 'local'.
    """
    budget = budgets.get(key, 0)
    hint = ''
    if budget:
        hint = (f"LENGTH: aim for roughly {int(budget * 0.8)} to {int(budget * 1.2)} "
                f"words, no more than the source material supports.\n")

    # ---- Introduction: rotate variant + append uniqueness block ----
    ign = ()
    temperature_override = None
    if key == 'introduction':
        ign = intro_variety.name_tokens(session)
        plan = intro_variety.make_plan(previous_text, ign, seed=getattr(session, 'pk', 0) or 0)
        instruction = plan['instruction']
        extras = plan['extras'] + '\n' + extras
        temperature_override = plan['temperature']
    elif key in _VARIETY_KEYS:
        extras = extras + intro_variety.variety_block(key)
    if previous_text and key in ('lessons_learnt', 'conclusion', 'abstract'):
        opening_words = ' '.join(previous_text.split()[:8])
        if opening_words:
            extras = extras + (
                f"\nREGENERATION RULE: The previous draft started with "
                f"'{opening_words}'. Do not start your new draft the same way - "
                f"use different opening words and different sentence flow."
            )

    prompt = _section_prompt(title, instruction, context, extras + hint)
    max_tokens = _SECTION_MAX_TOKENS.get(key, _DEFAULT_MAX_TOKENS)
    floor = _SECTION_FLOORS.get(key, 0)
    max_word = int(budget * 1.5) if budget else 0
    temperature = temperature_override or _SECTION_TEMPERATURE.get(key, _DEFAULT_TEMPERATURE)

    def _all_issues(txt):
        found = [i for i in _quality_issues(key, txt, log_ngrams, floor, max_word)
                 if i[0] != 'too_long']
        if key == 'introduction' and txt:
            found += intro_variety.issues(txt, previous_text, ign)
        return found

    def _accept(txt):
        if key == 'introduction':
            intro_variety.register(txt, ign)
        return txt

    try:
        reply = _call_ai(prompt, max_tokens=max_tokens, temperature=temperature)
    except Exception:
        logger.exception('AI call raised for section %s', key)
        reply = None

    if reply is not None:
        text = finalize_section(key, reply, fallback_unit, title)
        issues = _all_issues(text)
        if text and not issues:
            return _accept(text), 'ai'

        retry_prompt = _build_retry_prompt(prompt, title, issues)
        retry_temp = temperature
        if key == 'introduction':
            # Retry with a brand-new plan, banning the rejected draft's opening.
            plan2 = intro_variety.make_plan(text or previous_text, ign,
                                            seed=getattr(session, 'pk', 0) or 0)
            retry_prompt = _build_retry_prompt(
                _section_prompt(title, plan2['instruction'], context,
                                plan2['extras'] + '\n' + extras + hint),
                title, issues)
            retry_temp = min(1.0, plan2['temperature'] + 0.05)
        retry_reply = _call_ai(retry_prompt, max_tokens=max_tokens, temperature=retry_temp)
        if retry_reply is not None:
            retry_text = finalize_section(key, retry_reply, fallback_unit, title)
            retry_issues = _all_issues(retry_text)
            if retry_text and not retry_issues:
                return _accept(retry_text), 'ai'
            if retry_text and (not text or len(retry_issues) < len(issues)
                               or (len(retry_issues) == len(issues)
                                   and len(retry_text) > len(text))):
                text = retry_text
        if text:
            final_issues = _all_issues(text)
            if key == 'introduction' and any(
                    c in ('too_similar', 'same_opening') for c, _d in final_issues):
                logger.warning('Introduction still too similar after retry; using local variant')
            else:
                return _accept(text), 'ai'

    # ---- Local fallback ----
    if key == 'introduction':
        try:
            fresh = intro_variety.local_intro(_intro_facts(session), previous_text, ign)
            if fresh:
                intro_variety.register(fresh, ign)
                return fresh, 'local'
        except Exception:
            logger.exception('Combinatorial local introduction failed')
    local_text = local_drafter.draft_local_section(session, key)

    # Enforce correct format even for local drafts on bullet/short sections
    if local_text and key in _BULLET_KEYS:
        local_text = finalize_section(key, local_text, fallback_unit, title)
    elif local_text and key == 'conclusion':
        # Keep each of the 4 sentences on its own line
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', local_text.strip()) if s.strip()]
        local_text = '\n'.join(sentences[:4])

    if local_text:
        return local_text, 'local'

    logger.error('Both AI and local drafting failed for section %s', key)
    return None, None


def _status_note(section_status):
    ai_keys = [k for k, v in section_status.items() if v == 'ai']
    local_keys = [k for k, v in section_status.items() if v == 'local']
    total = len(section_status)
    if not total:
        return ''
    if not local_keys:
        return f'All {total} sections were drafted by AI. Regenerate any time to re-polish.'
    if not ai_keys:
        return (
            f'All {total} sections were drafted locally because the AI service was '
            f'unavailable. The report is complete and usable. If you want AI-polished '
            f'prose, wait 60 seconds and try again.'
        )
    return (
        f'{len(ai_keys)} of {total} sections were drafted by AI. '
        f'{len(local_keys)} section(s) were drafted locally because the AI service was '
        f'unavailable for them: {", ".join(local_keys)}. '
        f'You can retry just those sections after 60 seconds.'
    )


def draft_sections_with_ai(
    session, samples=None, target_pages=None, retry_keys=None,
    previous_content=None,
):
    """
    Draft all report sections. AI first, local fallback per section.

    `previous_content`: dict of {section_key: existing_text}. When supplied
    (e.g. on regeneration), previous opening phrases are banned so the new
    draft cannot start the same way. This is what makes every regeneration
    of the introduction produce a structurally different draft.
    """
    enabled = getattr(settings, 'REPORT_AI_DRAFTING_ENABLED', True)
    ai_ok = _ai_configured()
    previous_content = previous_content or {}

    # If AI is off entirely → produce a full local report, never empty.
    if not enabled or not ai_ok:
        keys = retry_keys or [k for k, _t, _i in DRAFT_SECTIONS]
        local_drafts = local_drafter.draft_local_sections(session, keys)
        for k in list(local_drafts.keys()):
            if k in _BULLET_KEYS:
                local_drafts[k] = finalize_section(k, local_drafts[k])
            elif k == 'conclusion':
                local_drafts[k] = finalize_section(k, local_drafts[k])
        _vary_local_intro(session, local_drafts, previous_content)
        section_status = {k: 'local' for k in local_drafts}
        reason = ('AI drafting is disabled on the server.' if not enabled
                  else 'No AI provider is configured on the server.')
        return {
            **local_drafts,
            '_ai_note': f'{reason} All sections were drafted locally.',
            '_section_status': section_status,
            '_failed_keys': list(local_drafts.keys()),
            '_source_hash': source_fingerprint(session),
        }

    context = _build_context(session)
    if not context.strip():
        local_drafts = local_drafter.draft_local_sections(session, retry_keys)
        for k in list(local_drafts.keys()):
            if k in _BULLET_KEYS:
                local_drafts[k] = finalize_section(k, local_drafts[k])
            elif k == 'conclusion':
                local_drafts[k] = finalize_section(k, local_drafts[k])
        _vary_local_intro(session, local_drafts, previous_content)
        return {
            **local_drafts,
            '_ai_note': 'No student data was available — sections drafted with placeholders.',
            '_section_status': {k: 'local' for k in local_drafts},
            '_failed_keys': list(local_drafts.keys()),
            '_source_hash': '',
        }

    log_ngrams = _build_log_ngrams(session)
    try:
        competencies = list(session.competencies.values_list('text', flat=True))
    except Exception:
        competencies = []

    units = _session_units(session)
    fallback_unit = units[0][0] if len(units) == 1 else ''
    log_count = session.daily_logs.filter(is_deleted=False).count()

    extras = ''
    if competencies:
        extras += (
            "COMPETENCY RULE: where natural, let each section support at least one "
            "of the listed competency areas.\n")
    if samples:
        notes = [s.style_notes.strip() for s in samples if getattr(s, 'style_notes', '')]
        if notes:
            extras += ("FORMAT GUIDANCE from the department's official samples "
                       "(follow strictly):\n" + "\n".join(f"- {n}" for n in notes) + "\n")
    if log_count < 5:
        extras += (
            f"SPARSE LOGS: the student has only {log_count} daily log(s). Never pad "
            "with invented activities, units, workshops or numbers. Refine and "
            "enrich each REAL activity with true professional context (the system "
            "used, the data-quality check applied, the competency supported). A "
            "shorter, accurate section is better than an invented one.\n")
    elif log_count < 15:
        extras += ("NOTE: synthesise the logs; do not add units or activities that "
                   "are not in them.\n")

    budgets = _compute_word_budget(target_pages, log_count=log_count,
                                   competency_count=len(competencies))

    max_seconds = float(getattr(settings, 'REPORT_AI_DRAFTING_MAX_SECONDS', DEFAULT_MAX_SECONDS))
    inter_delay = float(getattr(settings, 'REPORT_AI_DRAFTING_INTER_CALL_DELAY',
                                DEFAULT_INTER_CALL_DELAY))
    deadline = time.time() + max_seconds

    sections_to_run = retry_keys or [k for k, _t, _i in DRAFT_SECTIONS]

    if ai_gateway.configured():
        from . import ai_batch
        result = ai_batch.draft_report(session, sections_to_run, context, extras,
                                       budgets, log_ngrams, fallback_unit, log_count)
        if isinstance(result, dict):
            for _key, _title, _instr in DRAFT_SECTIONS:
                if _key not in ('introduction', 'facility_profile') or _key not in sections_to_run:
                    continue
                if _key == 'facility_profile' and (result.get(_key) or '').strip():
                    continue
                try:
                    _text, _src = _draft_one_section(
                        session, _key, _title, _instr, context, extras, budgets,
                        log_ngrams, fallback_unit,
                        previous_text=previous_content.get(_key, ''))
                except Exception:
                    logger.exception('Post-batch %s drafting failed', _key)
                    continue
                if _text:
                    result[_key] = _text
                    result.setdefault('_section_status', {})[_key] = _src
        return result

    section_status = {}
    drafts = {}

    first_call_done = False
    for key, title, instruction in DRAFT_SECTIONS:
        if key not in sections_to_run:
            continue

        if first_call_done and inter_delay > 0:
            time.sleep(inter_delay)

        if time.time() >= deadline:
            local_text = local_drafter.draft_local_section(session, key)
            if local_text:
                if key in _BULLET_KEYS:
                    local_text = finalize_section(key, local_text, fallback_unit, title)
                elif key == 'conclusion':
                    # PATCH A: keep the 4 sentences on their own lines.
                    sentences = [
                        s.strip() for s in re.split(r'(?<=[.!?])\s+', local_text.strip())
                        if s.strip()
                    ]
                    local_text = '\n'.join(sentences[:4])
                drafts[key] = local_text
                section_status[key] = 'local'
                logger.warning('Time budget hit — %s drafted locally', key)
            continue

        prev_text = previous_content.get(key, '')
        text, source = _draft_one_section(
            session, key, title, instruction, context, extras, budgets,
            log_ngrams, fallback_unit, previous_text=prev_text,
        )
        first_call_done = True

        if text:
            drafts[key] = text
            section_status[key] = source
        else:
            logger.error('Section %s could not be drafted at all', key)

    failed_keys = [k for k, v in section_status.items() if v == 'local']
    note = _status_note(section_status)
    if log_count < 5:
        note = f"Note: only {log_count} log(s) recorded. " + note

    logger.info(
        'AI drafting finished: %d ai, %d local, %d empty (v=%s)',
        sum(1 for v in section_status.values() if v == 'ai'),
        sum(1 for v in section_status.values() if v == 'local'),
        len(sections_to_run) - len(section_status),
        PROMPT_VERSION,
    )

    out = dict(drafts)
    out['_ai_note'] = note
    out['_section_status'] = section_status
    out['_failed_keys'] = failed_keys
    out['_source_hash'] = source_fingerprint(session)
    return out


# ============================================================
# Presentation drafting
# ============================================================

def _clean_pptx_text(text):
    if not text:
        return ''
    text = _normalize_unicode(text)
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'__(.+?)__', r'\1', text)
    text = re.sub(r'\s+[\u2013\u2014]\s+', ': ', text)
    text = re.sub(r'\s+-\s+', ': ', text)
    text = re.sub(r'^[ \t]*#+[ \t]*.*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'^[ \t]*[<\[][ \t]*([^<>\[\]\n]+?)[ \t]*[>\]][ \t]*$', r'\1',
                  text, flags=re.MULTILINE)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = _strip_filler(text)
    return text.strip()


def _finalize_pptx(key, text):
    text = _clean_pptx_text(text)
    if not text:
        return ''

    if key == 'pptx_speaker_notes':
        notes = {}
        for line in text.splitlines():
            if ':' not in line:
                continue
            head, _, body = line.partition(':')
            head, body = head.strip(), body.strip()
            for title in PPTX_SLIDE_TITLES:
                if head.lower().startswith(title.lower()[:8]) and body:
                    notes[title] = body
                    break
        return '\n'.join(f"{t}: {notes[t]}" for t in PPTX_SLIDE_TITLES if t in notes)

    lines = []
    for raw in text.splitlines():
        line = re.sub(r'^\s*[*\-\u2022\u00b7]\s+|^\s*\d+[\.\)]\s+', '', raw).strip()
        line = re.sub(r'[<>]', '', line).strip().rstrip('.')
        if not line:
            continue
        line = _polish_english(_capitalise_first(line))
        lowered = line.lower()
        if key in ('pptx_activities_bullets', 'pptx_skills_bullets'):
            if any(m in lowered for m in _OBSTACLE_MARKERS) or \
               any(m in lowered for m in _SOLUTION_MARKERS):
                continue
        lines.append(line)

    seen, uniq = set(), []
    for line in lines:
        if line.lower() not in seen:
            seen.add(line.lower())
            uniq.append(line)
    return '\n'.join(uniq[:_PPTX_MAX_BULLETS.get(key, 6)])


def draft_presentation_with_ai(session, target_slides=7, retry_keys=None):
    enabled = getattr(settings, 'REPORT_AI_DRAFTING_ENABLED', True)

    try:
        from .models import GeneratedReport
        report = GeneratedReport.objects.filter(attachment=session).first()
        report_content = (report.content or {}) if report else {}
    except Exception:
        report_content = {}

    keys_to_run = retry_keys or [k for k, _t, _i in PPTX_DRAFT_SECTIONS]

    if not enabled or not _ai_configured():
        local_drafts = local_pptx_drafter.draft_local_pptx_sections(
            session, report_content, keys_to_run)
        reason = ('AI drafting is disabled on the server.' if not enabled
                  else 'No AI provider is configured on the server.')
        return {
            **local_drafts,
            '_pptx_ai_note': f'{reason} All slides were drafted locally.',
            '_pptx_section_status': {k: 'local' for k in local_drafts},
            '_pptx_failed_keys': list(local_drafts.keys()),
            '_source_hash': source_fingerprint(session),
        }

    context = _build_context(session, include_report=True)
    if not context.strip():
        local_drafts = local_pptx_drafter.draft_local_pptx_sections(
            session, report_content, keys_to_run)
        return {
            **local_drafts,
            '_pptx_ai_note': 'No student data available — slides drafted locally.',
            '_pptx_section_status': {k: 'local' for k in local_drafts},
            '_pptx_failed_keys': list(local_drafts.keys()),
            '_source_hash': '',
        }

    try:
        competencies = list(session.competencies.values_list('text', flat=True))
    except Exception:
        competencies = []
    log_count = session.daily_logs.filter(is_deleted=False).count()

    extras = _PPTX_RULES
    if competencies:
        extras += ("Reflect the competency areas in the Skills and Conclusion "
                   "bullets where natural.\n")
    if log_count < 5:
        extras += ("The student has very few logs: stay truthful and do not "
                   "invent anything.\n")

    max_seconds = float(getattr(settings, 'REPORT_AI_DRAFTING_MAX_SECONDS',
                                DEFAULT_MAX_SECONDS))
    inter_delay = float(getattr(settings, 'REPORT_AI_DRAFTING_INTER_CALL_DELAY',
                                DEFAULT_INTER_CALL_DELAY))
    deadline = time.time() + max_seconds

    section_status = {}
    drafts = {}
    first_call_done = False

    if ai_gateway.configured():
        from . import ai_batch
        return ai_batch.draft_pptx(session, keys_to_run, context, extras, report_content)

    for key, title, instruction in PPTX_DRAFT_SECTIONS:
        if key not in keys_to_run:
            continue

        if first_call_done and inter_delay > 0:
            time.sleep(inter_delay)

        if time.time() >= deadline:
            local_text = local_pptx_drafter.draft_local_pptx_section(
                session, key, report_content)
            if local_text:
                drafts[key] = local_text
                section_status[key] = 'local'
                logger.warning('PPTX time budget hit — %s drafted locally', key)
            continue

        prompt = (
            f"You are preparing '{title}' content for a PowerPoint presentation "
            f"summarising a health-information practicum report for the "
            f"student's college (named on the SCHOOL line of the data).\n\n"
            f"{extras}\n"
            f"Section instruction (authoritative):\n{instruction}\n\n"
            f"--- STUDENT DATA ---\n{context}\n-------------------\n"
        )

        try:
            reply = _call_ai(prompt, max_tokens=500, temperature=0.6)
        except Exception:
            logger.exception('PPTX AI call raised for %s', key)
            reply = None
        first_call_done = True

        text = _finalize_pptx(key, reply) if reply else ''

        if text:
            drafts[key] = text
            section_status[key] = 'ai'
        else:
            local_text = local_pptx_drafter.draft_local_pptx_section(
                session, key, report_content)
            if local_text:
                drafts[key] = local_text
                section_status[key] = 'local'
            else:
                logger.error('Both AI and local PPTX drafting failed for %s', key)

    failed = [k for k, v in section_status.items() if v == 'local']
    ai_count = sum(1 for v in section_status.values() if v == 'ai')
    local_count = sum(1 for v in section_status.values() if v == 'local')
    total = len(section_status)

    if not failed:
        note = f'All {total} slides were drafted by AI.'
    elif ai_count == 0:
        note = (f'All {total} slides were drafted locally because the AI '
                f'service was unavailable. The presentation is complete. '
                f'Wait 60 seconds and retry to get AI-polished slides.')
    else:
        note = (f'{ai_count} of {total} slides were drafted by AI. '
                f'{local_count} slide(s) were drafted locally: '
                f'{", ".join(failed)}. You can retry just those slides '
                f'after 60 seconds.')

    logger.info(
        'PPTX drafting finished: %d ai, %d local, %d empty (v=%s)',
        ai_count, local_count, len(keys_to_run) - len(section_status),
        PROMPT_VERSION,
    )

    out = dict(drafts)
    out['_pptx_ai_note'] = note
    out['_pptx_section_status'] = section_status
    out['_pptx_failed_keys'] = failed
    out['_source_hash'] = source_fingerprint(session)
    return out


# ============================================================
# Manual-edit refinement
# ============================================================

_REFINE_INSTRUCTIONS = {
    'introduction':         'Polish into ONE concise first-person paragraph. Preserve all facts, units and dates. Fix grammar and flow. Under 140 words.',
    'facility_profile':     'Polish into third-person prose about the facility. Preserve all facts. Do NOT use "I". Fix grammar and flow.',
    'activities_performed': 'Keep the layout: a plain unit heading line (no < > or [ ]) followed by one past-tense sentence per line. Preserve every unit and activity. Fix grammar, capitalisation and full stops.',
    'skills_acquired':      'Keep one skill per line, each starting with "I learnt how to" or "I was able to" and naming the activity it came from. Preserve every skill. Fix grammar.',
    'lessons_learnt':       'Keep one lesson per line, each starting with "I learnt that" / "I realised that" / "I understood that" / "I came to appreciate that" and connecting an activity to a Health Information Management principle. Preserve every lesson. Fix grammar.',
    'workshops':            'Polish into one short paragraph per workshop, in clear English without duplicate words. Preserve every workshop fact.',
    'observation':          'Polish into 1 or 2 first-person paragraphs. Preserve every observation. Fix grammar.',
    'observations':         'Polish into 1 or 2 first-person paragraphs. Preserve every observation. Fix grammar.',
    'challenges':           'Polish into short first-person paragraphs, one per challenge. Preserve every challenge. Fix grammar.',
    'recommendations':      'Polish into 1 or 2 professional paragraphs. Preserve every recommendation. Fix grammar.',
    'conclusion':           'Keep EXACTLY 4 short sentences on four lines, total 40-55 words. Preserve every point. Fix grammar.',
    'abstract':             'Polish into one third-person academic paragraph. Preserve every fact. Fix grammar and flow.',
    'acknowledgments':      'Polish into 1 or 2 formal first-person paragraphs. Preserve every name and thanks. Fix grammar.',
    'references':           'Preserve every reference. Fix punctuation and APA formatting only. Do NOT remove any reference.',
}


def refine_user_content(session, current_content):
    if not getattr(settings, 'REPORT_AI_DRAFTING_ENABLED', True):
        return dict(current_content or {})

    units = _session_units(session)
    fallback_unit = units[0][0] if len(units) == 1 else ''
    ai_ok = _ai_configured()

    refined, tasks = {}, []

    for key, value in (current_content or {}).items():
        if str(key).startswith('_'):
            refined[key] = value
            continue

        text = (value or '').strip()
        if not text:
            refined[key] = ''
            continue

        instruction = _REFINE_INSTRUCTIONS.get(key)
        polished_original = finalize_section(key, text, fallback_unit) or _polish_english(text)
        refined[key] = polished_original

        if not instruction or not ai_ok:
            continue

        prompt = (
            "You are polishing one section of a health-information practicum report "
            "written by a student. Your ONLY job is to fix grammar, capitalisation "
            "and flow and to raise the tone to official English.\n\n"
            "RULES:\n"
            "1. PRESERVE every fact, number, unit, activity, workshop and skill. Do not invent anything.\n"
            "2. PRESERVE the structure (same paragraphs or lines).\n"
            "3. Keep the first person ('I') where the input uses it. Every sentence and line starts with a capital letter.\n"
            "4. No bullet symbols, no markdown, no angle brackets, no heading.\n"
            "5. Output ONLY the refined section text, nothing else.\n\n"
            f"Section: {key}\nInstruction: {instruction}\n\n"
            f"--- INPUT ---\n{text}\n--- END INPUT ---\n"
        )

        def make_run(k=key, orig=text, p=prompt, polished=polished_original):
            def run():
                reply = _call_ai(p, max_tokens=_SECTION_MAX_TOKENS.get(k, _DEFAULT_MAX_TOKENS),
                                 temperature=0.5)
                if not reply:
                    return polished
                cleaned = finalize_section(k, reply, fallback_unit)
                if not cleaned:
                    return polished
                o, r = len(orig.split()), len(cleaned.split())
                if o > 20 and (r < o * 0.4 or r > o * 2.5):
                    logger.warning('refine_user_content: %s length drift (orig=%d, refined=%d); '
                                   'keeping polished original', k, o, r)
                    return polished
                return cleaned
            return run

        tasks.append((key, make_run()))

    max_seconds = getattr(settings, 'REPORT_AI_REFINE_MAX_SECONDS', 80)
    workers = getattr(settings, 'REPORT_AI_DRAFTING_WORKERS', 6)
    for key, result in _run_parallel(tasks, max_seconds, workers).items():
        if result:
            refined[key] = result

    return refined