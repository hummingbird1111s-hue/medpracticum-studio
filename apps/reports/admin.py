from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count

from .models import FormatProfile, GeneratedReport, ReportFormatSample, SchoolProfile


@admin.register(SchoolProfile)
class SchoolProfileAdmin(admin.ModelAdmin):
    """
    Schools. Students can type in a new school while signing up; those
    arrive here UNVERIFIED (shown first). Use the actions to verify them,
    or merge duplicates (e.g. "Korle Bu" and "Korle-Bu Teaching Hospital").
    """
    list_display = (
        'name', 'short_code', 'is_verified', 'is_default', 'is_active',
        'user_count', 'created_by', 'created_at',
    )
    list_filter = ('is_verified', 'is_active', 'is_default')
    search_fields = ('name', 'short_code', 'normalized_name', 'slug')
    ordering = ('is_verified', 'name')   # unverified first
    readonly_fields = ('normalized_name', 'created_at')
    raw_id_fields = ('created_by',)
    actions = ['mark_verified', 'mark_unverified', 'deactivate', 'merge_selected']

    fieldsets = (
        (None, {'fields': ('name', 'short_code', 'motto', 'logo')}),
        ('Location', {'fields': ('address',)}),
        ('Status', {'fields': ('is_verified', 'is_active', 'is_default')}),
        ('Record', {'fields': ('slug', 'normalized_name', 'created_by', 'created_at')}),
    )

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('created_by')
            .annotate(_user_count=Count('users', distinct=True))
        )

    @admin.display(description='Students', ordering='_user_count')
    def user_count(self, obj):
        return obj._user_count

    # ---- actions ----
    @admin.action(description='Mark selected schools as verified')
    def mark_verified(self, request, queryset):
        n = queryset.update(is_verified=True)
        self.message_user(request, f'{n} school(s) verified.', messages.SUCCESS)

    @admin.action(description='Mark selected schools as unverified')
    def mark_unverified(self, request, queryset):
        n = queryset.update(is_verified=False)
        self.message_user(request, f'{n} school(s) marked unverified.', messages.SUCCESS)

    @admin.action(description='Hide selected schools from the sign-up list (deactivate)')
    def deactivate(self, request, queryset):
        n = queryset.filter(is_default=False).update(is_active=False)
        skipped = queryset.filter(is_default=True).count()
        msg = f'{n} school(s) deactivated.'
        if skipped:
            msg += f' The default school cannot be deactivated ({skipped} skipped).'
        self.message_user(request, msg, messages.SUCCESS if n else messages.WARNING)

    @admin.action(description='Merge selected schools into one (keeps the default / verified / oldest)')
    def merge_selected(self, request, queryset):
        schools = sorted(queryset, key=lambda s: (not s.is_default, not s.is_verified, s.pk))
        if len(schools) < 2:
            self.message_user(request, 'Select at least two schools to merge.', messages.ERROR)
            return

        from apps.logs.models import AttachmentSession
        User = get_user_model()

        target, dupes = schools[0], schools[1:]
        dupe_ids = [d.pk for d in dupes]

        with transaction.atomic():
            moved_users = User.objects.filter(school_id__in=dupe_ids).update(school=target)
            AttachmentSession.objects.filter(school_id__in=dupe_ids).update(school=target)
            ReportFormatSample.objects.filter(school_id__in=dupe_ids).update(school=target)
            GeneratedReport.objects.filter(school_id__in=dupe_ids).update(school=target)
            FormatProfile.objects.filter(school_id__in=dupe_ids).update(school=target, is_default=False)
            SchoolProfile.objects.filter(pk__in=dupe_ids).update(is_active=False, is_default=False)
            SchoolProfile.objects.filter(pk=target.pk).update(is_verified=True)

        self.message_user(
            request,
            f'Merged {len(dupes)} school(s) into “{target.name}”. '
            f'{moved_users} student(s) moved. The merged duplicates are now inactive.',
            messages.SUCCESS,
        )


@admin.register(FormatProfile)
class FormatProfileAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'kind', 'is_default', 'is_active', 'updated_at')
    list_filter = ('kind', 'is_default', 'is_active', 'school')
    search_fields = ('name', 'school__name')
    raw_id_fields = ('created_by',)


@admin.register(ReportFormatSample)
class ReportFormatSampleAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'school', 'department', 'position', 'uploaded_at')
    list_filter = ('school', 'department')
    list_editable = ('position',)
    ordering = ('department', 'position', 'uploaded_at')
    fields = ('school', 'department', 'image', 'caption', 'style_notes', 'position')


@admin.register(GeneratedReport)
class GeneratedReportAdmin(admin.ModelAdmin):
    list_display = ('attachment', 'school', 'generated_at', 'is_signed_off')
    list_filter = ('is_signed_off', 'school')
    readonly_fields = ('generated_at',)