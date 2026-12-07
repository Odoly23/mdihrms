"""Halaman grup dan izin (hanya admin): buat grup baru, atur izin lihat/tambah/ubah/hapus per modul, hapus grup kosong.
Catatan: peran di aplikasi ini (menu, halaman) ditentukan oleh nama empat grup inti; grup tambahan dan izinnya berlaku
untuk izin model Django (mis. situs admin Django)."""
from django.contrib import messages
from django.contrib.admin.models import ADDITION, CHANGE, DELETION, LogEntry
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from main import grants, groups, roles, ui

ROLE = 'GROUP_ADMIN_GROUPS'
HIDDEN_APPS = {'contenttypes', 'sessions', 'admin'}
ACTIONS = ('view', 'add', 'change', 'delete')
MAX_NAME = 80


def _log(by, group, flag, message):
	LogEntry.objects.log_action(by.pk, ContentType.objects.get_for_model(Group).pk, group.pk, str(group), flag, message)


def _perm_qs():
	return Permission.objects.exclude(content_type__app_label__in=HIDDEN_APPS).select_related('content_type')


def _matrix(selected):
	"""Baris per model: {label, cells: {view: (id, dicentang) atau None, ...}}; hanya empat aksi dasar."""
	rows = {}
	for p in _perm_qs().order_by('content_type__app_label', 'content_type__model'):
		action = p.codename.split('_', 1)[0]
		if action not in ACTIONS or p.codename != '%s_%s' % (action, p.content_type.model):
			continue
		key = (p.content_type.app_label, p.content_type.model)
		row = rows.setdefault(key, {'app': key[0], 'label': p.content_type.model_class()._meta.verbose_name_plural.title() if p.content_type.model_class() else key[1],
									'cells': dict.fromkeys(ACTIONS)})
		row['cells'][action] = (p.pk, p.pk in selected)
	return list(rows.values())


@roles.role_required(ROLE)
@require_GET
def group_list(request):
	lang = ui.lang(request)
	rows = Group.objects.annotate(n_users=Count('user', distinct=True), n_perms=Count('permissions', distinct=True)).order_by('name')
	return render(request, 'auth/group_list.html', {'title': ui.tr(lang, 'gp.title'), 'rows': rows, 'core': set(groups.GROUPS)})


@roles.role_required(ROLE)
@require_POST
def group_create(request):
	lang = ui.lang(request)
	name = ' '.join((request.POST.get('name') or '').split())
	if not name or len(name) > MAX_NAME:
		messages.error(request, ui.tr(lang, 'gp.err.name'))
	elif Group.objects.filter(name__iexact=name).exists():
		messages.error(request, ui.tr(lang, 'gp.err.dup'))
	else:
		g = Group.objects.create(name=name)
		_log(request.user, g, ADDITION, 'group created')
		messages.success(request, ui.tr(lang, 'gp.created', name=name))
		return redirect('group-edit', pk=g.pk)
	return redirect('group-list')


@roles.role_required(ROLE)
def group_edit(request, pk):
	lang = ui.lang(request)
	g = get_object_or_404(Group, pk=pk)
	if request.method == 'POST':
		allowed = {p.pk for p in _perm_qs()}
		chosen = set()
		for v in request.POST.getlist('perm'):
			if v.isdigit() and int(v) in allowed:
				chosen.add(int(v))
		g.permissions.set(Permission.objects.filter(pk__in=chosen))
		n_roles = None
		if g.name not in groups.GROUPS:                                  # grup inti memakai bawaan roles.py
			n_roles = grants.set_grants(g, request.POST.getlist('role'))
		_log(request.user, g, CHANGE, 'permissions set (%d), app roles %s' % (len(chosen), n_roles))
		messages.success(request, ui.tr(lang, 'gp.saved', name=g.name))
		return redirect('group-edit', pk=g.pk)
	selected = set(g.permissions.values_list('pk', flat=True))
	have = grants.of_group(g)
	return render(request, 'auth/group_edit.html', {'title': ui.tr(lang, 'gp.edit') + ': ' + g.name, 'g': g, 'matrix': _matrix(selected),
		'actions': ACTIONS, 'core': g.name in groups.GROUPS, 'members': g.user_set.count(),
		'catalog': [(t, [(k, ui.tr(lang, 'rl.' + k), k in have) for k in ks]) for t, ks in grants.CATALOG]})


@roles.role_required(ROLE)
@require_POST
def group_delete(request, pk):
	lang = ui.lang(request)
	g = get_object_or_404(Group, pk=pk)
	if g.name in groups.GROUPS:
		messages.error(request, ui.tr(lang, 'gp.err.core'))
	elif g.user_set.exists():
		messages.error(request, ui.tr(lang, 'gp.err.members'))
	else:
		_log(request.user, g, DELETION, 'group deleted')
		name = g.name
		g.delete()
		from django.core.cache import cache
		cache.delete(grants.CACHE_KEY)
		messages.success(request, ui.tr(lang, 'gp.deleted', name=name))
	return redirect('group-list')
