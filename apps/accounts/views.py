import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes, force_str
from django.utils.html import strip_tags
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie

from .forms import (
    PasswordResetConfirmForm,
    PasswordResetRequestForm,
    ProfileForm,
    RegistrationForm,
)
from .models import User

logger = logging.getLogger(__name__)


# ============================================================
# Registration
# ============================================================

def link_ambassador_referral(user, referral_code):
    """Link a newly registered user to the ambassador who referred them, if any."""
    referral_code = (referral_code or '').strip().upper()
    if not referral_code:
        return

    from apps.ambassadors.models import Ambassador, Referral

    try:
        amb = Ambassador.objects.get(
            referral_code=referral_code,
            is_active=True,
        )

        Referral.objects.create(
            ambassador=amb,
            referred_user=user,
            referral_code_used=referral_code,
        )

        logger.info(
            'User %s registered with ambassador code %s',
            user.username,
            referral_code,
        )

    except Ambassador.DoesNotExist:
        logger.warning(
            'Referral code %s passed form validation but no '
            'Ambassador matched at signup time.',
            referral_code,
        )


@never_cache
def register(request):
    """
    Old registration URL. Registration now starts with the school-first
    onboarding flow (school → purpose → register), so every "Register"
    link in the app lands on step 1.
    """
    if request.user.is_authenticated:
        return redirect('dashboard')
    return redirect('onboarding_school')


# ============================================================
# Profile page
# ============================================================

@login_required
@never_cache
@ensure_csrf_cookie
def profile(request):
    """
    View and edit the user's own profile.

    Editable:
        username, name, email, phone, level, index_number.

    Department remains admin-only for non-staff users.
    The school is shown read-only (it is chosen during sign-up).

    Also displays the user's subscription information.
    """
    from apps.payments.models import get_subscription
    from apps.core.school import school_names

    if request.method == 'POST':
        form = ProfileForm(
            request.POST,
            instance=request.user,
            user=request.user,
        )

        if form.is_valid():
            form.save()
            messages.success(
                request,
                'Your profile has been updated.',
            )
            return redirect('profile')

    else:
        form = ProfileForm(
            instance=request.user,
            user=request.user,
        )

    # Retrieve the user's subscription.
    # Returns None if the user has never subscribed.
    subscription = get_subscription(request.user)

    # Determine the subscription status for display.
    if subscription is None:
        subscription_status = 'unsubscribed'
    elif subscription.is_currently_active:
        subscription_status = 'subscribed'
    else:
        subscription_status = subscription.status

    # Phase 2: the user's school, shown read-only on the profile page.
    profile_school = getattr(request.user, 'school', None)

    context = {
        'form': form,
        'subscription': subscription,
        'subscription_status': subscription_status,
        'profile_school': profile_school,
        'profile_school_names': school_names(profile_school),
        'onboarding_purpose': getattr(request.user, 'onboarding_purpose', ''),
    }

    return render(
        request,
        'accounts/profile.html',
        context,
    )


# ============================================================
# Contact provider page
# ============================================================

@never_cache
def contact(request):
    """Contact page with Call and WhatsApp buttons for support staff."""
    return render(request, 'accounts/contact.html')


# ============================================================
# Password reset — email link only
# ============================================================

def _school_context(request, user=None):
    """
    School branding for the reset email (logo, name, motto).

    Uses the USER'S OWN school. Falls back to the default school, then to
    any school, then to a neutral name — never to a hardcoded college.
    """

    ctx = {
        'school_name': 'MedPracticum Studio',
        'school_motto': '',
        'school_logo_url': None,
    }

    try:
        from apps.reports.models import SchoolProfile

        school = getattr(user, 'school', None) if user is not None else None
        if school is None:
            school = (
                SchoolProfile.objects.filter(is_default=True).first()
                or SchoolProfile.objects.first()
            )

        if school:
            ctx['school_name'] = school.name or ctx['school_name']
            ctx['school_motto'] = school.motto or ''

            if school.logo:
                ctx['school_logo_url'] = request.build_absolute_uri(
                    school.logo.url
                )

    except Exception:
        logger.exception('Could not load school branding for reset email.')

    return ctx


def _send_email_reset(request, user):
    """Send branded reset-link email. Returns True on success, False on failure."""

    if not user.email:
        logger.warning(
            'Cannot send reset email: %s has no email on file.',
            user.username,
        )
        return False

    # Generate a secure, single-use password reset token.
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)

    path = reverse(
        'password_reset_confirm',
        kwargs={
            'uidb64': uidb64,
            'token': token,
        },
    )

    reset_url = request.build_absolute_uri(path)

    ctx = {
        'user': user,
        'reset_url': reset_url,
        **_school_context(request, user),
    }

    try:
        subject = 'Reset your MedPracticum Studio password'

        html_body = render_to_string(
            'accounts/password_reset_email.html',
            ctx,
        )

        msg = EmailMultiAlternatives(
            subject=subject,
            body=strip_tags(html_body),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[user.email],
        )

        msg.attach_alternative(html_body, 'text/html')
        msg.send(fail_silently=False)

        logger.info(
            'Password reset email sent to %s',
            user.email,
        )

        return True

    except Exception:
        logger.exception(
            'Failed to send reset email to %s',
            user.email,
        )
        return False


@never_cache
@ensure_csrf_cookie
def password_reset_request(request):
    """Step 1 — user enters their email; we email a branded reset link."""

    same_message = (
        'If an account matches that email, we’ve sent a password reset link '
        'to your inbox. Check your spam folder if it doesn’t arrive within '
        'a few minutes.'
    )

    if request.method == 'POST':
        form = PasswordResetRequestForm(request.POST)

        if form.is_valid():
            email = form.cleaned_data['email'].strip()

            user = User.objects.filter(
                email__iexact=email
            ).first()

            if user and user.email:
                _send_email_reset(request, user)

            # Enumeration-safe: same message whether or not account exists.
            messages.success(request, same_message)

            return redirect('password_reset_request')

    else:
        form = PasswordResetRequestForm()

    return render(
        request,
        'accounts/password_reset_request.html',
        {'form': form},
    )


@never_cache
@ensure_csrf_cookie
def password_reset_confirm(request, uidb64, token):
    """Step 2 — user arrives from the emailed link and sets a new password."""

    try:
        user_pk = force_str(
            urlsafe_base64_decode(uidb64)
        )

        user = User.objects.get(pk=user_pk)

    except (
        TypeError,
        ValueError,
        OverflowError,
        User.DoesNotExist,
    ):
        user = None

    # Reject invalid, expired, or already-used tokens.
    if user is None or not default_token_generator.check_token(user, token):
        messages.error(
            request,
            'This reset link is invalid or has expired. '
            'Please request a new one.',
        )
        return redirect('password_reset_request')

    if request.method == 'POST':
        form = PasswordResetConfirmForm(request.POST)

        if form.is_valid():
            user.set_password(
                form.cleaned_data['new_password']
            )
            user.save()

            messages.success(
                request,
                'Your password has been reset. '
                'Please log in with your new password.',
            )

            return redirect('login')

    else:
        form = PasswordResetConfirmForm()

    return render(
        request,
        'accounts/password_reset_confirm.html',
        {
            'form': form,
            'user_display': user.get_short_name() or user.username,
        },
    )