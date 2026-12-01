# apps/facilities/profiler.py
"""
AI Facility Profiler.

When a student creates a facility that isn't in the system yet, the form
saves it with needs_profiling=True. This module fills in the missing
fields (departments, services, background, vision, organogram, location)
via the same AI client the report drafter uses.

The profiler is triggered in two ways:
  1. Immediately after form.save(), via profiler.schedule(pk) — which
     spawns a daemon thread AFTER the current transaction commits.
  2. Synchronously on the next report build, from ai_drafting._build_context
     — a safety net in case the background thread never ran.

Both paths are idempotent: once needs_profiling=False, no more calls.
"""

import json
import logging
import re
import threading

from django.db import transaction
from django.utils import timezone

from .models import Facility

logger = logging.getLogger(__name__)


# ── Fields the profiler will fill (only if currently empty) ────────
_PROFILE_FIELDS = (
    ('facility_type',           'facility_type'),
    ('region',                  'region'),
    ('district',                'district'),
    ('town',                    'town'),
    ('ownership',               'ownership'),
    ('history_and_background',  'history_and_background'),
    ('vision_mission',          'vision_mission'),
    ('organogram_description',  'organogram_description'),
    ('departments_text',        'departments_text'),
    ('services_offered_text',   'services_offered_text'),
)

# The three metadata fields we always write on a "definitive answer"
_METADATA_FIELDS = ('profiled_at', 'profiled_by_ai', 'needs_profiling')


_PROMPT = """\
You are filling in the profile of a Ghanaian health facility for a student
practicum report system. The facility name is:

    "{name}"

Return a single JSON object with exactly these keys (all values must be
plain strings, no markdown, no code fences):

- "facility_type": one of "Teaching Hospital", "Regional Hospital",
  "District Hospital", "Polyclinic", "Health Centre", "CHPS Compound",
  or "Other". Use "" if unknown.
- "region":  the region in Ghana (e.g. "Upper East Region"). Use "" if unknown.
- "district": the district. Use "" if unknown.
- "town": the town or city. Use "" if unknown.
- "ownership": one of "Government", "CHAG (Mission)", "Private",
  "Quasi-Government". Use "" if unknown.
- "history_and_background": 3-5 sentences.
- "vision_mission": vision and mission combined, 2-4 sentences.
- "organogram_description": 3-6 sentences describing the structure.
- "departments_text": departments, one per line, no dashes, no bullets.
- "services_offered_text": medical/administrative services, one per line,
  no dashes, no bullets.

Be conservative. If you do not know a fact with confidence, return an
empty string for that field. NEVER invent a district or region. If the
facility does not exist or you cannot identify it, return:

{{"facility_type":"","region":"","district":"","town":"","ownership":"",
"history_and_background":"","vision_mission":"","organogram_description":"",
"departments_text":"","services_offered_text":""}}

Return ONLY the JSON object, nothing else.
"""


# ── JSON parsing (handles code fences + stray text) ────────────────

def _parse_json_safe(text):
    if not text:
        return None
    raw = text.strip()

    # Strip ```json ... ``` or ``` ... ```
    raw = re.sub(r'^```(?:json)?\s*', '', raw, flags=re.IGNORECASE)
    raw = re.sub(r'\s*```$', '', raw)

    try:
        return json.loads(raw)
    except Exception:
        pass

    # Fallback: find the first { ... last }
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


# ── AI call ────────────────────────────────────────────────────────

def _call_ai_for_facility(name):
    """Ask the AI for a facility profile. Returns dict or None."""
    try:
        from apps.reports.ai_drafting import _call_ai
    except Exception:
        logger.exception('Could not import ai_drafting._call_ai')
        return None

    prompt = _PROMPT.format(name=name)
    try:
        reply = _call_ai(prompt, max_tokens=1200, temperature=0.2)
    except Exception:
        logger.exception('AI profiler call raised for %r', name)
        return None

    if not reply:
        logger.warning('AI profiler returned nothing for %r', name)
        return None

    data = _parse_json_safe(reply)
    if not isinstance(data, dict):
        logger.warning('AI profiler returned non-dict for %r: %r', name, reply[:200])
        return None
    return data


# ── Apply the profile ──────────────────────────────────────────────

def _apply_profile(facility, data):
    """
    Write the AI's fields into the facility — but only fields that are
    currently EMPTY (never overwrite real data). Always marks the
    facility as profiled so we do not retry forever.
    """
    if not data:
        return False

    updates = {}
    for field, key in _PROFILE_FIELDS:
        raw = data.get(key)
        value = raw.strip() if isinstance(raw, str) else ''
        if not value:
            continue
        existing = (getattr(facility, field) or '').strip()
        if existing:
            continue  # never overwrite
        updates[field] = value

    data_filled = bool([k for k in updates if k not in _METADATA_FIELDS])

    updates['profiled_at'] = timezone.now()
    updates['profiled_by_ai'] = data_filled
    updates['needs_profiling'] = False

    try:
        Facility.objects.filter(pk=facility.pk).update(**updates)
    except Exception:
        logger.exception('Could not update facility %s after profiling', facility.pk)
        return False

    logger.info(
        'Profiled facility %s (%r): %d field(s) filled',
        facility.pk, facility.name, len(updates) - len(_METADATA_FIELDS),
    )
    return data_filled


# ── Public API ─────────────────────────────────────────────────────

def profile_facility(facility_id):
    """
    Synchronous profiler. Safe to call from anywhere.
    Returns True if new data was written, False otherwise.
    """
    try:
        facility = Facility.objects.get(pk=facility_id)
    except Facility.DoesNotExist:
        logger.warning('profile_facility: facility %s no longer exists', facility_id)
        return False

    if not facility.needs_profiling and facility.profiled_at:
        return False

    data = _call_ai_for_facility(facility.name)
    if not data:
        # Do not flip needs_profiling — let a later build retry.
        return False

    return _apply_profile(facility, data)


def schedule(facility_id):
    """
    Fire-and-forget. Spawns a daemon thread AFTER the current DB
    transaction commits (or immediately if there is no transaction).
    Never raises, never blocks the request.
    """
    def _spawn():
        try:
            t = threading.Thread(
                target=profile_facility,
                args=(facility_id,),
                daemon=True,
                name=f'facility-profiler-{facility_id}',
            )
            t.start()
        except Exception:
            logger.exception('Could not spawn facility profiler thread for %s', facility_id)

    try:
        transaction.on_commit(_spawn)
    except Exception:
        # If on_commit is unavailable (unlikely), run immediately.
        _spawn()