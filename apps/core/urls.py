from django.urls import path
from . import views

urlpatterns = [
    # ... existing patterns ...
    path('settings/', views.settings_view, name='settings'),
]