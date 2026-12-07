"""Halaman admin sistem: daftar pengguna dan grup, ganti grup, reset kata sandi, cetak (PDF lewat peramban), ekspor Excel,
dan lembar akses (nama pengguna + kata sandi awal) untuk akun yang masih memakai kata sandi awal."""
import io

from django.contrib import messages
from django.contrib.auth.models import Group, User
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from main import groups, roles, ui

from . import services

ADMIN = 'EMPLOYEE_EDIT_GROUPS'
MAX_SLIPS = 100


def _flt(request):
	return request.GET.get('grp', ''), request.GET.get('q', '')


@roles.role_required(ADMIN)
@require_GET
def user_list(request):
	lang = ui.lang(request)
	grp, q = _flt(request)
	return render(request, 'auth/user_list.html', {
		'title': ui.tr(lang, 'ul.title'), 'rows': services.rows(grp, q), 'grp': grp, 'q': q, 'group_choices': groups.GROUPS, 'me': request.user.pk,
		'extra_groups': list(Group.objects.exclude(name__in=groups.GROUPS).order_by('name').values_list('name', flat=True))})


@roles.role_required(ADMIN)
@require_POST
def user_group(request, pk):
	lang = ui.lang(request)
	u = get_object_or_404(User, pk=pk)
	try:
		services.set_group(u, request.POST.get('group', ''), request.user)
		messages.success(request, ui.tr(lang, 'ug.done', user=u.username, group=request.POST.get('group')))
	except services.AccountError as e:
		messages.error(request, ui.tr(lang, e.key, **e.params))
	return redirect('user-list')


@roles.role_required(ADMIN)
@require_POST
def user_extra(request, pk):
	lang = ui.lang(request)
	u = get_object_or_404(User, pk=pk)
	try:
		services.set_extra_groups(u, request.POST.getlist('extra'), request.user)
		messages.success(request, ui.tr(lang, 'gp.extra_done', user=u.username))
	except services.AccountError as e:
		messages.error(request, ui.tr(lang, e.key, **e.params))
	return redirect('user-list')


@roles.role_required(ADMIN)
@require_POST
def user_reset(request, pk):
	lang = ui.lang(request)
	u = get_object_or_404(User, pk=pk)
	try:
		services.reset_to_default(u, request.user)
		messages.success(request, ui.tr(lang, 'rst.done', name=u.get_full_name() or u.username, user=u.username))
	except services.AccountError as e:
		messages.error(request, ui.tr(lang, e.key, **e.params))
	return redirect('user-list')


@roles.role_required(ADMIN)
@require_GET
def user_print(request):
	"""Daftar untuk dicetak / disimpan sebagai PDF lewat peramban (Ctrl+P). Tanpa kata sandi."""
	lang = ui.lang(request)
	grp, q = _flt(request)
	resp = render(request, 'auth/user_print.html', {'title': ui.tr(lang, 'ul.title'), 'rows': services.rows(grp, q), 'now': timezone.localtime()})
	resp['Cache-Control'] = 'no-store'
	return resp


@roles.role_required(ADMIN)
@require_GET
def user_xlsx(request):
	"""Excel: nama pengguna, nama, email, grup, status. TIDAK pernah memuat kata sandi (hanya tersimpan sebagai hash)."""
	from openpyxl import Workbook
	lang = ui.lang(request)
	t = lambda k: ui.tr(lang, k)
	grp, q = _flt(request)
	wb = Workbook()
	ws = wb.active
	ws.title = 'Users'[:31]
	ws.append([t('ul.col.username'), t('ul.col.name'), t('pr.email'), t('th.group'), t('ul.col.status'), t('ul.col.last')])
	for r in services.rows(grp, q):
		u = r['user']
		ws.append([ui.csv_safe(u.username), ui.csv_safe(r['name']), ui.csv_safe(u.email), ', '.join(r['groups']) or '-',
				   (t('ul.st.must') if r['must_change'] else t('ul.st.ok')) if u.is_active else t('ul.st.off'),
				   timezone.localtime(r['last_login']).strftime('%d/%m/%Y %H:%M') if r['last_login'] else '-'])
	for col, w in zip('ABCDEF', (22, 30, 30, 18, 22, 18)):
		ws.column_dimensions[col].width = w
	buf = io.BytesIO()
	wb.save(buf)
	resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
	resp['Content-Disposition'] = 'attachment; filename="pengguna-mdi-hrms.xlsx"'
	resp['Cache-Control'] = 'no-store'
	return resp


@roles.role_required(ADMIN)
@require_POST
def user_slips(request):
	"""Lembar akses untuk dicetak: nama pengguna + kata sandi awal. Kata sandi hanya tampil untuk akun yang MASIH memakai kata sandi awal;
	akun yang sudah mengganti kata sandinya tidak bisa dicetak (kata sandi aslinya memang tidak tersimpan)."""
	lang = ui.lang(request)
	ids = [int(i) for i in request.POST.getlist('ids') if i.isdigit()][:MAX_SLIPS]
	if not ids:
		messages.warning(request, ui.tr(lang, 'msg.select'))
		return redirect('user-list')
	from django.conf import settings
	slips = []
	for r in services.rows():
		u = r['user']
		if u.pk in ids:
			slips.append({'name': r['name'] or u.username, 'username': u.username, 'group': r['group'],
						  'password': settings.MDI_DEFAULT_PASSWORD if services.has_default_password(u) else ''})
	from django.contrib.admin.models import CHANGE, LogEntry
	from django.contrib.contenttypes.models import ContentType
	LogEntry.objects.log_action(request.user.pk, ContentType.objects.get_for_model(User).pk, request.user.pk, str(request.user), CHANGE,
								'printed %d access slips' % len(slips))
	resp = render(request, 'auth/user_slips.html', {'title': ui.tr(lang, 'ul.slips'), 'slips': slips, 'url': request.build_absolute_uri('/')})
	resp['Cache-Control'] = 'no-store, private'
	return resp
