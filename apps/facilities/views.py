# apps/facilities/views.py
"""
Staff-only utility views for the facility profiling pipeline.

They return JSON only — no templates needed. Wire them into config/urls.py
if you want admin access:

    from apps.facilities import views as facility_views

    path('admin-workspace/facilities/pending/',
         facility_views.pending_facilities, name='facility_pending'),
    path('admin-workspace/facilities/<int:facility_id>/profile/',
         facility_views.trigger_profiling, name='facility_trigger_profile'),
    path('admin-workspace/facilities/stats/',
         facility_views.facility_stats, name='facility_stats'),
"""

from django.contrib.admin.views.decorators import staff_member_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .models import Facility
from .profiler import profile_facility


@staff_member_required
def pending_facilities(request):
    """JSON: list every facility currently waiting on AI profiling."""
    qs = Facility.objects.filter(needs_profiling=True).order_by('name')
    return JsonResponse({
        'count': qs.count(),
        'facilities': [
            {
                'id': f.id,
                'name': f.name,
                'source': f.source,
                'created_at': f.created_at.isoformat() if f.created_at else None,
            }
            for f in qs[:200]
        ],
    })


@staff_member_required
@require_POST
def trigger_profiling(request, facility_id):
    """JSON: manually trigger the profiler for one facility (synchronous)."""
    ok = profile_facility(facility_id)
    return JsonResponse({'ok': ok})


@staff_member_required
def facility_stats(request):
    """JSON: quick counts for the admin dashboard."""
    return JsonResponse({
        'total':     Facility.objects.count(),
        'pending':   Facility.objects.filter(needs_profiling=True).count(),
        'suggested': Facility.objects.filter(is_suggested=True).count(),
        'profiled':  Facility.objects.filter(profiled_by_ai=True).count(),
    })