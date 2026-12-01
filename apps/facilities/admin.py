# apps/facilities/admin.py

from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html

from .models import Facility
from .profiler import profile_facility


@admin.register(Facility)
class FacilityAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'facility_type', 'region', 'district',
        'profiling_badge', 'source_badge', 'is_verified', 'updated_at',
    )
    list_filter = (
        'needs_profiling', 'profiled_by_ai', 'is_suggested',
        'source', 'is_verified', 'region',
    )
    search_fields = ('name', 'region', 'district', 'town', 'facility_type')
    readonly_fields = (
        'created_at', 'updated_at', 'profiled_at',
        'profiled_by_ai', 'needs_profiling',
    )
    ordering = ('name',)
    list_per_page = 50

    fieldsets = (
        ('Basic information', {
            'fields': ('name', 'facility_type', 'region', 'district', 'town',
                       'ownership', 'is_verified'),
        }),
        ('Profile (used in reports)', {
            'fields': ('history_and_background', 'vision_mission',
                       'organogram_description',
                       'departments_text', 'services_offered_text'),
        }),
        ('AI profiling state', {
            'fields': ('source', 'is_suggested', 'needs_profiling',
                       'profiled_by_ai', 'profiled_at',
                       'created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
        ('Other', {
            'fields': ('date_expiry',),
            'classes': ('collapse',),
        }),
    )

    actions = ['action_reprofile', 'action_mark_verified']

    @admin.display(description='Profiling')
    def profiling_badge(self, obj):
        if obj.needs_profiling:
            return format_html(
                '<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
                'background:#fef3c7;color:#92400e;font-size:11px;font-weight:700;">'
                '⏳ Pending</span>'
            )
        if obj.profiled_by_ai:
            when = obj.profiled_at.strftime('%d %b %Y') if obj.profiled_at else ''
            return format_html(
                '<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
                'background:#d1fae5;color:#065f46;font-size:11px;font-weight:700;" '
                'title="{}">✅ AI {}</span>',
                when, when,
            )
        return format_html(
            '<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
            'background:#e5e7eb;color:#374151;font-size:11px;font-weight:700;">'
            '— Manual</span>'
        )

    @admin.display(description='Source')
    def source_badge(self, obj):
        colours = {
            Facility.SOURCE_SEED: ('#dbeafe', '#1e40af', '🌱 Seed'),
            Facility.SOURCE_USER: ('#fef3c7', '#92400e', '👤 User'),
            Facility.SOURCE_AI:   ('#ede9fe', '#5b21b6', '🤖 AI'),
        }
        bg, fg, label = colours.get(obj.source, ('#e5e7eb', '#374151', obj.source or '—'))
        return format_html(
            '<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
            'background:{};color:{};font-size:11px;font-weight:700;">{}</span>',
            bg, fg, label,
        )

    @admin.action(description='🔄 Re-profile selected facilities with AI')
    def action_reprofile(self, request, queryset):
        success = 0
        failed = 0
        for facility in queryset:
            # Force a fresh profiling pass regardless of state
            Facility.objects.filter(pk=facility.pk).update(
                needs_profiling=True, profiled_at=None,
            )
            ok = profile_facility(facility.pk)
            if ok:
                success += 1
            else:
                failed += 1

        if success:
            self.message_user(
                request,
                f'✅ Profiled {success} facility(ies) successfully.',
                messages.SUCCESS,
            )
        if failed:
            self.message_user(
                request,
                f'⚠️ {failed} facility(ies) could not be profiled — the AI '
                f'service is unavailable. They remain marked as pending and '
                f'will be retried automatically on the next attachment.',
                messages.WARNING,
            )

    @admin.action(description='✔️ Mark selected facilities as verified')
    def action_mark_verified(self, request, queryset):
        count = queryset.update(is_verified=True, updated_at=timezone.now())
        self.message_user(request, f'{count} facility(ies) marked verified.')