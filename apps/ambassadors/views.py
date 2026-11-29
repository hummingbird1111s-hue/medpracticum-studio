from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .forms import MomoDetailsForm
from .models import Ambassador


@login_required
def referrals(request):
    """Ambassador referral dashboard — shows code, referred users, MoMo setup."""
    if not hasattr(request.user, 'ambassador_profile'):
        messages.error(request, 'Only ambassadors can access the referrals page.')
        return redirect('dashboard')

    amb = request.user.ambassador_profile

    if request.method == 'POST':
        form = MomoDetailsForm(request.POST, instance=amb)
        if form.is_valid():
            form.save()
            messages.success(request, 'Your payout details have been saved.')
            return redirect('referrals')
    else:
        form = MomoDetailsForm(instance=amb)

    referred = amb.referrals.select_related('referred_user').order_by('-created_at')

    return render(request, 'ambassadors/referrals.html', {
        'ambassador': amb,
        'form': form,
        'referred': referred,
        'referred_count': referred.count(),
        'subscribed_count': referred.filter(is_subscribed=True).count(),
    })


@login_required
def admin_ambassadors(request):
    """Staff view: all ambassadors with their balances and MoMo details."""
    if not request.user.is_staff:
        messages.error(request, 'Staff only.')
        return redirect('dashboard')

    ambassadors = (
        Ambassador.objects
        .select_related('user', 'created_by')
        .order_by('-created_at')
    )

    return render(request, 'ambassadors/admin_ambassadors.html', {
        'ambassadors': ambassadors,
        'total_count': ambassadors.count(),
    })