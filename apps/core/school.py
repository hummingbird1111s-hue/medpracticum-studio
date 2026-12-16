# apps/core/school.py  (FULL REPLACEMENT — Phase 2 helpers added)
#
# Resolves "which school is this?" and the wording each output should use.

import logging

logger = logging.getLogger(__name__)


# ============================================================
# Resolving schools
# ============================================================

def get_default_school():
    from apps.reports.models import SchoolProfile
    return (
        SchoolProfile.objects.filter(is_active=True, is_default=True).first()
        or SchoolProfile.objects.filter(is_active=True).order_by('id').first()
    )


def resolve_current_school(request):
    """
    Order: logged-in user's school → school chosen during onboarding
    (session key ob_school_id) → the default school → None.
    Never raises; a missing table (before migrations) just returns None.
    """
    try:
        from apps.reports.models import SchoolProfile

        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and getattr(user, 'school_id', None):
            school = SchoolProfile.objects.filter(pk=user.school_id).first()
            if school:
                return school

        session = getattr(request, 'session', None)
        sid = session.get('ob_school_id') if session is not None else None
        if sid:
            school = SchoolProfile.objects.filter(pk=sid, is_active=True).first()
            if school:
                return school

        return get_default_school()
    except Exception:
        logger.exception('Could not resolve the current school.')
        return None


def school_for_attachment(session):
    """
    The school an attachment's outputs belong to:
    the attachment's own school → its student's school → the default school.
    """
    try:
        school = getattr(session, 'school', None)
        if school is None:
            school = getattr(getattr(session, 'user', None), 'school', None)
        return school or get_default_school()
    except Exception:
        logger.exception('Could not resolve the school for attachment.')
        return None


# ============================================================
# Wording used in printouts and prose
# ============================================================

def is_yamfo(school):
    """The original school keeps its established wording (see school_names)."""
    if school is None:
        return True
    name = (school.name or '').upper()
    return 'COHY' in name or (school.slug or '').startswith('yamfo')


def school_names(school):
    """
    The different ways the same school is written in outputs.

      name      the name as stored
      printout  cover pages, slides, headers   ("College of Health, Yamfo")
      prose     inside sentences               ("the College of Health, Yamfo")
      formal    declarations                   ("Yamfo College of Health")
      short     the short code                 ("COHY")
      motto     the motto, if any

    Yamfo keeps the exact wording its reports always used, so its
    printouts do not change. Every other school uses its own name.
    """
    if school is None or is_yamfo(school):
        return {
            'name': getattr(school, 'name', '') or 'Yamfo College of Health (COHY)',
            'printout': 'College of Health, Yamfo',
            'prose': 'the College of Health, Yamfo',
            'formal': 'Yamfo College of Health',
            'short': getattr(school, 'short_code', '') or 'COHY',
            'motto': getattr(school, 'motto', '') or '',
        }
    name = school.name
    return {
        'name': name,
        'printout': name,
        'prose': name,
        'formal': name,
        'short': school.short_code or name,
        'motto': school.motto or '',
    }