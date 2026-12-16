from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ('Student Info', {'fields': ('index_number', 'department', 'level', 'phone_number')}),
        ('School & onboarding', {'fields': ('school', 'onboarding_purpose', 'onboarding_completed')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Student Info', {'fields': ('index_number', 'department', 'level', 'phone_number')}),
        ('School & onboarding', {'fields': ('school', 'onboarding_purpose')}),
    )
    list_display = ('username', 'index_number', 'school', 'department', 'level', 'is_staff')
    list_filter = UserAdmin.list_filter + ('school', 'department', 'onboarding_purpose')
    autocomplete_fields = ()