from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
	path('', views.account, name='account'),
	path('password/', views.password_change, name='password-change'),
	path('forgot/', views.ForgotView.as_view(), name='password-reset'),
	path('forgot/sent/', auth_views.PasswordResetDoneView.as_view(template_name='auth/password_reset_done.html'), name='password-reset-done'),
	path('reset/<uidb64>/<token>/', views.ConfirmView.as_view(), name='password-reset-confirm'),
	path('reset/done/', auth_views.PasswordResetCompleteView.as_view(template_name='auth/password_reset_complete.html'), name='password-reset-complete'),
]
