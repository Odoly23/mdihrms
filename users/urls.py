from django.contrib.auth import views as auth_views
from django.urls import path

from . import admin_views as av, group_views as gv, views

urlpatterns = [
	path('', views.account, name='account'),
	path('password/', views.password_change, name='password-change'),
	path('forgot/', views.ForgotView.as_view(), name='password-reset'),
	path('forgot/sent/', auth_views.PasswordResetDoneView.as_view(template_name='auth/password_reset_done.html'), name='password-reset-done'),
	path('reset/<uidb64>/<token>/', views.ConfirmView.as_view(), name='password-reset-confirm'),
	path('reset/done/', auth_views.PasswordResetCompleteView.as_view(template_name='auth/password_reset_complete.html'), name='password-reset-complete'),
	path('manage/', av.user_list, name='user-list'),
	path('manage/print/', av.user_print, name='user-print'),
	path('manage/export.xlsx', av.user_xlsx, name='user-xlsx'),
	path('manage/slips/', av.user_slips, name='user-slips'),
	path('manage/<int:pk>/group/', av.user_group, name='user-group'),
	path('groups/', gv.group_list, name='group-list'),
	path('groups/new/', gv.group_create, name='group-create'),
	path('groups/<int:pk>/', gv.group_edit, name='group-edit'),
	path('groups/<int:pk>/delete/', gv.group_delete, name='group-delete'),
	path('manage/<int:pk>/extra/', av.user_extra, name='user-extra'),
	path('manage/<int:pk>/reset/', av.user_reset, name='user-reset'),
]
