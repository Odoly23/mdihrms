"""Katalog peran yang bisa diberikan ke grup baru (halaman Grup dan izin). Grup inti tetap memakai bawaan roles.py;
hak di sini hanya MENAMBAH. Peran yang memberi kuasa atas akun/grup (GROUP_ADMIN, EMPLOYEE_EDIT) sengaja tidak ada: hanya admin."""
from django.core.cache import cache

CACHE_KEY = 'mdi:grants'

# (judul bagian, [(kunci, ...)]) ; label teks ada di qr_i18n_hr.ROLE_LABELS dengan kunci 'rl.<kunci>'
CATALOG = [
	('Absensi QR', ['qr:VIEWER_GROUPS', 'qr:BOARD_GROUPS', 'qr:MANAGER_GROUPS', 'qr:DEVICE_GROUPS']),
	('Cuti', ['LEAVE_REQUEST_GROUPS', 'LEAVE_APPROVER_GROUPS', 'LEAVE_VIEW_ALL_GROUPS']),
	('Pegawai', ['DIRECTORY_GROUPS', 'BIRTHDAY_VIEW_GROUPS', 'PLACEMENT_VIEW_GROUPS', 'PLACEMENT_EDIT_GROUPS', 'ATTENDANCE_CONFIG_GROUPS']),
	('Aset', ['ASSET_SELF_GROUPS', 'ASSET_VIEW_ALL_GROUPS', 'ASSET_MANAGER_GROUPS']),
	('Health care', ['HEALTH_REQUEST_GROUPS', 'HEALTH_VIEW_ALL_GROUPS', 'HEALTH_APPROVER_GROUPS', 'HEALTH_DIRECTOR_APPROVER_GROUPS', 'HEALTH_PAYER_GROUPS', 'HEALTH_WINDOW_GROUPS']),
	('Surat', ['KTS_REGISTER_GROUPS', 'KTS_VERIFY_GROUPS', 'KTS_DISPOSE_GROUPS', 'KTS_VIEW_ALL_GROUPS', 'KTS_OUT_GROUPS']),
]
KEYS = {k for _, ks in CATALOG for k in ks}


def table():
	"""{kunci: {nama grup}} dari database, di-cache; dibersihkan setiap perubahan lewat set_grants()."""
	t = cache.get(CACHE_KEY)
	if t is None:
		from main.models import GroupRole
		t = {}
		for key, name in GroupRole.objects.values_list('key', 'group__name'):
			t.setdefault(key, set()).add(name)
		cache.set(CACHE_KEY, t, 300)
	return t


def extra(key):
	return sorted(table().get(key, ()))


def set_grants(group, keys):
	"""Ganti seluruh hak tambahan satu grup; kunci di luar katalog diabaikan."""
	from main.models import GroupRole
	keys = {k for k in keys if k in KEYS}
	GroupRole.objects.filter(group=group).exclude(key__in=keys).delete()
	have = set(GroupRole.objects.filter(group=group).values_list('key', flat=True))
	GroupRole.objects.bulk_create([GroupRole(group=group, key=k) for k in keys - have])
	cache.delete(CACHE_KEY)
	return len(keys)


def of_group(group):
	return set(group.app_roles.values_list('key', flat=True))
