"""Pengelolaan akun oleh admin sistem: kata sandi awal, ganti grup, daftar. Semua perubahan tercatat di log admin Django."""
from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from main import groups, middleware
from main.models import MustChangePassword


class AccountError(Exception):
	def __init__(self, key, **params):
		super().__init__(key)
		self.key, self.params = key, params


def _log(by, user, message):
	LogEntry.objects.log_action(by.pk, ContentType.objects.get_for_model(User).pk, user.pk, str(user), CHANGE, message)


@transaction.atomic
def reset_to_default(user, by):
	"""Kata sandi akun menjadi kata sandi awal; sesi lama berakhir dan pemilik wajib menggantinya saat login."""
	if user.pk == by.pk:
		raise AccountError('rst.self')
	user.set_password(settings.MDI_DEFAULT_PASSWORD)
	user.save(update_fields=['password'])
	MustChangePassword.objects.update_or_create(user=user, defaults={'by': by})
	middleware.set_flag(user.pk, True)
	_log(by, user, 'password reset to default')


@transaction.atomic
def set_group(user, name, by):
	"""Pindahkan akun ke SATU dari empat grup (grup lain, bila ada, tidak disentuh). Aturan: tidak mengubah grup sendiri,
	dan admin sistem terakhir tidak boleh diturunkan."""
	if name not in groups.GROUPS:
		raise AccountError('ug.err.group')
	if user.pk == by.pk:
		raise AccountError('ug.err.self')
	have = set(user.groups.values_list('name', flat=True))
	if 'admin' in have and name != 'admin':
		others = User.objects.filter(groups__name='admin', is_active=True).exclude(pk=user.pk).count()
		if not others:
			raise AccountError('ug.err.last_admin')
	new = {g.name: g for g in Group.objects.filter(name__in=groups.GROUPS)}
	user.groups.remove(*[new[n] for n in have & set(groups.GROUPS)])
	user.groups.add(new[name])
	_log(by, user, 'group -> %s' % name)


def set_extra_groups(user, names, by):
	"""Atur grup tambahan (non-inti) akun; grup inti tidak disentuh. Tidak boleh mengubah akun sendiri."""
	if user.pk == by.pk:
		raise AccountError('ug.err.self')
	wanted = list(Group.objects.filter(name__in=[n for n in names if n not in groups.GROUPS]))
	current = [g for g in user.groups.all() if g.name not in groups.GROUPS]
	user.groups.remove(*current)
	user.groups.add(*wanted)
	_log(by, user, 'extra groups -> %s' % ', '.join(sorted(g.name for g in wanted)))


def has_default_password(user):
	"""True bila akun masih memakai kata sandi awal (satu-satunya kata sandi yang bisa dicetak: kata sandi lain hanya tersimpan sebagai hash)."""
	return user.has_usable_password() and user.check_password(settings.MDI_DEFAULT_PASSWORD)


def rows(group=None, q=''):
	"""Daftar akun beserta pegawai, grup, dan status wajib-ganti."""
	qs = User.objects.select_related('employeeuser__employee', 'must_change').prefetch_related('groups').order_by('username')
	if group in groups.GROUPS:
		qs = qs.filter(groups__name=group)
	elif group == 'none':
		qs = qs.exclude(groups__name__in=groups.GROUPS)
	q = (q or '').strip()[:60]
	if q:
		from django.db.models import Q
		qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(employeeuser__employee__first_name__icontains=q)
					   | Q(employeeuser__employee__last_name__icontains=q))
	out = []
	for u in qs:
		emp = getattr(u, 'employeeuser', None)
		emp = emp.employee if emp else None
		names = [g.name for g in u.groups.all() if g.name in groups.GROUPS]
		extra = [g.name for g in u.groups.all() if g.name not in groups.GROUPS]
		out.append({'user': u, 'name': str(emp).strip() if emp else '', 'groups': names, 'extra': extra, 'group': names[0] if names else '',
					'must_change': hasattr(u, 'must_change'), 'last_login': u.last_login})
	return out
