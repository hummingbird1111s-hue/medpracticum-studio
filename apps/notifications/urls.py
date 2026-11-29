from django.urls import path

from . import views

urlpatterns = [
    path('', views.list_notifications, name='notifications_list'),
    path('count/', views.count_notifications, name='notifications_count'),
    path('<int:pk>/read/', views.mark_read, name='notifications_read'),
    path('<int:pk>/action/', views.respond_to_request, name='notifications_action'),
    path('<int:pk>/delete/', views.delete_notification, name='notifications_delete'),
    path('clear-all/', views.clear_all, name='notifications_clear_all'),
]