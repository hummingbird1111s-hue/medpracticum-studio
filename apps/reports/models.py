# apps/reports/models.py
#
# PHASE 0 — multi-school foundation.
# Everything that existed before is kept. Additions are marked  # [P0].

import re

from django.conf import settings
from django.db import models
from django.utils.text import slugify


def normalize_school_name(raw):
    """Collapse whitespace and lowercase, so 'Korle  Bu ' == 'korle bu'."""
    return re.sub(r'\s+', ' ', (raw or '').strip()).lower()


class SchoolProfile(models.Model):
    """A school. Holds its name and logo, used on every report and output file."""
    name = models.CharField(max_length=200)                      # [P0] default removed
    logo = models.ImageField(
        upload_to='branding/', blank=True, null=True,
        help_text='PNG with a transparent background, at least 400 pixels wide, works best.'
    )
    motto = models.CharField(max_length=200, blank=True)

    # ----- [P0] multi-school fields -----
    slug = models.SlugField(max_length=220, unique=True, null=True, blank=True)
    short_code = models.CharField(
        max_length=20, blank=True,
        help_text='Short name used in tight spaces, e.g. COHY.',
    )
    normalized_name = models.CharField(max_length=200, blank=True, db_index=True, editable=False)
    address = models.CharField(max_length=300, blank=True)
    is_default = models.BooleanField(
        default=False,
        help_text='Used when no school is known (logged-out pages, fallbacks).',
    )
    is_active = models.BooleanField(default=True)
    is_verified = models.BooleanField(
        default=False,
        help_text='Schools typed in by students start unverified until an admin reviews them.',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_schools',
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'School profile'
        verbose_name_plural = 'School profiles'
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def short_name(self):
        return self.short_code or self.name

    def _unique_slug(self):
        base = slugify(self.name)[:200] or 'school'
        candidate, n = base, 2
        while SchoolProfile.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
            candidate = f'{base}-{n}'
            n += 1
        return candidate

    def save(self, *args, **kwargs):
        self.name = ' '.join((self.name or '').split())
        self.normalized_name = normalize_school_name(self.name)
        if not self.slug:
            self.slug = self._unique_slug()
        super().save(*args, **kwargs)
        if self.is_default:
            SchoolProfile.objects.exclude(pk=self.pk).filter(is_default=True).update(is_default=False)


class FormatProfile(models.Model):
    """
    [P0] A printout format belonging to a school.

    kind:
      strict → rendered by a fixed Django template (template_key)
      custom → rendered by the block renderer from `blocks`
      sample → blocks drafted by AI from an uploaded sample (sample_file)
    """
    KIND_STRICT = 'strict'
    KIND_CUSTOM = 'custom'
    KIND_SAMPLE = 'sample'
    KIND_CHOICES = [
        (KIND_STRICT, 'Strict (official template)'),
        (KIND_CUSTOM, 'Custom (block builder)'),
        (KIND_SAMPLE, 'Sample match (AI)'),
    ]

    school = models.ForeignKey(SchoolProfile, on_delete=models.CASCADE, related_name='format_profiles')
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_STRICT)
    template_key = models.CharField(
        max_length=80, blank=True, default='reports/report.html',
        help_text='Django template used when kind is strict.',
    )
    blocks = models.JSONField(default=list, blank=True)     # ordered block list
    theme = models.JSONField(default=dict, blank=True)      # fonts, colours, margins (Phase 4)
    sections = models.JSONField(default=dict, blank=True)   # section on/off toggles (Phase 4)
    sample_file = models.FileField(upload_to='format_samples/', blank=True, null=True)
    ai_match_notes = models.TextField(blank=True)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='format_profiles',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Format profile'
        verbose_name_plural = 'Format profiles'
        ordering = ['-is_default', 'name']

    def __str__(self):
        return f'{self.school.short_name} — {self.name} ({self.kind})'

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            FormatProfile.objects.filter(school=self.school).exclude(pk=self.pk).update(is_default=False)


class ReportFormatSample(models.Model):
    """Reference images of the official log book format, separated by department."""

    DEPARTMENT_CHOICES = [
        ('HIM', 'Health Information Management'),
        ('PA', 'Physician Assistant'),
        ('MED_LAB', 'Medical Laboratory'),
        ('DISEASE_CTRL', 'Disease Control'),
        ('MENTAL_HEALTH', 'Mental Health'),
        ('NUTRITION', 'Nutrition'),
        ('HEALTH_PROM', 'Health Promotion'),
    ]

    # [P0] which school this sample belongs to (null = shared / legacy)
    school = models.ForeignKey(
        SchoolProfile, null=True, blank=True,
        on_delete=models.CASCADE, related_name='report_samples',
    )
    department = models.CharField(
        max_length=50,
        choices=DEPARTMENT_CHOICES,
        help_text='Which department uses this specific format?'
    )
    image = models.ImageField(
        upload_to='report_samples/',
        help_text='A photo or scan of one page from the log book / report guidelines.',
    )
    caption = models.CharField(
        max_length=200,
        blank=True,
        help_text='Optional label, e.g. "Chapter 2 weekly activity table".',
    )
    style_notes = models.TextField(
        blank=True,
        help_text=(
            "Plain-English guidance the AI uses when drafting sections in this "
            "format. e.g. 'Abstract must be 200-250 words, third person, mention "
            "facility and period, end with 4-6 keywords.' Leave blank to use the "
            "system default."
        ),
    )
    position = models.PositiveIntegerField(
        default=0,
        help_text='Order the samples should be shown in (lower numbers first).',
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Report format sample'
        verbose_name_plural = 'Report format samples'
        ordering = ['department', 'position', 'uploaded_at']

    def __str__(self):
        return f"{self.department} - {self.caption or 'Sample'}"


class GeneratedReport(models.Model):
    attachment = models.OneToOneField(
        'logs.AttachmentSession',
        on_delete=models.CASCADE,
        related_name='report',
    )
    custom_logo = models.ImageField(upload_to='reports/logos/', blank=True, null=True)

    # ----- [P0] school this report was produced for, and the format used -----
    school = models.ForeignKey(
        SchoolProfile, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='reports',
    )
    format_profile = models.ForeignKey(
        FormatProfile, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='reports',
    )

    # ----- Report (PDF + Word) -----
    pdf_file  = models.FileField(upload_to='reports/pdf/',  blank=True, null=True)
    docx_file = models.FileField(upload_to='reports/docx/', blank=True, null=True)

    # ----- PowerPoint: .pptx and its PDF preview are always written together -----
    pptx_file     = models.FileField(upload_to='reports/pptx/',     blank=True, null=True)
    pptx_pdf_file = models.FileField(upload_to='reports/pptx_pdf/', blank=True, null=True)
    pptx_template = models.CharField(
        max_length=64,
        blank=True,
        default='cohy_classic',
        help_text='Key of the PowerPoint template used to build pptx_file.',
    )

    # ----- PowerPoint slide content (drafted lazily on first PPTX build) -----
    # Shape: {'pptx_intro_bullets': 'line1\nline2\n…', …, 'pptx_speaker_notes': '…'}
    pptx_content = models.JSONField(default=dict, blank=True)

    # ----- ✅ FIX v3: Custom presentation settings (mirrors report `options`) -----
    # Shape: {'max_bullets': 6, 'max_chars_per_bullet': 220,
    #         'include_speaker_notes': True,
    #         'sections': {'slide_cover': True, 'slide_intro': True, ...}}
    pptx_options = models.JSONField(default=dict, blank=True)

    options = models.JSONField(default=dict, blank=True)   # report format choices
    content = models.JSONField(default=dict, blank=True)   # AI drafts + student edits
    generated_at = models.DateTimeField(auto_now=True)
    is_signed_off = models.BooleanField(default=False)
    supervisor_signature_date = models.DateTimeField(null=True, blank=True)

    # ----- ✅ Regeneration tracking (shown on the admin All Users table) -----
    # Both counters increment only when the corresponding content field is
    # rewritten after it was already populated. First-time builds leave them at 0.
    regeneration_count = models.PositiveIntegerField(
        default=0,
        help_text='How many times this report was rebuilt after its first build.',
    )
    pptx_regeneration_count = models.PositiveIntegerField(
        default=0,
        help_text='How many times this presentation was rebuilt after its first build.',
    )

    def __str__(self):
        return f"Report for {self.attachment}"

    @property
    def signed_off(self):
        return self.is_signed_off

    @property
    def signed_date(self):
        return self.supervisor_signature_date


class UserFormat(models.Model):
    """One student's own section layout for reports or presentations."""
    KIND_CHOICES = [('report', 'Report'), ('pptx', 'Presentation')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='format_choices')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    sections = models.JSONField(default=list, blank=True)
    sample_name = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'kind'], name='one_format_per_user_kind')]

    def __str__(self):
        return f'{self.user} ({self.kind})'
