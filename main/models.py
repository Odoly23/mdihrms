from django.contrib.auth.models import User
from django.db import models


class MustChangePassword(models.Model):
	"""Akun yang kata sandinya direset admin ke kata sandi awal: wajib mengganti sebelum memakai aplikasi."""
	user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='must_change')
	since = models.DateTimeField(auto_now_add=True)
	by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')


class GroupRole(models.Model):
	"""Hak aplikasi tambahan untuk sebuah grup (di luar bawaan main/roles.py). `key` = nama daftar peran,
	mis. 'HEALTH_VIEW_ALL_GROUPS' atau 'qr:VIEWER_GROUPS'. Diatur admin lewat halaman Grup dan izin."""
	group = models.ForeignKey('auth.Group', on_delete=models.CASCADE, related_name='app_roles')
	key = models.CharField(max_length=60)

	class Meta:
		unique_together = [('group', 'key')]
