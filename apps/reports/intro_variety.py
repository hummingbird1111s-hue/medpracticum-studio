# apps/reports/intro_variety.py
"""
Robust uniqueness for report introductions (and light variety for other sections).

Three layers:
  1. RANDOM PLAN per generation: opening fact, order of the middle facts, closing
     move, sentence rhythm, tone, vocabulary to prefer/avoid. Seeded from
     os-level randomness, so two users (or two clicks) never share a plan.
  2. CROSS-USER MEMORY: the last N introductions (any user) are kept in the
     Django cache. Their openings are shown to the AI as "do not start like
     these", and every new draft is rejected if its opening skeleton or its
     3-word shingles overlap too much with the previous draft or any recent one.
  3. LOCAL FALLBACK that is also combinatorial (hundreds of thousands of
     distinct outputs), so unique intros survive an AI outage.

Cache note: with several gunicorn workers use a shared cache (Redis /
Memcached / DB cache) so the memory is common to all workers.
"""

import hashlib
import random
import re
import secrets

from django.core.cache import cache

_CACHE_KEY = 'report:intro:recent:v2'
_KEEP = 80                      # introductions remembered
_OPENING_WINDOW = 25            # openings compared against
_TEXT_WINDOW = 40               # full texts compared against
_OVERLAP_PREVIOUS = 0.20        # max 3-gram overlap with the previous draft
_OVERLAP_RECENT = 0.28          # max 3-gram overlap with any recent intro

STOCK_PHRASES = (
    'under the support and supervision of the',
    'carried out under the support',
    'where i applied competencies in',
    'in this regard', 'furthermore', 'moreover',
    'it is worth noting', 'through this experience',
    'in the context of this attachment',
    'bridge between classroom theory and',
)

_NOUNS = ['attachment', 'practicum', 'placement', 'clinical posting',
          'field experience', 'practical training', 'clinical rotation']
_VERBS = ['completed', 'undertook', 'carried out', 'served', 'spent my time',
          'was posted', 'was placed', 'trained']
_TONES = [
    'plain and direct, like a confident student writing in clear everyday English',
    'formal and academic, with measured, precise wording',
    'reflective, with a slightly personal, thoughtful voice',
    'factual and compact, with no decoration',
    'warm and professional, like a thank-you letter to a supervisor',
]
_RHYTHMS = [
    'Include one very short sentence (under 9 words) and one long sentence (over 28 words).',
    'Use sentences of clearly different lengths; no two neighbours may be the same length.',
    'Make one sentence a compound sentence joined with "while" or "and"; keep the rest short.',
    'Make the opening sentence short and the second sentence long.',
    'End with a short sentence of fewer than 12 words.',
]
_OPEN_MOVES = {
    'identity': 'Open by introducing yourself (name, level, department). Vary the wording; '
                'do not use the pattern "I am NAME, a LEVEL ... student" unless it is the only natural option.',
    'facility': 'Open with the facility and where it is, before saying who you are.',
    'period': 'Open with the dates of the attachment as a time phrase.',
    'units': 'Open with the units you worked in.',
    'purpose': 'Open with why the attachment mattered to your training, in your own words '
               '(not a comparison of classroom theory and hospital practice).',
    'competency': 'Open with the practical areas you set out to strengthen.',
    'subordinate': 'Open with a subordinate or participial phrase (for example starting with '
                   '"Having", "As part of", "During", "Between", "Under") and then the main clause.',
    'setting': 'Open with a short picture of the facility and its setting, then bring yourself in.',
}
_CLOSE_MOVES = [
    'Close by thanking the facility staff for their supervision, in one sentence.',
    'Close with what the attachment gave you as a Health Information Management student.',
    'Close by saying the staff supervised and guided your work, using fresh wording.',
    'Close with a forward-looking sentence on how this prepared you for professional practice.',
    'Close by naming the support you received from the staff and your supervisor (if one is named).',
]
_MID_FACTS = ['identity', 'facility', 'period', 'units', 'competency']


# ── helpers ────────────────────────────────────────────────────────

def name_tokens(session):
    user = getattr(session, 'user', None)
    if user is None:
        return ()
    try:
        full = user.get_full_name() or user.username
    except Exception:
        full = str(user)
    return tuple(t for t in re.findall(r"[a-z']+", (full or '').lower()) if len(t) > 1)


def _words(text):
    return re.findall(r"[a-z']+", (text or '').lower())


def _skeleton(text, ignore=(), n=4):
    return ' '.join([w for w in _words(text) if w not in ignore][:n])


def _shingles(text, n=3):
    w = _words(text)
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def _overlap(a, b):
    A, B = _shingles(a), _shingles(b)
    return len(A & B) / max(1, min(len(A), len(B)))


def _load():
    try:
        return list(cache.get(_CACHE_KEY) or [])
    except Exception:
        return []


def register(text, ignore=()):
    """Remember an accepted introduction (call once the draft is final)."""
    if not text:
        return
    try:
        items = _load()
        items.append({'skel': _skeleton(text, ignore),
                      'open': ' '.join(text.split()[:8]),
                      'text': text})
        cache.set(_CACHE_KEY, items[-_KEEP:], 60 * 60 * 24 * 30)
    except Exception:
        pass


def issues(text, previous_intro='', ignore=()):
    """Return [(code, detail)] problems that should trigger a regeneration."""
    out = []
    low = (text or '').lower()
    for phrase in STOCK_PHRASES:
        if phrase in low:
            out.append(('stock_phrase', f'contains stock phrase "{phrase}"'))
            break
    if previous_intro and _overlap(text, previous_intro) > _OVERLAP_PREVIOUS:
        out.append(('too_similar', 'reuses sentences from the previous draft'))
    if previous_intro and _skeleton(text, ignore, 3) == _skeleton(previous_intro, ignore, 3):
        out.append(('same_opening', 'starts like the previous draft'))
    recent = _load()
    skel = _skeleton(text, ignore)
    if skel and any(r.get('skel') == skel for r in recent[-_OPENING_WINDOW:]):
        out.append(('same_opening', 'starts like another recent introduction'))
    for r in recent[-_TEXT_WINDOW:]:
        if _overlap(text, r.get('text', '')) > _OVERLAP_RECENT:
            out.append(('too_similar', 'too close to another recent introduction'))
            break
    return out


# ── AI plan ────────────────────────────────────────────────────────

def make_plan(previous_intro='', ignore=(), seed=0):
    """Return {'instruction','extras','temperature'} for one introduction call."""
    rng = random.Random(int(hashlib.sha256(
        f'{seed}:{secrets.token_hex(8)}'.encode()).hexdigest()[:16], 16))

    prev = (previous_intro or '').strip().lower()
    opener_pool = list(_OPEN_MOVES)
    # never reuse the previous draft's opening move
    if prev:
        if prev.startswith('i am') or 'my name is' in prev[:60]:
            opener_pool = [o for o in opener_pool if o != 'identity']
        if re.match(r'^(from|between)\s', prev):
            opener_pool = [o for o in opener_pool if o != 'period']
    opener = rng.choice(opener_pool or list(_OPEN_MOVES))

    middle = [f for f in _MID_FACTS if f != opener]
    rng.shuffle(middle)
    labels = {
        'identity': 'who you are (name, level, department)',
        'facility': 'the facility name and location',
        'period': 'the attachment period',
        'units': 'the units you worked in',
        'competency': 'the practical areas from your competency areas',
    }
    order = ' -> '.join(labels[m] for m in middle)
    close = rng.choice(_CLOSE_MOVES)
    prefer_n = rng.sample(_NOUNS, 2)
    avoid_n = rng.sample([n for n in _NOUNS if n not in prefer_n], 2)
    prefer_v = rng.sample(_VERBS, 2)
    sentences = rng.choice([3, 4, 4, 5, 5, 6])

    instruction = (
        f'Write ONE paragraph of 80 to 130 words in exactly {sentences} sentences.\n'
        f'OPENING: {_OPEN_MOVES[opener]}\n'
        f'THEN cover, in this order: {order}.\n'
        f'ENDING: {close}\n'
        f'RHYTHM: {rng.choice(_RHYTHMS)}\n'
        f'TONE: {rng.choice(_TONES)}.\n'
        f'WORDS: prefer "{prefer_n[0]}" or "{prefer_n[1]}" for the experience and '
        f'"{prefer_v[0]}" or "{prefer_v[1]}" as the main verb; avoid the words '
        f'"{avoid_n[0]}" and "{avoid_n[1]}". State your name exactly once, spelled exactly as in STUDENT NAME.'
    )

    ban = [
        f'[uniqueness-seed: {rng.randint(100000, 999999)}]',
        'BANNED PHRASES: ' + '; '.join(f'"{p}"' for p in STOCK_PHRASES) + '.',
        'Never close with "The work was carried out under the support and supervision of the staff" '
        'or any close paraphrase of it.',
    ]
    if previous_intro:
        words = previous_intro.split()
        sents = [s.strip()[:80] for s in re.split(r'[.!?]', previous_intro) if len(s.strip()) > 15][:4]
        ban.append(
            f'REGENERATION: the previous draft began "{" ".join(words[:7])}". Your new draft must '
            f'begin with completely different words and a different sentence structure. Do not reuse '
            f'any of: {" | ".join(sents) or "(none)"}')
    recent = [r.get('open') for r in _load()[-8:] if r.get('open')]
    if recent:
        ban.append('Other students\' reports already begin like this; do NOT begin similarly: '
                   + ' | '.join(f'"{o}"' for o in recent))

    return {'instruction': instruction, 'extras': '\n'.join(ban),
            'temperature': round(rng.uniform(0.85, 1.0), 2)}


def variety_block(section_key):
    """Light per-call variety for non-intro prose sections."""
    rng = random.Random(secrets.randbits(64))
    return (f'VARIETY [{rng.randint(1000, 9999)}]: tone should be {rng.choice(_TONES)}. '
            f'{rng.choice(_RHYTHMS)} Choose your own sentence openers; never start two sentences '
            f'with the same word, and avoid stock linking phrases.\n')


# ── Local (no-AI) combinatorial introduction ───────────────────────

def _units_phrase(units):
    names = []
    for u in units or []:
        u = (u[0] if isinstance(u, (list, tuple)) else u) or ''
        u = u.strip()
        if not u:
            continue
        names.append('the ' + u + ('' if u.lower().endswith('unit') else ' unit'))
    if not names:
        return ''
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def _list_phrase(items):
    items = [re.sub(r'\.$', '', (i or '').strip()) for i in items if (i or '').strip()]
    items = [i[0].lower() + i[1:] for i in items][:3]
    return '' if not items else items[0] if len(items) == 1 else \
        ', '.join(items[:-1]) + ' and ' + items[-1]


_T = {
    'identity': ['I am {name}, a {level} {dept} student.',
                 'My name is {name}, and I am studying {dept} at {level}.',
                 'This report is written by {name}, a {level} student of {dept}.',
                 'As a {level} {dept} student, I, {name}, was sent out for clinical practice.'],
    'facility': ['I was attached to {facility}{loc}.',
                 'My placement was at {facility}{loc}.',
                 '{facility}{loc} was the site of my practicum.',
                 'The practicum took me to {facility}{loc}.'],
    'period': ['The attachment ran from {period}.',
               'I spent the period from {period} on the placement.',
               'My time there extended from {period}.'],
    'units': ['I worked in {units}.',
              'Over this time I moved through {units}.',
              'My duties took me through {units}.'],
    'competency': ['The work focused on {comps}.',
                   'I concentrated on practical areas such as {comps}.',
                   'Through it, I practised {comps}.'],
    'bridge': ['The practicum linked what I had learnt in class to real hospital work.',
               'The placement showed me how lecture-room knowledge is used in the records room and on the wards.'],
    'close': ['The staff supervised and supported my work throughout.',
              'I am grateful to the staff for their guidance and supervision.',
              'Throughout, I worked under the guidance of the facility staff.',
              'The staff answered my questions and supervised me at every step.'],
}


def local_intro(facts, previous_intro='', ignore=()):
    """
    facts: dict(name, level, dept, facility, location, period, units, competencies)
    units: list of names (or (name, days) pairs); competencies: list of strings.
    """
    best = ''
    for _ in range(8):
        rng = random.Random(secrets.randbits(64))
        loc = f" in {facts['location']}" if facts.get('location') else ''
        fill = dict(
            name=facts.get('name', ''), level=facts.get('level', ''),
            dept=facts.get('dept', ''), facility=facts.get('facility', ''),
            loc=loc, period=facts.get('period', ''),
            units=_units_phrase(facts.get('units')),
            comps=_list_phrase(facts.get('competencies') or []),
        )
        keys = [k for k in _MID_FACTS if fill.get({'identity': 'name', 'facility': 'facility',
                'period': 'period', 'units': 'units', 'competency': 'comps'}[k])]
        if not keys:
            continue
        first = rng.choice([k for k in keys if k in ('identity', 'facility', 'period', 'units')] or keys)
        rest = [k for k in keys if k != first]
        rng.shuffle(rest)
        seq = [first] + rest
        if rng.random() < 0.5:
            seq.append('bridge')
        seq.append('close')
        text = ' '.join(rng.choice(_T[k]).format(**fill) for k in seq)
        if not best:
            best = text
        if not issues(text, previous_intro, ignore):
            return text
    return best