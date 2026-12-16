# apps/accounts/onboarding.py  (NEW FILE)
#
# PHASE 1 — school-first onboarding:
#   Step 1  school entry (smart autocomplete, auto-adds new schools)
#   Step 2  purpose picker (5 cards)
#   Step 3  register (school + purpose are saved on the new user)
#
# State lives in the session:  ob_school_id, ob_purpose, ob_created_id

import difflib
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from apps.reports.models import SchoolProfile, normalize_school_name

from .forms import RegistrationForm
from .views import link_ambassador_referral

logger = logging.getLogger(__name__)

SESSION_SCHOOL = 'ob_school_id'
SESSION_PURPOSE = 'ob_purpose'
SESSION_CREATED = 'ob_created_id'
SESSION_CREATED_COUNT = 'ob_created_count'

# Inline SVG paths (24x24, stroke icons). Trusted constants, rendered with |safe.
PURPOSES = [
    {
        'slug': 'practicum',
        'label': 'Practicum support',
        'desc': 'Daily logs, attachments and practicum reports',
        'icon': (
            '<path d="M4.8 2.3A.3.3 0 1 0 5 2H4a2 2 0 0 0-2 2v5a6 6 0 0 0 6 6 6 6 0 0 0 6-6V4a2 2 0 0 0-2-2h-1a.2.2 0 1 0 .3.3"/>'
            '<path d="M8 15v1a6 6 0 0 0 6 6 6 6 0 0 0 6-6v-4"/><circle cx="20" cy="10" r="2"/>'
        ),
    },
    {
        'slug': 'study',
        'label': 'Studying & revision',
        'desc': 'Notes, questions and exam revision help',
        'icon': (
            '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>'
            '<path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>'
        ),
    },
    {
        'slug': 'academics',
        'label': 'Academics',
        'desc': 'Coursework and class support',
        'icon': '<path d="M22 10L12 5 2 10l10 5 10-5z"/><path d="M6 12v5c3 2 9 2 12 0v-5"/>',
    },
    {
        'slug': 'reports',
        'label': 'Reports & presentations',
        'desc': 'Build polished reports and slide decks',
        'icon': '<path d="M2 3h20"/><path d="M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3"/><path d="m7 21 5-5 5 5"/>',
    },
    {
        'slug': 'assignments',
        'label': 'Assignments',
        'desc': 'Draft, structure and polish assignments',
        'icon': (
            '<rect x="8" y="2" width="8" height="4" rx="1"/>'
            '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
            '<path d="M9 12h6M9 16h4"/>'
        ),
    },
]
PURPOSE_SLUGS = {p['slug'] for p in PURPOSES}


# ============================================================
# Helpers
# ============================================================

def _session_school(request):
    sid = request.session.get(SESSION_SCHOOL)
    if not sid:
        return None
    school = SchoolProfile.objects.filter(pk=sid, is_active=True).first()
    if school is None:
        request.session.pop(SESSION_SCHOOL, None)
    return school


def _session_purpose(request):
    slug = request.session.get(SESSION_PURPOSE) or ''
    return slug if slug in PURPOSE_SLUGS else ''


def _clear_onboarding(request):
    for key in (SESSION_SCHOOL, SESSION_PURPOSE, SESSION_CREATED, SESSION_CREATED_COUNT):
        request.session.pop(key, None)


def _render_step(request, step, form=None):
    school = _session_school(request)
    purpose = _session_purpose(request)
    purpose_obj = next((p for p in PURPOSES if p['slug'] == purpose), None)
    return render(request, 'accounts/onboarding.html', {
        'step': step,
        'school': school,
        'purpose': purpose,
        'purpose_obj': purpose_obj,
        'purposes': PURPOSES,
        'form': form or RegistrationForm(),
    })


def _tidy_school_name(raw):
    name = ' '.join((raw or '').split())
    return name.title() if name == name.lower() else name


def _close_match(norm):
    """Nearest existing school name (>= 85% similar), or None."""
    rows = list(SchoolProfile.objects.filter(is_active=True).values_list('id', 'normalized_name'))
    names = [n for _, n in rows]
    hit = difflib.get_close_matches(norm, names, n=1, cutoff=0.85)
    if not hit:
        return None
    school_id = next(i for i, n in rows if n == hit[0])
    return SchoolProfile.objects.filter(pk=school_id).first()


def _select_school(request, school, created=False):
    request.session[SESSION_SCHOOL] = school.pk
    if created:
        request.session[SESSION_CREATED] = school.pk
    return JsonResponse({
        'ok': True,
        'school': {'id': school.pk, 'name': school.name},
        'next': reverse('onboarding_purpose'),
    })


def _school_error(message, status=400):
    return JsonResponse({'ok': False, 'error': message}, status=status)


# ============================================================
# Step 1 — school
# ============================================================

@never_cache
@ensure_csrf_cookie
def onboarding_school(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'POST':
        return _handle_school_post(request)
    return _render_step(request, 1)


def _handle_school_post(request):
    raw = ' '.join((request.POST.get('name') or '').split())
    school_id = (request.POST.get('school_id') or '').strip()
    confirm_new = request.POST.get('confirm_new') == '1'

    # A suggestion was tapped → use it directly.
    if school_id.isdigit():
        school = SchoolProfile.objects.filter(pk=int(school_id), is_active=True).first()
        if school:
            return _select_school(request, school)

    if len(raw) < 3:
        return _school_error('Please type your school name (at least 3 letters).')
    if len(raw) > 200:
        return _school_error('That name is too long. Please shorten it.')
    if not any(ch.isalpha() for ch in raw):
        return _school_error('Please enter a real school name.')

    norm = normalize_school_name(raw)

    existing = SchoolProfile.objects.filter(normalized_name=norm, is_active=True).first()
    if existing:
        return _select_school(request, existing)

    if not confirm_new:
        close = _close_match(norm)
        if close:
            return JsonResponse({
                'ok': False,
                'did_you_mean': {'id': close.pk, 'name': close.name},
                'typed': raw,
            })

    limit = getattr(settings, 'ONBOARDING_MAX_NEW_SCHOOLS_PER_SESSION', 3)
    made = int(request.session.get(SESSION_CREATED_COUNT, 0))
    if made >= limit:
        return _school_error('Too many new schools added from this device. Please pick one from the list.', 429)

    school = SchoolProfile.objects.create(
        name=_tidy_school_name(raw),
        is_verified=False,   # an admin reviews new schools later
        is_active=True,
    )
    request.session[SESSION_CREATED_COUNT] = made + 1
    logger.info('New unverified school added via onboarding: %s (id=%s)', school.name, school.pk)
    return _select_school(request, school, created=True)


@require_GET
def school_suggest(request):
    """Live suggestions for the school entry box."""
    q = normalize_school_name(request.GET.get('q', ''))[:100]
    if not q:
        return JsonResponse({'results': [], 'exact': False})

    base = SchoolProfile.objects.filter(is_active=True)
    results = list(base.filter(Q(normalized_name__startswith=q) | Q(short_code__iexact=q)).order_by('name')[:8])
    if len(results) < 8:
        seen = [s.pk for s in results]
        results += list(
            base.filter(normalized_name__contains=q).exclude(pk__in=seen).order_by('name')[: 8 - len(results)]
        )

    if not results and len(q) >= 3:
        rows = list(base.values_list('id', 'normalized_name'))
        hits = difflib.get_close_matches(q, [n for _, n in rows], n=5, cutoff=0.6)
        ids = [i for i, n in rows if n in hits]
        results = list(base.filter(pk__in=ids).order_by('name'))

    return JsonResponse({
        'results': [
            {'id': s.pk, 'name': s.name, 'short_code': s.short_code, 'verified': s.is_verified}
            for s in results
        ],
        'exact': any(s.normalized_name == q for s in results),
    })


# ============================================================
# Step 2 — purpose
# ============================================================

@never_cache
@ensure_csrf_cookie
def onboarding_purpose(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    school = _session_school(request)

    if request.method == 'POST':
        if school is None:
            return JsonResponse(
                {'ok': False, 'error': 'Please choose your school first.', 'next': reverse('onboarding_school')},
                status=400,
            )
        slug = (request.POST.get('purpose') or '').strip()
        if slug not in PURPOSE_SLUGS:
            return JsonResponse({'ok': False, 'error': 'Please pick one of the options.'}, status=400)
        request.session[SESSION_PURPOSE] = slug
        return JsonResponse({'ok': True, 'next': reverse('onboarding_register')})

    if school is None:
        return redirect('onboarding_school')
    return _render_step(request, 2)


# ============================================================
# Step 3 — register
# ============================================================

def _after_register_url(purpose):
    # Practicum users go straight to setting up their attachment.
    if purpose == 'practicum':
        return 'start_attachment'
    return 'dashboard'


@never_cache
@ensure_csrf_cookie
def onboarding_register(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    school = _session_school(request)
    if school is None:
        return redirect('onboarding_school')
    purpose = _session_purpose(request)
    if not purpose:
        return redirect('onboarding_purpose')

    if request.method == 'POST':
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            user.school = school
            user.onboarding_purpose = purpose
            user.onboarding_completed = True
            user.save(update_fields=['school', 'onboarding_purpose', 'onboarding_completed'])

            # The person who typed in a brand-new school is recorded as its creator.
            if request.session.get(SESSION_CREATED) == school.pk and school.created_by_id is None:
                school.created_by = user
                school.save(update_fields=['created_by'])

            link_ambassador_referral(user, form.cleaned_data.get('referral_code'))

            _clear_onboarding(request)
            login(request, user)
            messages.success(request, f'Welcome to {school.name}!')
            return redirect(_after_register_url(purpose))
        return _render_step(request, 3, form=form)

    return _render_step(request, 3)


def onboarding_clear(request):
    _clear_onboarding(request)
    return redirect('onboarding_school')