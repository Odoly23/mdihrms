"""Akun saya dan ganti kata sandi (semua pengguna yang masuk). Template: users/templates/auth/."""
from django import forms
from django.contrib import messages
from django.contrib.auth import password_validation, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from main import groups, middleware, roles, ui
from main.models import MustChangePassword


class PasswordForm(forms.Form):
	old = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}), max_length=128)
	new1 = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), max_length=128)
	new2 = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), max_length=128)

	def __init__(self, user, lang, *a, **kw):
		super().__init__(*a, **kw)
		self.user, self.lang = user, lang
		for f in self.fields.values():
			f.widget.attrs['class'] = 'form-control'
		ui.set_labels(self, lang, {'old': 'acc.pwd.old', 'new1': 'acc.pwd.new1', 'new2': 'acc.pwd.new2'})
		ui.localize_errors(self, lang)

	def clean(self):
		d = super().clean()
		if self.errors:
			return d
		if not self.user.check_password(d['old']):
			self.add_error('old', ui.tr(self.lang, 'acc.err.old'))
		elif d['new1'] != d['new2']:
			self.add_error('new2', ui.tr(self.lang, 'acc.err.mismatch'))
		elif d['new1'] == d['old'] or d['new1'] == settings.MDI_DEFAULT_PASSWORD:
			self.add_error('new1', ui.tr(self.lang, 'acc.err.same'))
		else:
			try:
				password_validation.validate_password(d['new1'], self.user)
			except ValidationError:
				self.add_error('new1', ui.tr(self.lang, 'acc.err.weak'))      # pesan validator Django (Inggris) diganti satu pesan 4 bahasa
		return d


@login_required
def account(request):
	lang = ui.lang(request)
	emp = roles.linked_employee(request.user)
	info = None
	if emp:
		from attendance import qr_service as svc
		info = svc.employee_info(emp, photo=False)
	have = set(request.user.groups.values_list('name', flat=True))
	mine = [g for g in groups.GROUPS if g in have]
	return render(request, 'auth/account.html', {'title': ui.tr(lang, 'acc.title'), 'emp': info, 'my_groups': mine,
		'u': request.user, 'is_super': request.user.is_superuser})


@login_required
@require_http_methods(['GET', 'POST'])
def password_change(request):
	lang = ui.lang(request)
	form = PasswordForm(request.user, lang, request.POST or None)
	if request.method == 'POST' and form.is_valid():
		request.user.set_password(form.cleaned_data['new1'])
		request.user.save(update_fields=['password'])
		update_session_auth_hash(request, request.user)          # tetap masuk di perangkat ini; sesi lain keluar
		MustChangePassword.objects.filter(user=request.user).delete()
		middleware.set_flag(request.user.pk, False)
		messages.success(request, ui.tr(lang, 'acc.pwd.done'))
		return redirect('account')
	forced = MustChangePassword.objects.filter(user=request.user).exists()
	return render(request, 'auth/change_password.html', {'title': ui.tr(lang, 'acc.pwd'), 'form': form, 'forced': forced})


# ---------------------------------------------------------------- lupa kata sandi (lewat email)
# Pesan "terkirim" selalu sama, ada atau tidak akun dengan email itu (tidak membocorkan siapa yang punya akun).
# Tautan berlaku 1 jam (PASSWORD_RESET_TIMEOUT) dan hanya sekali; permintaan dibatasi per alamat IP.
from django.contrib.auth import views as auth_views          # noqa: E402
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm    # noqa: E402
from django.core.cache import cache                          # noqa: E402
from django.urls import reverse_lazy                         # noqa: E402

RESET_MAX_PER_HOUR = 10


class LocalSetPasswordForm(SetPasswordForm):
	"""Kata sandi baru: pesan galat dalam bahasa pengguna dan kata sandi awal tidak boleh dipakai lagi."""

	def __init__(self, *a, lang='tet', **kw):
		super().__init__(*a, **kw)
		self.lang = lang
		for f in self.fields.values():
			f.widget.attrs['class'] = 'form-control'
		self.fields['new_password1'].label = ui.tr(lang, 'acc.pwd.new1')
		self.fields['new_password2'].label = ui.tr(lang, 'acc.pwd.new2')
		self.fields['new_password1'].help_text = ''

	def clean_new_password1(self):
		return self.cleaned_data.get('new_password1')

	def clean_new_password2(self):
		p1, p2 = self.cleaned_data.get('new_password1'), self.cleaned_data.get('new_password2')
		if p1 and p2 and p1 != p2:
			raise ValidationError(ui.tr(self.lang, 'acc.err.mismatch'))
		try:
			password_validation.validate_password(p2, self.user)
		except ValidationError:
			raise ValidationError(ui.tr(self.lang, 'acc.err.weak'))
		if p2 == settings.MDI_DEFAULT_PASSWORD:
			raise ValidationError(ui.tr(self.lang, 'acc.err.weak'))
		return p2


class ForgotView(auth_views.PasswordResetView):
	template_name = 'auth/password_reset.html'
	email_template_name = 'auth/password_reset_email.txt'
	subject_template_name = 'auth/password_reset_subject.txt'
	success_url = reverse_lazy('password-reset-done')
	form_class = PasswordResetForm

	def form_valid(self, form):
		ip = self.request.META.get('REMOTE_ADDR', '?')
		key = 'pwreset:%s' % ip
		cache.add(key, 0, 3600)
		try:
			n = cache.incr(key)
		except ValueError:
			n = 1
		if n > RESET_MAX_PER_HOUR:                                      # terlalu sering: tampil sama seperti berhasil, tidak mengirim
			return redirect(self.success_url)
		lang = ui.lang(self.request)
		t = lambda k, **p: ui.tr(lang, k, **p)
		self.extra_email_context = {'subject': t('pr.mail.subject'), 'm_intro': t('pr.mail.intro'), 'm_link': t('pr.mail.link'),
			'm_expire': t('pr.mail.expire'), 'm_ignore': t('pr.mail.ignore'), 'm_user': t('pr.mail.user'), 'm_sign': 'MDI-HRMS · Mata Dalan Institute'}
		return super().form_valid(form)


class ConfirmView(auth_views.PasswordResetConfirmView):
	template_name = 'auth/password_reset_confirm.html'
	form_class = LocalSetPasswordForm
	success_url = reverse_lazy('password-reset-complete')

	def get_form_kwargs(self):
		kw = super().get_form_kwargs()
		kw['lang'] = ui.lang(self.request)
		return kw

	def form_valid(self, form):
		resp = super().form_valid(form)
		MustChangePassword.objects.filter(user=form.user).delete()      # sudah memilih kata sandi sendiri
		middleware.set_flag(form.user.pk, False)
		return resp
