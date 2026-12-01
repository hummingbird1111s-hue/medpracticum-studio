# apps/logs/forms.py

from django import forms

from apps.accounts.forms import StyledFormMixin
from apps.facilities.models import Facility

from .models import AttachmentSession


class AttachmentSessionForm(StyledFormMixin, forms.ModelForm):
    """
    Attachment creation form.

    The `facility` field is intentionally free-text (not a dropdown) so a
    student can attach to a facility that is not yet in the system.

    On clean_facility():
      • If a Facility with this name exists (case-insensitive), it is reused.
      • Otherwise a new Facility row is created with:
            source='user', is_suggested=True, needs_profiling=True
        The AI profiler (apps.facilities.profiler) will then fill in
        departments / services / history / vision in the background.
      • Future users see the new facility in the autocomplete immediately.
    """

    facility = forms.CharField(
        max_length=255,
        required=True,
        label='Facility',
        widget=forms.TextInput(attrs={
            'list': 'facility-suggestions',
            'placeholder': 'Start typing to search or add a new facility',
            'autocomplete': 'off',
        }),
        help_text=(
            'Type the facility name. If it is not in the list, it will be '
            'added automatically and used on your report.'
        ),
    )

    class Meta:
        model = AttachmentSession
        fields = [
            'facility',
            'academic_year',
            'start_date',
            'end_date',
            'assigned_supervisor_name',
            'report_title',
            'course_code',
            'semester',
        ]
        widgets = {
            'start_date': forms.DateInput(attrs={'type': 'date'}),
            'end_date': forms.DateInput(attrs={'type': 'date'}),
            'academic_year': forms.TextInput(attrs={'placeholder': 'e.g. 2025/2026'}),
            'report_title': forms.TextInput(
                attrs={'placeholder': 'e.g. VACATION PRACTICUM I REPORT'}
            ),
            'course_code': forms.TextInput(attrs={'placeholder': 'e.g. BIHM 115'}),
        }
        labels = {
            'report_title': 'Report title',
            'course_code': 'Course code',
            'semester': 'Semester',
        }
        help_texts = {
            'report_title': 'Appears on the cover page of your report. You can change it later.',
            'course_code': 'Your course code for this practicum, as shown on your log book.',
            'semester': 'Which semester does this attachment cover?',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Report metadata is optional — the report will fall back to defaults.
        self.fields['report_title'].required = False
        self.fields['course_code'].required = False
        self.fields['semester'].required = False

        # Pre-fill the facility name when editing an existing attachment.
        if self.instance and self.instance.pk and self.instance.facility_id:
            self.initial.setdefault('facility', self.instance.facility.name)

    def clean_facility(self):
        """
        Return a Facility instance (existing or newly created).

        Case-insensitive lookup so 'Holy Family Hospital' and
        'holy family hospital' collapse to the same row.
        """
        name = (self.cleaned_data.get('facility') or '').strip()
        if not name:
            raise forms.ValidationError('Please enter the facility name.')
        if len(name) > 255:
            raise forms.ValidationError('Facility name is too long (max 255 characters).')

        facility = Facility.objects.filter(name__iexact=name).first()
        if facility:
            return facility

        facility = Facility.objects.create(
            name=name,
            source=Facility.SOURCE_USER,
            is_suggested=True,
            needs_profiling=True,
        )
        return facility