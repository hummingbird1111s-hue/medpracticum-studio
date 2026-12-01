# apps/facilities/models.py

from django.db import models


class Facility(models.Model):
    """
    A hospital / clinic / health centre used in AttachmentSession.

    Facilities can be:
      * SEED   — pre-loaded by admin (full profile present)
      * USER   — created on-the-fly when a student types a new name
      * AI     — created by the AI profiler

    Any facility with needs_profiling=True will be filled in by
    apps.facilities.profiler on first report build (or immediately after
    creation, from a daemon thread). Once profiled, departments_text and
    services_offered_text feed straight into the Facility Profile chapter.
    """

    SOURCE_SEED = 'seed'
    SOURCE_USER = 'user'
    SOURCE_AI = 'ai'
    SOURCE_CHOICES = [
        (SOURCE_SEED, 'Seed data'),
        (SOURCE_USER, 'User-submitted'),
        (SOURCE_AI, 'AI-profiled'),
    ]

    # ── Existing fields ────────────────────────────────────────────
    ownership = models.CharField(max_length=50, blank=True, default="")
    town = models.CharField(max_length=100, blank=True, default="")
    date_expiry = models.CharField(max_length=20, blank=True, default="")

    name = models.CharField(max_length=255, db_index=True)
    region = models.CharField(max_length=100, blank=True, default="")
    district = models.CharField(max_length=100, blank=True, default="")
    facility_type = models.CharField(max_length=100, blank=True, default="")
    history_and_background = models.TextField(blank=True, default="")
    vision_mission = models.TextField(blank=True, default="")
    organogram_description = models.TextField(blank=True, default="")
    is_verified = models.BooleanField(default=True)

    # ── NEW: AI-profiling pipeline ─────────────────────────────────
    departments_text = models.TextField(
        blank=True, default="",
        help_text="Department list (one per line). AI-generated on first use.",
    )
    services_offered_text = models.TextField(
        blank=True, default="",
        help_text="Services offered (one per line). AI-generated on first use.",
    )
    is_suggested = models.BooleanField(
        default=False,
        help_text="True if this facility was created by a student (not seed data).",
    )
    needs_profiling = models.BooleanField(
        default=False, db_index=True,
        help_text="True while the AI profiler still needs to fill in this facility.",
    )
    profiled_at = models.DateTimeField(null=True, blank=True)
    profiled_by_ai = models.BooleanField(
        default=False,
        help_text="True if departments/services were supplied by the AI profiler.",
    )
    source = models.CharField(
        max_length=16, choices=SOURCE_CHOICES,
        default=SOURCE_SEED, db_index=True,
    )

    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    class Meta:
        verbose_name_plural = "Facilities"
        ordering = ['name']
        indexes = [
            models.Index(fields=['name']),
            models.Index(fields=['needs_profiling']),
        ]

    def __str__(self):
        return self.name

    # ── Convenience helpers ────────────────────────────────────────
    @property
    def has_full_profile(self):
        """True if the essential report fields are present."""
        return bool(
            (self.history_and_background or '').strip()
            and (self.vision_mission or '').strip()
        )

    def mark_needs_profiling(self):
        self.needs_profiling = True
        self.save(update_fields=['needs_profiling'])