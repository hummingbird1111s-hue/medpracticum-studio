from django.urls import path

from . import views

urlpatterns = [
    path('referrals/', views.referrals, name='referrals'),
    path('admin-ambassadors/', views.admin_ambassadors, name='admin_ambassadors'),
    path('ambassadors/verify-code/', views.verify_referral_code, name='verify_referral_code'),
]