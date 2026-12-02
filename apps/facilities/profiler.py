# apps/facilities/profiler.py
"""
AI Facility Profiler (v2: web-grounded, retry-safe).

What changed vs v1
------------------
* STAGE 1 researches the facility on the live web (Gemini google_search /
  Anthropic web_search / OpenAI web_search) instead of asking a chat model
  to recall it from memory.
* STAGE 2 turns the research notes into the JSON profile (no search, low temp).
* An EMPTY answer no longer marks the facility as profiled. It keeps
  needs_profiling=True and is retried after RETRY_AFTER.
* Existing thin facilities (user/AI-created, missing history/departments/
  services) are re-profiled automatically, so facilities that v1 wrongly
  closed (e.g. Diaso Health Centre) heal themselves.
* Region is stored WITHOUT the word "Region" (the report adds it), which fixes
  "Upper East Region Region".
* A cache lock stops two threads profiling the same facility at once.

Settings:
  REPORT_PROFILER_ALLOW_TYPICAL (default True): when the web has nothing on a
      small facility, fill departments/services with the standard set for its
      facility type and mark the facility is_verified=False.
"""

import json
import logging
import re
import threading
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .models import Facility

logger = logging.getLogger(__name__)

RETRY_AFTER = timedelta(minutes=30)
LOCK_SECONDS = 300

_PROFILE_FIELDS = (
    'facility_type', 'region', 'district', 'town', 'ownership',
    'history_and_background', 'vision_mission', 'organogram_description',
    'departments_text', 'services_offered_text',
)
_CONTENT_FIELDS = (
    'history_and_background', 'vision_mission', 'organogram_description',
    'departments_text', 'services_offered_text',
)

_RESEARCH_PROMPT = """\
Use web search to research this Ghanaian health facility for a student
practicum report.

Facility name as typed by the student: "{name}"
Known so far: {known}

Search for the name together with "Ghana", and try variants (Health Centre /
Health Center / Hospital / CHPS, nearby town, district, Ghana Health Service,
GHS, Ministry of Health, facility lists, news pages).

Collect, with the source of each fact:
1. Facility type, ownership, region, district, town.
2. History and background (when it started, who runs it, upgrades, population served).
3. Vision and mission, if published.
4. Departments / units / wards / clinics it runs.
5. Services it offers (OPD, antenatal, immunisation, laboratory, NHIS, etc.).
6. Management structure (e.g. Medical Superintendent, Physician Assistant in charge,
   Health Centre Manager, Municipal/District Health Directorate above it).

Rules: report only what the pages say. For anything you could not find, write
"NOT FOUND". Do not guess. Write plain notes, no markdown tables.
"""

_STRUCTURE_PROMPT = """\
You are filling the profile of a Ghanaian health facility for a student
practicum report system.

Facility name: "{name}"
Web research was {grounded}.

--- RESEARCH NOTES ---
{notes}
--- END NOTES ---

Return ONE JSON object with exactly these keys. Every value is a plain string
(no markdown, no code fences, no dashes or bullets):

- "facility_type": one of "Teaching Hospital", "Regional Hospital",
  "District Hospital", "Polyclinic", "Health Centre", "CHPS Compound", "Other".
  "" if unknown.
- "region": Ghana region WITHOUT the word "Region" (e.g. "Upper East"). "" if unknown.
- "district": district or municipal. "" if unknown.
- "town": town or city. "" if unknown.
- "ownership": one of "Government", "CHAG (Mission)", "Private", "Quasi-Government". "" if unknown.
- "history_and_background": 3 to 6 sentences from the notes. If the notes have no
  history, write 1 or 2 sentences stating only the type, location and role of the
  facility. NEVER invent dates, founders or numbers.
- "vision_mission": from the notes only. "" if not found.
- "organogram_description": 3 to 6 sentences on the management structure from the
  notes. {typical_structure}
- "departments_text": departments or units, one per line.
- "services_offered_text": services, one per line.
- "confidence": "sourced" if departments and services come from the notes,
  "typical" if you used the standard set below, "none" if nothing was usable.

{typical_rule}

Never invent a district or region. Return ONLY the JSON object.
"""

_TYPICAL_ON = (
    "If the notes do not list departments or services AND facility_type is known, "
    "fill them with the standard set a Ghana Health Service facility of that type "
    "normally runs (for a Health Centre: Out-Patient Department, Records and "
    "Registration, Maternal and Child Health, Antenatal and Postnatal Care, "
    "Immunisation, Family Planning, Laboratory, Pharmacy or Dispensary, Public "
    "Health and Disease Control, Nutrition, NHIS Claims). Set confidence to "
    "\"typical\". Do not add specialist units the type would not have."
)
_TYPICAL_OFF = "If the notes do not list departments or services, leave them empty."


# ── JSON parsing ───────────────────────────────────────────────────

def _parse_json_safe(text):
    if not text:
        return None
    raw = text.strip()
    raw = re.sub(r'^```(?:json)?\s*', '', raw, flags=re.IGNORECASE)
    raw = re.sub(r'\s*```$', '', raw)
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


# ── AI stages ──────────────────────────────────────────────────────

def _known_summary(facility):
    bits = []
    for label, attr in (('type', 'facility_type'), ('region', 'region'),
                        ('district', 'district'), ('town', 'town')):
        v = (getattr(facility, attr, '') or '').strip()
        if v:
            bits.append(f'{label}: {v}')
    return '; '.join(bits) or 'nothing (only the name)'


def _research(facility):
    from apps.reports import ai_search
    prompt = _RESEARCH_PROMPT.format(name=facility.name, known=_known_summary(facility))
    try:
        return ai_search.search_research(prompt, max_tokens=2200, temperature=0.2)
    except Exception:
        logger.exception('Facility research raised for %r', facility.name)
        return None, 0


def _structure(facility, notes, n_sources):
    from apps.reports.ai_drafting import _call_ai
    allow_typical = getattr(settings, 'REPORT_PROFILER_ALLOW_TYPICAL', True)
    prompt = _STRUCTURE_PROMPT.format(
        name=facility.name,
        grounded=(f'grounded in {n_sources} web source(s)' if n_sources
                  else 'NOT grounded in any web page (low confidence)'),
        notes=(notes or 'NOT FOUND')[:6000],
        typical_structure=('' if allow_typical else ''),
        typical_rule=_TYPICAL_ON if allow_typical else _TYPICAL_OFF,
    )
    try:
        reply = _call_ai(prompt, max_tokens=1600, temperature=0.2)
    except Exception:
        logger.exception('Facility structuring raised for %r', facility.name)
        return None
    data = _parse_json_safe(reply)
    return data if isinstance(data, dict) else None


# ── Apply ──────────────────────────────────────────────────────────

def _clean_value(field, value):
    value = (value or '').strip()
    if field == 'region':
        value = re.sub(r'\s*region\s*$', '', value, flags=re.IGNORECASE).strip()
    if field in ('departments_text', 'services_offered_text'):
        lines = [re.sub(r'^\s*[-*\u2022\d.)]+\s*', '', l).strip() for l in value.splitlines()]
        value = '\n'.join(l for l in lines if l)
    return value


def _is_thin(facility):
    return not all((getattr(facility, f, '') or '').strip() for f in
                   ('history_and_background', 'departments_text', 'services_offered_text'))


def _apply_profile(facility, data):
    """Fill EMPTY fields only. Returns True when content was written."""
    if not data:
        return False

    updates = {}
    for field in _PROFILE_FIELDS:
        raw = data.get(field)
        value = _clean_value(field, raw if isinstance(raw, str) else '')
        if not value:
            continue
        if (getattr(facility, field) or '').strip():
            continue
        updates[field] = value

    wrote_content = any(f in updates for f in _CONTENT_FIELDS)
    now = timezone.now()
    updates['profiled_at'] = now           # also acts as "last attempt" for throttling

    if wrote_content:
        updates['profiled_by_ai'] = True
        updates['needs_profiling'] = False
        if str(data.get('confidence', '')).lower() != 'sourced':
            updates['is_verified'] = False
    # else: leave needs_profiling as it is so a later build retries.

    try:
        Facility.objects.filter(pk=facility.pk).update(**updates)
    except Exception:
        logger.exception('Could not update facility %s after profiling', facility.pk)
        return False

    logger.info('Profiled facility %s (%r): wrote=%s fields=%s confidence=%s',
                facility.pk, facility.name, wrote_content,
                [k for k in updates if k in _PROFILE_FIELDS], data.get('confidence'))
    return wrote_content


# ── Public API ─────────────────────────────────────────────────────

def profile_facility(facility_id, force=False):
    """Synchronous profiler. True if new content was written."""
    try:
        facility = Facility.objects.get(pk=facility_id)
    except Facility.DoesNotExist:
        logger.warning('profile_facility: facility %s no longer exists', facility_id)
        return False

    eligible = facility.needs_profiling or (
        facility.source != Facility.SOURCE_SEED and _is_thin(facility))
    if not force and not eligible:
        return False
    if (not force and facility.profiled_at
            and timezone.now() - facility.profiled_at < RETRY_AFTER):
        return False

    lock_key = f'facility-profiling-{facility_id}'
    if not cache.add(lock_key, 1, LOCK_SECONDS):
        return False                       # another worker is already on it
    try:
        notes, n_sources = _research(facility)
        data = _structure(facility, notes, n_sources)
        if not data:
            Facility.objects.filter(pk=facility.pk).update(profiled_at=timezone.now())
            return False
        return _apply_profile(facility, data)
    finally:
        cache.delete(lock_key)


def ensure_profiled(facility):
    """Blocking safety net for the report build. Returns the refreshed facility."""
    if facility is None:
        return facility
    try:
        if profile_facility(facility.pk):
            facility.refresh_from_db()
    except Exception:
        logger.exception('ensure_profiled failed for %s', getattr(facility, 'pk', '?'))
    return facility


def schedule(facility_id):
    """Fire-and-forget daemon thread after the current transaction commits."""
    def _spawn():
        try:
            threading.Thread(target=profile_facility, args=(facility_id,),
                             daemon=True, name=f'facility-profiler-{facility_id}').start()
        except Exception:
            logger.exception('Could not spawn facility profiler thread for %s', facility_id)
    try:
        transaction.on_commit(_spawn)
    except Exception:
        _spawn()