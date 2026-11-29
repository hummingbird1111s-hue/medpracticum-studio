from django import forms

from .models import Ambassador


class MomoDetailsForm(forms.ModelForm):
    class Meta:
        model = Ambassador
        fields = ['momo_number', 'momo_name', 'momo_provider']
        widgets = {
            'momo_number': forms.TextInput(attrs={
                'placeholder': 'e.g. 024 123 4567',
                'autocomplete': 'tel',
            }),
            'momo_name': forms.TextInput(attrs={
                'placeholder': 'Name on the mobile money account',
            }),
        }

    def clean_momo_number(self):
        val = (self.cleaned_data.get('momo_number') or '').strip()
        # Loose validation — allow digits, spaces, +, -
        cleaned = ''.join(c for c in val if c.isdigit() or c in '+- ')
        if val and len(cleaned) < 8:
            raise forms.ValidationError('Enter a valid mobile money number.')
        return val