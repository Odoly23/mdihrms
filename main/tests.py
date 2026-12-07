from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from attendance.models import AttendanceStatus


class ProjectTests(TestCase):
	def test_setup_command_is_idempotent(self):
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		self.assertEqual(Group.objects.count(), 4)
		self.assertEqual(list(AttendanceStatus.objects.order_by('id').values_list('code', flat=True)), ['F', 'P', 'L'])

	def test_login_required_and_login_page(self):
		self.assertEqual(self.client.get(reverse('home')).status_code, 302)
		self.assertContains(self.client.get(reverse('login')), 'MDI-HRMS')

	def test_home_for_each_group_and_without_group(self):
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		for name in ('admin', 'director', 'administrasaun', 'staff', None):
			u = User.objects.create_user('u_%s' % name, password='x')
			if name:
				u.groups.add(Group.objects.get(name=name))
			self.client.force_login(u)
			r = self.client.get(reverse('home'))
			self.assertEqual(r.status_code, 200, name)
			self.assertContains(r, 'main-navbar')

	def test_logout_is_post_and_redirects_to_login(self):
		u = User.objects.create_user('x', password='x')
		self.client.force_login(u)
		r = self.client.post(reverse('logout'))
		self.assertRedirects(r, reverse('login'))

	def test_admin_menu_only_for_admin(self):
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		a = User.objects.create_user('a', password='x'); a.groups.add(Group.objects.get(name='admin'))
		f = User.objects.create_user('f', password='x'); f.groups.add(Group.objects.get(name='staff'))
		self.client.force_login(a)
		self.assertContains(self.client.get(reverse('home')), reverse('qr-devices'))
		self.client.force_login(f)
		self.assertNotContains(self.client.get(reverse('home')), reverse('qr-devices'))


# ---------------------------------------------------------------- lisensa, kolokasaun, daftar staf, notifikasi
import datetime  # noqa: E402

from django.core.cache import cache  # noqa: E402
from django.utils import timezone  # noqa: E402

from custom.models import Division, Position, Status  # noqa: E402
from contract.models import Kolokasaun  # noqa: E402
from employee.models import Employee, EmployeeDivision, EmployeePosition, EmployeeUser  # noqa: E402
from leave.models import Leaves, LeaveType  # noqa: E402


class HrBase(TestCase):
	def setUp(self):
		cache.clear()
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		Status.objects.create(id=1, name='Ativu')
		self.div = Division.objects.create(code='D1', name='Divisi Satu')
		self.div2 = Division.objects.create(code='D2', name='Divisi Dua')
		self.pos1 = Position.objects.create(name='Staf')
		self.pos2 = Position.objects.create(name='Xefe')
		self.lt = LeaveType.objects.create(code='AL', name='Cuti')

	def emp(self, first, last='X', dob=None):
		e = Employee.objects.create(first_name=first, last_name=last, status_id=1, hashed='h' + first, date_of_birth=dob)
		EmployeeDivision.objects.create(employee=e, division=self.div)
		EmployeePosition.objects.create(employee=e, position=self.pos1)
		return e

	def user(self, group, emp=None):
		u = User.objects.create_user('u_%s_%s' % (group, User.objects.count()), password='x')
		u.groups.add(Group.objects.get(name=group))
		if emp:
			EmployeeUser.objects.create(employee=emp, user=u)
		return u

	def login(self, group, emp=None):
		self.client.logout()
		u = self.user(group, emp)
		self.client.force_login(u)
		return u


class LeaveFlowTests(HrBase):
	def future(self, n):
		return timezone.localdate() + datetime.timedelta(days=n)

	def request(self, group='staff', start=1, end=2, **extra):
		e = self.emp('Maria')
		self.login(group, e)
		data = {'leave_type': self.lt.pk, 'start_date': self.future(start), 'end_date': self.future(end)}
		data.update(extra)
		return e, self.client.post(reverse('leave-new'), data)

	def test_staff_can_request_leave_and_it_waits_for_approval(self):
		e, r = self.request('staff')
		self.assertRedirects(r, reverse('leave-mine'))
		lv = Leaves.objects.get()
		self.assertEqual((lv.employee, lv.is_active, lv.is_confirm), (e, True, False))
		self.assertContains(self.client.get(reverse('leave-mine')), 'Hein')

	def test_all_request_groups_can_open_the_form(self):
		for g in ('admin', 'staff', 'director', 'administrasaun', 'staff', 'staff'):
			self.login(g, self.emp('P' + g))
			self.assertEqual(self.client.get(reverse('leave-new')).status_code, 200, g)

	def test_request_validation(self):
		e = self.emp('Maria')
		self.login('staff', e)
		bad = [{'start_date': self.future(3), 'end_date': self.future(1)},            # akhir sebelum awal
			   {'start_date': self.future(-60), 'end_date': self.future(-59)},        # terlalu lama ke belakang
			   {'start_date': self.future(1), 'end_date': self.future(120)}]          # lebih dari 90 hari
		for b in bad:
			b['leave_type'] = self.lt.pk
			self.assertEqual(self.client.post(reverse('leave-new'), b).status_code, 200)
		self.assertEqual(Leaves.objects.count(), 0)
		ok = {'leave_type': self.lt.pk, 'start_date': self.future(1), 'end_date': self.future(3)}
		self.client.post(reverse('leave-new'), ok)
		self.client.post(reverse('leave-new'), dict(ok, start_date=self.future(2), end_date=self.future(4)))   # tumpang tindih
		self.assertEqual(Leaves.objects.count(), 1)

	def test_unlinked_account_cannot_request(self):
		self.login('staff')
		r = self.client.post(reverse('leave-new'), {'leave_type': self.lt.pk, 'start_date': self.future(1), 'end_date': self.future(2)})
		self.assertEqual(r.status_code, 302)
		self.assertEqual(Leaves.objects.count(), 0)

	def test_only_pdf_is_accepted(self):
		from django.core.files.uploadedfile import SimpleUploadedFile
		e = self.emp('Maria')
		self.login('staff', e)
		base = {'leave_type': self.lt.pk, 'start_date': self.future(1), 'end_date': self.future(2)}
		r = self.client.post(reverse('leave-new'), dict(base, file=SimpleUploadedFile('a.pdf', b'<html>bukan pdf')))
		self.assertEqual(r.status_code, 200)
		self.assertEqual(Leaves.objects.count(), 0)

	def test_president_approves_and_staff_cannot(self):
		e, _ = self.request('staff')
		lv = Leaves.objects.get()
		self.assertEqual(self.client.post(reverse('leave-decide', args=[lv.pk, 'approve'])).status_code, 403)
		self.assertEqual(self.client.get(reverse('leave-all')).status_code, 403)
		self.login('administrasaun')                                                   # hr melihat semua tetapi tidak menyetujui
		self.assertContains(self.client.get(reverse('leave-all')), 'Maria')
		self.assertEqual(self.client.post(reverse('leave-decide', args=[lv.pk, 'approve'])).status_code, 403)
		self.login('director')
		self.assertContains(self.client.get(reverse('leave-all')), 'Aprova')
		self.client.post(reverse('leave-decide', args=[lv.pk, 'approve']))
		lv.refresh_from_db()
		self.assertTrue(lv.is_confirm)

	def test_reject_and_no_double_decision(self):
		self.request('staff')
		lv = Leaves.objects.get()
		self.login('admin')
		self.client.post(reverse('leave-decide', args=[lv.pk, 'reject']))
		self.client.post(reverse('leave-decide', args=[lv.pk, 'approve']))        # sudah diproses
		lv.refresh_from_db()
		self.assertEqual((lv.is_active, lv.is_confirm), (False, False))

	def test_cannot_approve_own_leave_and_decide_requires_post(self):
		e = self.emp('Bos')
		self.login('director', e)
		self.client.post(reverse('leave-new'), {'leave_type': self.lt.pk, 'start_date': self.future(1), 'end_date': self.future(2)})
		lv = Leaves.objects.get()
		self.client.post(reverse('leave-decide', args=[lv.pk, 'approve']))
		lv.refresh_from_db()
		self.assertFalse(lv.is_confirm)
		self.assertEqual(self.client.get(reverse('leave-decide', args=[lv.pk, 'approve'])).status_code, 405)

	def test_cancel_only_own_pending(self):
		e, _ = self.request('staff')
		lv = Leaves.objects.get()
		self.login('staff', self.emp('Lain'))
		self.client.post(reverse('leave-cancel', args=[lv.pk]))               # milik orang lain: 404
		lv.refresh_from_db()
		self.assertTrue(lv.is_active)
		self.client.logout()
		self.client.force_login(EmployeeUser.objects.get(employee=e).user)
		self.client.post(reverse('leave-cancel', args=[lv.pk]))
		lv.refresh_from_db()
		self.assertFalse(lv.is_active)

	def test_approved_leave_is_what_the_scanner_reads(self):
		"""Lisensa yang disetujui membuat scan terbaca sebagai lisensa; yang masih menunggu tidak."""
		from zoneinfo import ZoneInfo
		from attendance import qr_service as svc
		from attendance.models import AttendanceStatus
		from attendance.models_qr import QRCard
		for c, n in (('F', 'Falta'), ('P', 'Presensa'), ('L', 'Lisensa')):
			AttendanceStatus.objects.get_or_create(code=c, name=n)
		day = datetime.date.today() + datetime.timedelta(days=1)
		while day.weekday() > 4:
			day += datetime.timedelta(days=1)
		e, _ = self.request('staff', start=(day - datetime.date.today()).days, end=(day - datetime.date.today()).days)
		card = QRCard.objects.create(employee=e)
		now = datetime.datetime(day.year, day.month, day.day, 8, 0, tzinfo=ZoneInfo('Asia/Dili'))
		self.assertEqual(svc.process_scan(svc.make_payload(card), now=now)['code'], 'in')   # masih menunggu: hadir biasa
		from attendance.models import Attendance
		Attendance.objects.all().delete()
		Leaves.objects.update(is_confirm=True)
		self.assertEqual(svc.process_scan(svc.make_payload(card), now=now + datetime.timedelta(minutes=5))['code'], 'leave')


class PlacementTests(HrBase):
	def post(self, e, **kw):
		d = {'position': self.pos2.pk, 'division': self.div2.pk, 'start_date': timezone.localdate()}
		d.update(kw)
		return self.client.post(reverse('placement-new', args=[e.pk]), d)

	def test_president_allocates_and_report_data_follows(self):
		e = self.emp('Maria')
		self.login('director')
		r = self.post(e)
		self.assertRedirects(r, reverse('placement-history', args=[e.pk]))
		self.assertEqual(EmployeePosition.objects.get(employee=e).position, self.pos2)
		self.assertEqual(EmployeeDivision.objects.get(employee=e).division, self.div2)
		self.assertEqual(Kolokasaun.objects.filter(employee=e, is_active=True).count(), 1)

	def test_new_placement_closes_the_previous_one(self):
		e = self.emp('Maria')
		self.login('admin')
		d0 = timezone.localdate()
		self.post(e, start_date=d0, position=self.pos1.pk)
		self.post(e, start_date=d0 + datetime.timedelta(days=10))
		old, new = Kolokasaun.objects.order_by('id')
		self.assertFalse(old.is_active)
		self.assertEqual(old.end_date, d0 + datetime.timedelta(days=9))
		self.assertTrue(new.is_active)

	def test_rejects_start_before_last_and_unknown_division(self):
		e = self.emp('Maria')
		self.login('admin')
		d0 = timezone.localdate()
		self.post(e, start_date=d0)
		self.post(e, start_date=d0 - datetime.timedelta(days=5))                    # sebelum penempatan terakhir
		self.post(e, division=99999, start_date=d0 + datetime.timedelta(days=1))   # program tidak ada
		self.assertEqual(Kolokasaun.objects.count(), 1)

	def test_staff_and_hr_only_view(self):
		e = self.emp('Maria')
		self.login('staff')                                                   # staf tidak boleh melihat penempatan orang lain
		self.assertEqual(self.client.get(reverse('placement-list')).status_code, 403)
		self.assertEqual(self.client.get(reverse('placement-history', args=[e.pk])).status_code, 403)
		for g in ('staff', 'administrasaun'):
			self.login(g)
			self.assertEqual(self.client.get(reverse('placement-new', args=[e.pk])).status_code, 403, g)
			self.assertEqual(self.post(e).status_code, 403, g)
		self.assertEqual(Kolokasaun.objects.count(), 0)


class DirectoryTests(HrBase):
	def test_hr_president_admin_see_staff_list_and_detail(self):
		e = self.emp('Maria', 'Silva')
		self.emp('Jose', 'Costa')
		for g in ('administrasaun', 'director', 'admin'):
			self.login(g)
			r = self.client.get(reverse('staff-list'))
			self.assertContains(r, 'Maria')
			self.assertContains(r, 'Jose')
			self.assertContains(self.client.get(reverse('staff-detail', args=[e.pk])), 'Maria')

	def test_search_and_division_filter(self):
		self.emp('Maria', 'Silva')
		j = self.emp('Jose', 'Costa')
		EmployeeDivision.objects.filter(employee=j).update(division=self.div2)
		self.login('administrasaun')
		self.assertNotContains(self.client.get(reverse('staff-list'), {'q': 'Mari'}), 'Costa')
		r = self.client.get(reverse('staff-list'), {'div': self.div2.pk})
		self.assertContains(r, 'Costa')
		self.assertNotContains(r, 'Silva')

	def test_others_cannot_see_the_directory(self):
		e = self.emp('Maria')
		for g in ('staff', 'staff', 'staff'):
			self.login(g)
			self.assertEqual(self.client.get(reverse('staff-list')).status_code, 403, g)
			self.assertEqual(self.client.get(reverse('staff-detail', args=[e.pk])).status_code, 403, g)

	def test_list_query_count_is_constant(self):
		from django.db import connection
		from django.test.utils import CaptureQueriesContext
		for i in range(30):
			self.emp('P%d' % i)
		self.login('administrasaun')
		with CaptureQueriesContext(connection) as c:
			self.client.get(reverse('staff-list'))
		self.assertLess(len(c), 17)                                          # tidak bertambah menurut jumlah baris


class NotifTests(HrBase):
	def today(self):
		from notif import services
		return services.today()

	def test_birthday_today_in_badge_and_home(self):
		t = self.today()
		self.emp('Ana', 'Lopes', dob=datetime.date(1990, t.month, t.day))
		self.emp('Jose', 'Costa', dob=datetime.date(1990, 1 if t.month != 1 else 2, 15))
		self.login('administrasaun')
		d = self.client.get(reverse('notif-badge')).json()
		self.assertEqual((d['birthdays'], d['names'], d['leaves'], d['value']), (1, ['Ana Lopes'], 0, 1))
		self.assertContains(self.client.get(reverse('home')), 'Ana Lopes')
		self.login('staff')                                                   # staf tidak melihat ulang tahun
		d = self.client.get(reverse('notif-badge')).json()
		self.assertEqual((d['birthdays'], d['names'], d['value']), (0, [], 0))
		self.assertNotContains(self.client.get(reverse('home')), 'Ana Lopes')
		self.assertEqual(self.client.get(reverse('notif-birthdays')).status_code, 403)

	def test_badge_counts_pending_leaves_only_for_approvers(self):
		e = self.emp('Maria')
		Leaves.objects.create(employee=e, leave_type=self.lt, start_date=timezone.localdate(), end_date=timezone.localdate(), is_active=True, is_confirm=False)
		self.login('staff')
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['leaves'], 0)
		self.login('director')
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['leaves'], 1)
		self.assertContains(self.client.get(reverse('home')), 'Aprova Lisensa')

	def test_badge_requires_login_and_is_not_cached(self):
		self.client.logout()
		self.assertEqual(self.client.get(reverse('notif-badge')).status_code, 401)
		self.login('staff')
		r = self.client.get(reverse('notif-badge'))
		self.assertEqual(r['Cache-Control'], 'no-store')
		self.assertEqual(self.client.post(reverse('notif-badge')).status_code, 405)

	def test_feb_29_birthday_is_celebrated_on_feb_28_in_normal_years(self):
		from notif import services
		self.emp('Kabisat', 'Z', dob=datetime.date(2000, 2, 29))
		cache.clear()
		self.assertEqual(len(services.birthdays_on(datetime.date(2027, 2, 28))), 1)
		self.assertEqual(len(services.birthdays_on(datetime.date(2028, 2, 28))), 0)
		self.assertEqual(len(services.birthdays_on(datetime.date(2028, 2, 29))), 1)

	def test_birthday_page_lists_the_month_and_survives_bad_input(self):
		self.emp('Ana', 'Lopes', dob=datetime.date(1990, 3, 10))
		self.login('administrasaun')
		self.assertContains(self.client.get(reverse('notif-birthdays'), {'month': 3}), 'Ana Lopes')
		self.assertEqual(self.client.get(reverse('notif-birthdays'), {'month': 'x'}).status_code, 200)
		self.assertEqual(self.client.get(reverse('notif-birthdays'), {'month': 99}).status_code, 200)

	def test_inactive_employee_has_no_birthday_notice(self):
		t = self.today()
		e = self.emp('Pensiun', 'X', dob=datetime.date(1960, t.month, t.day))
		Status.objects.create(id=2, name='Inativu')
		Employee.objects.filter(pk=e.pk).update(status_id=2)
		self.login('staff')
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['birthdays'], 0)


class NavbarRoleTests(HrBase):
	def html(self, group):
		self.login(group, self.emp('E' + group))
		return self.client.get(reverse('home')).content.decode()

	def test_menu_per_role(self):
		matrix = {
			'admin': dict(kiosk=True, cards=True, leave_all=True, place=True, directory=True),
			'director': dict(kiosk=False, cards=False, leave_all=True, place=True, directory=True),
			'administrasaun': dict(kiosk=False, cards=False, leave_all=True, place=True, directory=True),
			'staff': dict(kiosk=False, cards=False, leave_all=False, place=False, directory=False),
		}
		for g, want in matrix.items():
			h = self.html(g)
			self.assertEqual(reverse('qr-devices') in h, want['kiosk'], g)
			self.assertEqual(reverse('qr-cards') in h, want['cards'], g)
			self.assertEqual(reverse('leave-all') in h, want['leave_all'], g)
			self.assertEqual(reverse('placement-list') in h, want['place'], g)
			self.assertEqual(reverse('staff-list') in h, want['directory'], g)
			self.assertIn('notifbadge', h)
			self.assertIn('fa-bell', h)
			self.assertIn('rel="icon"', h)


class EmployeeCrudTests(HrBase):
	def data(self, **kw):
		d = {'first_name': 'Maria', 'last_name': 'Silva', 'date_of_birth': '1990-05-17', 'sex': 'Feto', 'status': 1,
			'nrf': 'NRF-001', 'position': self.pos1.pk, 'division': self.div.pk,
			'phone': '+670 7712 3456', 'email': 'maria@contoh.org', 'create_account': 'on'}
		d.update(kw)
		return d

	def test_only_admin_can_add_or_edit(self):
		e = self.emp('Maria')
		for g in ('staff', 'director', 'administrasaun', 'staff', 'staff'):
			self.login(g)
			self.assertEqual(self.client.get(reverse('employee-add')).status_code, 403, g)
			self.assertEqual(self.client.post(reverse('employee-add'), self.data()).status_code, 403, g)
			self.assertEqual(self.client.get(reverse('employee-edit', args=[e.pk])).status_code, 403, g)
			self.assertEqual(self.client.get(reverse('employee-address', args=[e.pk])).status_code, 403, g)
		self.assertEqual(Employee.objects.count(), 1)

	def test_add_creates_everything_card_and_account_with_random_password(self):
		from attendance.models_qr import QRCard
		from employee.models import ContactInfo, IDFNumber
		self.login('admin')
		r = self.client.post(reverse('employee-add'), self.data(), follow=True)
		e = Employee.objects.get(first_name='Maria')
		self.assertRedirects(r, reverse('staff-detail', args=[e.pk]))
		self.assertEqual(IDFNumber.objects.get(employee=e).nrf, 'NRF-001')
		self.assertEqual(EmployeePosition.objects.get(employee=e).position, self.pos1)
		self.assertEqual(EmployeeDivision.objects.get(employee=e).division, self.div)
		self.assertEqual(ContactInfo.objects.get(employee=e).email, 'maria@contoh.org')
		self.assertTrue(QRCard.objects.filter(employee=e).exists())
		link = EmployeeUser.objects.get(employee=e)
		self.assertEqual(link.user.username, 'NRF-001')
		self.assertTrue(link.user.groups.filter(name='staff').exists())
		msgs = [m.message for m in r.context['messages']]
		pwd = [m for m in msgs if 'Password:' in m][0].split('Password: ')[1].split(' ')[0]
		self.assertNotEqual(pwd.lower(), 'password')
		self.assertEqual(len(pwd), 10)
		self.assertTrue(link.user.check_password(pwd))

	def test_validation_blocks_bad_input(self):
		self.login('admin')
		self.client.post(reverse('employee-add'), self.data(nrf='N1'))
		bad = [self.data(nrf='n1'),                                                # NRF ganda (tak peduli huruf besar)
			self.data(nrf='N2', date_of_birth='2999-01-01'),
			self.data(nrf='N3', phone='abc'),
			self.data(nrf='N4', email='bukan-email'),
			self.data(nrf='N5', first_name=''),
			self.data(nrf='N6', division=99999)]                                 # program tidak ada
		for b in bad:
			self.assertEqual(self.client.post(reverse('employee-add'), b).status_code, 200, b)
		self.assertEqual(Employee.objects.count(), 1)

	def test_username_collision_gets_a_suffix(self):
		User.objects.create_user('NRF-001', password='x')
		self.login('admin')
		self.client.post(reverse('employee-add'), self.data())
		self.assertTrue(User.objects.filter(username='NRF-0012').exists())

	def test_edit_updates_and_does_not_make_a_second_account_or_card(self):
		from attendance.models_qr import QRCard
		self.login('admin')
		self.client.post(reverse('employee-add'), self.data())
		e = Employee.objects.get(first_name='Maria')
		r = self.client.post(reverse('employee-edit', args=[e.pk]), self.data(first_name='Mariana', position=self.pos2.pk))
		self.assertRedirects(r, reverse('staff-detail', args=[e.pk]))
		e.refresh_from_db()
		self.assertEqual(e.first_name, 'Mariana')
		self.assertEqual(EmployeePosition.objects.get(employee=e).position, self.pos2)
		self.assertEqual(EmployeeUser.objects.filter(employee=e).count(), 1)
		self.assertEqual(QRCard.objects.filter(employee=e).count(), 1)
		self.assertEqual(self.client.get(reverse('employee-edit', args=[e.pk])).status_code, 200)

	def test_photo_accepts_only_real_images(self):
		import io
		from django.core.files.uploadedfile import SimpleUploadedFile
		from PIL import Image
		self.login('admin')
		buf = io.BytesIO()
		Image.new('RGB', (20, 20), 'red').save(buf, 'PNG')
		bad = self.client.post(reverse('employee-add'), self.data(nrf='A', image=SimpleUploadedFile('x.png', b'bukan gambar')))
		self.assertEqual(bad.status_code, 200)
		self.assertEqual(Employee.objects.count(), 0)
		import tempfile
		from django.test import override_settings
		with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
			ok = self.client.post(reverse('employee-add'), self.data(nrf='B', image=SimpleUploadedFile('x.png', buf.getvalue(), 'image/png')))
			self.assertEqual(ok.status_code, 302)
			from employee.models import Photo
			self.assertTrue(Photo.objects.get().image.name.startswith('employee_files/'))

	def test_address_chain_is_validated(self):
		from custom.models import AdministrativePost, Municipality, Village
		from employee.models import LocationTL
		m1, m2 = Municipality.objects.create(code='1', name='Dili'), Municipality.objects.create(code='2', name='Baucau')
		p1 = AdministrativePost.objects.create(municipality=m1, name='Nain Feto')
		v1 = Village.objects.create(administrativepost=p1, name='Pite')
		e = self.emp('Maria')
		self.login('admin')
		url = reverse('employee-address', args=[e.pk])
		self.client.post(url, {'municipality': m2.pk, 'administrativepost': p1.pk})          # posto bukan milik municipiu
		self.assertFalse(LocationTL.objects.filter(employee=e).exists())
		self.client.post(url, {'municipality': m1.pk, 'administrativepost': p1.pk, 'village': v1.pk, 'aldeia': 'A1'})
		self.assertEqual(LocationTL.objects.get(employee=e).village, v1)
		self.assertContains(self.client.get(url), 'Pite')                                  # terpilih lagi saat dibuka

	def test_add_button_only_for_admin_in_list(self):
		self.login('admin')
		self.assertContains(self.client.get(reverse('staff-list')), reverse('employee-add'))
		self.login('administrasaun')
		self.assertNotContains(self.client.get(reverse('staff-list')), reverse('employee-add'))


class TopbarTests(HrBase):
	def page(self):
		self.login('staff', self.emp('Tes'))
		return self.client.get(reverse('home')).content.decode()

	def test_topbar_uses_the_active_institute(self):
		from custom.models import Institute, Municipality
		m = Municipality.objects.create(code='01', name='Dili')
		Institute.objects.create(name='Mata Dalan Institute', address='Rua Presidente Nicolau Lobato', municipality=m,
			phone='+670 7700 0000', email='info@mdi.tl', is_active=True)
		cache.clear()
		h = self.page()
		self.assertIn('class="topbar"', h)
		self.assertIn('Rua Presidente Nicolau Lobato, Dili', h)
		self.assertIn('href="tel:+67077000000"', h)
		self.assertIn('href="mailto:info@mdi.tl"', h)

	def test_inactive_institute_and_empty_settings_show_no_contact(self):
		from custom.models import Institute
		Institute.objects.create(name='Lain', phone='123456', email='x@y.tl', is_active=False)
		cache.clear()
		h = self.page()
		self.assertNotIn('tel:', h)
		self.assertNotIn('mailto:', h)
		self.assertIn('class="topbar"', h)

	def test_settings_fallback_and_bad_email_dropped(self):
		from django.test import override_settings
		cache.clear()
		with override_settings(SITE_ADDRESS='Dili', SITE_PHONE='7700', SITE_EMAIL='bukan-email'):
			h = self.page()
		self.assertIn('Dili', h)
		self.assertIn('tel:7700', h)
		self.assertNotIn('mailto:', h)

	def test_contact_values_are_escaped(self):
		from custom.models import Institute
		Institute.objects.create(name='X', address='<script>alert(1)</script>', phone='"><b>1', is_active=True)
		cache.clear()
		h = self.page()
		self.assertNotIn('<script>alert(1)</script>', h)
		self.assertNotIn('href="tel:"><b>', h)

	def test_flags_are_in_the_topbar_not_the_navbar(self):
		h = self.page()
		bar, nav = h.index('class="topbar"'), h.index('<header class="site-header">')
		self.assertEqual(h.count('class="qr-flag"') + h.count('class="qr-flag on"'), 4)
		self.assertTrue(bar < h.index('qr-flags') < nav)                        # semua bendera di dalam topbar
		self.assertEqual(h.count('qr-flags'), 1)
		for code in ('tet', 'en', 'id', 'pt'):
			self.assertIn('/attendance/qr/lang/%s/?next=' % code, h)


class FullTranslationTests(HrBase):
	"""Satu klik bendera mengganti SELURUH tampilan: tidak ada teks Tetun yang tersisa di bahasa lain."""
	LANGS = ('en', 'id', 'pt')
	TETUN_ONLY = ('Husu lisensa', 'Lisensa hotu', 'Ha\'u nia lisensa', 'Hela fatin', 'Kolokasaun foun', 'Laiha dadus',
		'Haree hotu', 'ANIVERSÁRIU OHIN', 'Funsionáriu', 'Rezumu', 'VARANDA', 'FUNSIONÁRIU')

	def pages(self, emp):
		return [reverse('home'), reverse('leave-mine'), reverse('leave-new'), reverse('leave-all'), reverse('placement-list'),
			reverse('placement-history', args=[emp.pk]), reverse('placement-new', args=[emp.pk]), reverse('staff-list'),
			reverse('staff-detail', args=[emp.pk]), reverse('employee-add'), reverse('employee-edit', args=[emp.pk]),
			reverse('employee-address', args=[emp.pk]), reverse('notif-birthdays')]

	def test_no_tetun_left_over_in_other_languages(self):
		e = self.emp('Maria')
		self.login('admin', self.emp('Admin'))
		for lang in self.LANGS:
			self.client.cookies['mdi_lang'] = lang
			for url in self.pages(e):
				r = self.client.get(url)
				self.assertEqual(r.status_code, 200, (lang, url))
				html = r.content.decode()
				self.assertIn('<html lang="%s">' % lang, html)
				body = html[html.index('class="topbar"'):]
				for word in self.TETUN_ONLY:
					self.assertNotIn('>' + word, body.replace('> ', '>'), (lang, url, word))

	def test_each_language_shows_its_own_texts(self):
		self.login('admin', self.emp('Admin'))
		want = {'tet': 'Husu lisensa', 'en': 'Request leave', 'id': 'Ajukan cuti', 'pt': 'Pedir licença'}
		for lang, text in want.items():
			self.client.cookies['mdi_lang'] = lang
			self.assertContains(self.client.get(reverse('leave-new')), text)

	def test_form_labels_choices_and_errors_follow_the_language(self):
		self.login('admin')
		self.client.cookies['mdi_lang'] = 'en'
		h = self.client.get(reverse('employee-add')).content.decode()
		for text in ('First name', 'Date of birth', 'Male', 'Married', 'Create login account'):
			self.assertIn(text, h)
		r = self.client.post(reverse('employee-add'), {'first_name': 'X', 'date_of_birth': '2999-01-01', 'status': 1})
		self.assertContains(r, 'The date of birth is not valid.')
		self.client.cookies['mdi_lang'] = 'pt'
		self.assertContains(self.client.post(reverse('employee-add'), {'first_name': 'X', 'date_of_birth': '2999-01-01', 'status': 1}),
			'A data de nascimento não é válida.')

	def test_flash_messages_follow_the_language(self):
		e = self.emp('Maria')
		self.login('staff', e)
		self.client.cookies['mdi_lang'] = 'id'
		r = self.client.post(reverse('leave-new'), {'leave_type': self.lt.pk,
			'start_date': timezone.localdate() + datetime.timedelta(days=1), 'end_date': timezone.localdate() + datetime.timedelta(days=2)}, follow=True)
		self.assertContains(r, 'Pengajuan cuti terkirim')
		self.assertContains(r, 'Menunggu')

	def test_birthday_page_uses_translated_month_names(self):
		self.login('administrasaun')
		self.client.cookies['mdi_lang'] = 'pt'
		self.assertContains(self.client.get(reverse('notif-birthdays'), {'month': 3}), 'Março')

	def test_login_and_error_pages_translate_and_have_flags(self):
		self.client.logout()
		self.client.cookies['mdi_lang'] = 'en'
		r = self.client.get(reverse('login'))
		self.assertContains(r, 'Log in')
		self.assertContains(r, '/attendance/qr/lang/pt/')
		r = self.client.get('/tidak-ada/')
		self.assertEqual(r.status_code, 404)
		self.assertContains(r, 'Page not found.', status_code=404)

	def test_language_switch_works_without_login_and_returns_to_page(self):
		self.client.logout()
		r = self.client.get(reverse('qr-lang', args=['pt']) + '?next=/login/')
		self.assertRedirects(r, '/login/', fetch_redirect_response=False)
		self.assertEqual(r.cookies['mdi_lang'].value, 'pt')


class ShellLayoutTests(HrBase):
	def html(self, group='staff'):
		self.login(group, self.emp('E' + group))
		return self.client.get(reverse('home')).content.decode()

	def test_structure_topbar_navbar_offcanvas(self):
		h = self.html('admin')
		order = [h.index(x) for x in ('class="topbar"', 'class="main-navbar"', 'id="sidebar"', 'id="overlay"', 'role="main"', 'class="page-footer font-small site-footer"')]
		self.assertEqual(order, sorted(order))
		self.assertIn('id="btnHam"', h)
		self.assertIn('aria-controls="sidebar"', h)
		self.assertIn('offcanvas.js', h)
		self.assertIn('class="brand"', h)

	def test_sidebar_items_follow_the_role(self):
		def side(group):
			h = self.html(group)
			return h[h.index('id="sidebar"'):h.index('id="overlay"')]
		adm, stf, dire = side('admin'), side('staff'), side('director')
		self.assertIn(reverse('qr-devices'), adm)
		self.assertIn(reverse('qr-cards'), adm)
		self.assertNotIn(reverse('qr-devices'), stf)
		self.assertNotIn(reverse('qr-cards'), stf)
		self.assertIn(reverse('qr-today'), dire)                          # direktur melihat semua absensi
		self.assertNotIn(reverse('qr-today'), stf)                        # staf hanya melihat absensinya sendiri
		self.assertNotIn(reverse('staff-list'), stf)
		for s in (adm, stf, dire):
			self.assertIn('action="%s"' % reverse('logout'), s)              # keluar lewat POST

	def test_colour_comes_from_one_variable_and_sample_values(self):
		import os
		from django.conf import settings
		css = open(os.path.join(settings.BASE_DIR, 'main/static/main/css/main.css')).read()
		for needle in ('--navy: #2f7d1f', '--topbar-h: 34px', '--navbar-h: 62px', '--header-h: 96px', '--sb-w: 72px',
				'.topbar', '.main-navbar', '.nav-links', '.btn-ham', '#sidebar', '#overlay', '.sb-body', '.sb-sec', 'body.sb-open footer'):
			self.assertIn(needle, css, needle)

	def test_full_meta_tags_container_and_favicon(self):
		h = self.html('admin')
		for needle in ('<meta charset="utf-8">', 'name="viewport"', 'name="description"', 'name="theme-color" content="#2f7d1f"',
				'name="robots"', 'rel="apple-touch-icon"', 'favicon.ico', '<title>MDI-HRMS - ', '<html lang="tet">'):
			self.assertIn(needle, h, needle)
		self.assertIn('<main role="main" class="container page-wrapper">', h)
		self.assertIn('<div class="row">', h[h.index('role="main"'):])
		self.assertIn('col-md-12', h)
		self.assertNotIn('#00B050', h)

	def test_logo_colours_in_css_and_icons_exist(self):
		import os
		from django.conf import settings
		base = os.path.join(settings.BASE_DIR, 'main/static/main')
		for f in ('images/favicon.ico', 'images/favicon.jpg', 'images/apple-touch-icon.png'):
			self.assertTrue(os.path.getsize(os.path.join(base, f)) > 500, f)
		css = open(os.path.join(base, 'css/main.css')).read()
		self.assertIn('--navy-dk: #1d5c12', css)
		self.assertNotIn('00B050', css)

	def test_theme_green_only_in_theme_meta_not_inline_styles(self):
		h = self.html('admin')
		self.assertEqual(h.count('#2f7d1f'), 1)                                  # warna tema (hijau) hanya di <meta name="theme-color">


class AttendanceConfigTests(HrBase):
	def setUp(self):
		super().setUp()
		from attendance.models import AttendanceStatus, Month, Year
		Year.objects.all().delete(); Month.objects.all().delete()                   # buang isian mdi_setup agar tes deterministik
		self.y25, self.y26 = Year.objects.create(year=2025), Year.objects.create(year=2026, is_active=True)
		self.m = [Month.objects.create(code=i, name='M%d' % i, is_active=(i == 11)) for i in (10, 11, 12)]
		for c, n in (('F', 'Falta'), ('P', 'Presensa'), ('L', 'Lisensa')):
			AttendanceStatus.objects.get_or_create(code=c, defaults={'name': n})

	def test_only_admin_can_open_any_config_page(self):
		urls = [reverse('attendance-custom-dash'), reverse('attendance-custom-holiday-list'), reverse('attendance-custom-holiday-add'),
			reverse('attendance-custom-tolerance-list'), reverse('attendance-custom-tolerance-add'), reverse('attendance-custom-status-add')]
		for g in ('staff', 'director', 'administrasaun', 'staff', 'staff'):
			self.login(g)
			for u in urls:
				self.assertEqual(self.client.get(u).status_code, 403, (g, u))
			self.assertEqual(self.client.post(reverse('attendance-custom-year', args=[self.y25.pk])).status_code, 403, g)
		self.login('admin')
		for u in urls:
			self.assertEqual(self.client.get(u).status_code, 200, u)

	def test_dash_has_year_month_status_like_the_old_page(self):
		self.login('admin')
		h = self.client.get(reverse('attendance-custom-dash')).content.decode()
		for text in ('Ativa tinan', 'Ativa fulan', 'STATUS ABSENSIA', '2025', '2026', 'Novembru', 'Falta'):
			self.assertIn(text, h)
		self.assertIn('fa fa-check', h)
		self.assertIn('fa-lock', h)                                          # sigla F/P/L terkunci

	def test_activating_a_year_or_month_is_post_only_and_exclusive(self):
		self.login('admin')
		self.assertEqual(self.client.get(reverse('attendance-custom-year', args=[self.y25.pk])).status_code, 405)
		self.client.post(reverse('attendance-custom-year', args=[self.y25.pk]))
		self.y25.refresh_from_db(); self.y26.refresh_from_db()
		self.assertEqual((self.y25.is_active, self.y26.is_active), (True, False))
		self.assertEqual(self.client.get(reverse('attendance-custom-month', args=[self.m[0].pk])).status_code, 405)
		self.client.post(reverse('attendance-custom-month', args=[self.m[0].pk]))
		from attendance.models import Month
		self.assertEqual(list(Month.objects.filter(is_active=True).values_list('code', flat=True)), [10])
		self.assertEqual(self.client.post(reverse('attendance-custom-year', args=[99999])).status_code, 404)

	def test_add_year_validation(self):
		from attendance.models import Year
		self.login('admin')
		self.client.post(reverse('attendance-custom-year-add'), {'year': 2027})
		self.assertTrue(Year.objects.filter(year=2027).exists())
		for bad in ('2027', '1999', '2101', 'abc', ''):
			self.client.post(reverse('attendance-custom-year-add'), {'year': bad})
		self.assertEqual(Year.objects.filter(year=2027).count(), 1)
		self.assertEqual(Year.objects.count(), 3)

	def test_status_codes_used_by_qr_are_protected(self):
		from attendance.models import AttendanceStatus
		self.login('admin')
		p = AttendanceStatus.objects.get(code='P')
		r = self.client.post(reverse('attendance-custom-status-update', args=[p.pk]), {'code': 'X', 'name': 'Hadir'})
		p.refresh_from_db()
		self.assertEqual((p.code, p.name), ('P', 'Hadir'))                   # nama boleh diubah, sigla tidak
		self.client.post(reverse('attendance-custom-status-add'), {'code': 'p', 'name': 'Palsu'})   # meniru sigla terkunci
		self.client.post(reverse('attendance-custom-status-add'), {'code': 'S', 'name': 'Sakit'})
		self.client.post(reverse('attendance-custom-status-add'), {'code': 's', 'name': 'Ganda'})
		self.assertEqual(list(AttendanceStatus.objects.filter(code__in=['p', 'S', 's']).values_list('code', flat=True)), ['S'])

	def test_holiday_crud_and_scan_cache_is_dropped(self):
		from attendance import qr_service as svc
		from attendance.models import NacionalHoliday
		self.login('admin')
		cache.set('attqr:hol', {'stale': 1}, 600)
		self.client.post(reverse('attendance-custom-holiday-add'), {'name': 'Kemerdekaan', 'date': '2026-11-28', 'is_active': 'on', 'recurring': 'on'})
		h = NacionalHoliday.objects.get()
		self.assertIsNone(cache.get('attqr:hol'))
		self.assertEqual(svc.holiday_map()[(11, 28)][0], 'holiday')
		self.client.post(reverse('attendance-custom-holiday-add'), {'name': 'Ganda', 'date': '2026-11-28', 'recurring': 'on'})   # tanggal sama
		self.assertEqual(NacionalHoliday.objects.count(), 1)
		self.client.post(reverse('attendance-custom-holiday-update', args=[h.pk]), {'name': 'Kemerdekaan', 'date': '2026-11-28', 'recurring': 'on'})  # nonaktif
		h.refresh_from_db()
		self.assertFalse(h.is_active)
		self.assertNotIn((11, 28), svc.holiday_map())
		self.assertContains(self.client.get(reverse('attendance-custom-holiday-list')), 'Kemerdekaan')

	def test_tolerance_recurs_every_year_like_a_holiday(self):
		from attendance import qr_service as svc
		from attendance.models import Tolerance, Year
		self.login('admin')
		self.client.post(reverse('attendance-custom-tolerance-add'), {'name': 'Natal', 'date': '2026-12-24', 'is_active': 'on', 'recurring': 'on'})
		t = Tolerance.objects.get()
		self.assertEqual(t.year, self.y26)                                       # kolom tahun lama: ikut tahun pada tanggal
		hol = svc.holiday_map()
		self.assertEqual(hol[(12, 24)], ('tolerance', 'Natal'))                  # berlaku untuk 24 Des tahun berapa pun
		for year in (2026, 2027, 2030):
			self.assertEqual(svc.holiday_map().get(datetime.date(year, 12, 24).timetuple()[1:3])[0], 'tolerance')
		self.assertContains(self.client.get(reverse('attendance-custom-tolerance-list')), 'Natal')
		self.client.post(reverse('attendance-custom-year', args=[self.y25.pk]))        # tahun aktif berubah: daftar tetap sama
		h = self.client.get(reverse('attendance-custom-tolerance-list')).content.decode()
		self.assertIn('Natal', h)
		self.assertIn('24 de Dezembru', h)
		self.assertIn('Kada tinan', h)

	def test_tolerance_needs_no_active_year_and_creates_the_year_row(self):
		from attendance.models import Tolerance, Year
		self.login('admin')
		Year.objects.update(is_active=False)
		self.client.post(reverse('attendance-custom-tolerance-add'), {'name': 'Pontu', 'date': '2028-02-29', 'recurring': 'on'})
		self.assertEqual(Tolerance.objects.get().year.year, 2028)

	def test_same_day_and_month_cannot_repeat_in_another_year(self):
		from attendance.models import NacionalHoliday, Tolerance
		self.login('admin')
		self.client.post(reverse('attendance-custom-tolerance-add'), {'name': 'A', 'date': '2026-12-24', 'is_active': 'on', 'recurring': 'on'})
		self.client.post(reverse('attendance-custom-tolerance-add'), {'name': 'B', 'date': '2027-12-24', 'is_active': 'on', 'recurring': 'on'})
		self.assertEqual(Tolerance.objects.count(), 1)
		self.client.post(reverse('attendance-custom-holiday-add'), {'name': 'X', 'date': '1999-11-12', 'is_active': 'on', 'recurring': 'on'})
		self.client.post(reverse('attendance-custom-holiday-add'), {'name': 'Y', 'date': '2026-11-12', 'is_active': 'on', 'recurring': 'on'})
		self.assertEqual(NacionalHoliday.objects.count(), 1)

	def test_tolerance_day_is_announced_like_a_holiday_every_year(self):
		from attendance import holidays
		from attendance.models import Tolerance
		Tolerance.objects.create(year=self.y26, name='Tolerânsia Natal', date=datetime.date(2026, 12, 24), is_active=True)
		for day in (datetime.date(2026, 12, 23), datetime.date(2027, 12, 23)):         # 24 Des 2026 = Kamis, 24 Des 2027 = Jumat
			n = holidays.notice(day, 'tet')
			self.assertIn('Tolerânsia Natal', n['text'])
			self.assertIn('de Dezembru %d' % (day.year), n['text'])

	def test_translated_in_four_languages(self):
		self.login('admin')
		want = {'tet': 'Ativa tinan', 'en': 'Active year', 'id': 'Tahun aktif', 'pt': 'Ano ativo'}
		for lang, text in want.items():
			self.client.cookies['mdi_lang'] = lang
			self.assertContains(self.client.get(reverse('attendance-custom-dash')), text)
		self.client.cookies['mdi_lang'] = 'en'
		self.assertContains(self.client.get(reverse('attendance-custom-dash')), 'November')
		r = self.client.post(reverse('attendance-custom-year-add'), {'year': 1900}, follow=True)
		self.assertContains(r, 'The year must be between 2000 and 2100.')

	def test_setup_command_seeds_months_and_years(self):
		from attendance.models import Month, Year
		Month.objects.all().delete(); Year.objects.all().delete()
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		self.assertEqual(Month.objects.count(), 12)
		self.assertEqual(Year.objects.count(), 3)
		self.assertEqual(Month.objects.filter(is_active=True).count(), 1)
		self.assertEqual(Year.objects.filter(is_active=True).count(), 1)
		self.assertEqual(Month.objects.get(code=1).name, 'Janeiru')

	def test_menu_links_for_admin_only(self):
		self.login('admin', self.emp('A'))
		self.assertContains(self.client.get(reverse('home')), reverse('attendance-custom-dash'))
		self.login('administrasaun', self.emp('H'))
		self.assertNotContains(self.client.get(reverse('home')), reverse('attendance-custom-dash'))


class HolidayNoticeTests(HrBase):
	"""12 de Novembru (Masacre Santa Cruz) berulang tiap tahun; semua orang diberi tahu hari sebelumnya."""

	def at(self, y, m, d, hh=10):
		import datetime as dt
		from zoneinfo import ZoneInfo
		return dt.datetime(y, m, d, hh, 0, tzinfo=ZoneInfo('Asia/Dili'))

	def setUp(self):
		super().setUp()
		from attendance.models import NacionalHoliday
		NacionalHoliday.objects.create(name='Masacre Santa Cruz', date=datetime.date(1999, 11, 12), is_active=True)

	def page(self, y, m, d, group='staff', lang=None, url='home'):
		from unittest import mock
		self.login(group, self.emp('E%s' % group))
		if lang:
			self.client.cookies['mdi_lang'] = lang
		with mock.patch.object(timezone, 'now', lambda: self.at(y, m, d)):
			return self.client.get(reverse(url)).content.decode()

	def test_full_date_formats(self):
		from attendance import qr_i18n as i18n
		d = datetime.date(2026, 11, 12)                                        # Kamis
		self.assertEqual(i18n.fmt_full(d, 'tet'), 'Kinta, 12 de Novembru 2026')
		self.assertEqual(i18n.fmt_full(d, 'pt', weekday=False), '12 de Novembro 2026')
		self.assertEqual(i18n.fmt_full(d, 'en'), 'Thursday, 12 November 2026')
		self.assertEqual(i18n.fmt_full(d, 'id'), 'Kamis, 12 November 2026')

	def test_everyone_sees_tomorrows_holiday_banner_in_each_language(self):
		want = {'tet': 'Aban, Kinta, 12 de Novembru 2026, feriadu: Masacre Santa Cruz',
			'en': 'Tomorrow, Thursday, 12 November 2026, is a holiday: Masacre Santa Cruz',
			'id': 'Besok, Kamis, 12 November 2026, libur: Masacre Santa Cruz',
			'pt': 'Amanhã, Quinta-feira, 12 de Novembro 2026, é feriado: Masacre Santa Cruz'}
		for g in ('staff', 'staff', 'director', 'administrasaun', 'admin'):
			for lang, text in want.items():
				h = self.page(2026, 11, 11, g, lang)
				self.assertIn('class="holiday-banner"', h, (g, lang))
				self.assertIn(text, h, (g, lang))

	def test_banner_today_then_gone(self):
		self.assertIn('is-today', self.page(2026, 11, 12))
		self.assertIn('Ohin, Kinta, 12 de Novembru 2026', self.page(2026, 11, 12))
		self.assertNotIn('holiday-banner', self.page(2026, 11, 13))
		self.assertNotIn('holiday-banner', self.page(2026, 11, 10))           # dua hari sebelumnya: belum

	def test_recurs_every_year_but_only_on_weekdays(self):
		from attendance import holidays
		n27 = holidays.notice(datetime.date(2027, 11, 11), 'tet')               # 12 Nov 2027 = Jumat
		self.assertIn('Sexta, 12 de Novembru 2027', n27['text'])
		self.assertIn('Masacre Santa Cruz', n27['text'])
		self.assertIsNone(holidays.notice(datetime.date(2028, 11, 11), 'tet'))  # 12 Nov 2028 = Minggu: libur toh sudah
		self.assertEqual(holidays.upcoming(datetime.date(2028, 11, 1), days=30)[0]['weekend'], True)   # tetap tampil di daftar

	def test_no_banner_for_anonymous_or_inactive_holiday(self):
		from attendance.models import NacionalHoliday
		self.client.logout()
		self.assertNotIn('holiday-banner', self.client.get(reverse('login')).content.decode())
		NacionalHoliday.objects.update(is_active=False)
		cache.clear()
		self.assertNotIn('holiday-banner', self.page(2026, 11, 11))

	def test_home_card_lists_upcoming_holidays_with_days_left(self):
		h = self.page(2026, 11, 5)
		self.assertIn('FERIADU BESIK', h)
		self.assertIn('Kinta, 12 de Novembru 2026', h)
		self.assertIn('Iha loron 7', h)
		self.assertIn('Aban', self.page(2026, 11, 11))
		self.assertIn('Laiha feriadu iha loron 90 oin mai.', self.page(2026, 11, 13))

	def test_config_list_shows_every_year_event_year_and_next_date(self):
		from unittest import mock
		self.login('admin')
		with mock.patch.object(timezone, 'now', lambda: self.at(2026, 11, 11)):
			h = self.client.get(reverse('attendance-custom-holiday-list')).content.decode()
		for text in ('12 de Novembru', '1999', 'Kinta, 12 de Novembru 2026', 'Masacre Santa Cruz', 'Kada tinan', 'Tinan referénsia'):
			self.assertIn(text, h)

	def test_holiday_accepts_event_year_but_tolerance_does_not(self):
		from attendance.models import NacionalHoliday, Tolerance, Year
		self.login('admin')
		self.client.post(reverse('attendance-custom-holiday-add'), {'name': 'Kemerdekaan', 'date': '1975-11-28', 'is_active': 'on', 'recurring': 'on'})
		self.assertTrue(NacionalHoliday.objects.filter(date=datetime.date(1975, 11, 28)).exists())
		self.client.post(reverse('attendance-custom-holiday-add'), {'name': 'Salah', 'date': '1899-01-01'})
		self.assertFalse(NacionalHoliday.objects.filter(name='Salah').exists())
		Year.objects.create(year=2026, is_active=True)
		self.client.post(reverse('attendance-custom-tolerance-add'), {'name': 'Lama', 'date': '1999-12-24', 'recurring': 'on'})
		self.assertFalse(Tolerance.objects.exists())

	def test_next_occurrence_helper(self):
		from attendance.holidays import next_occurrence
		d = datetime.date(1999, 11, 12)
		self.assertEqual(next_occurrence(d, datetime.date(2026, 11, 12)), datetime.date(2026, 11, 12))       # hari ini dihitung
		self.assertEqual(next_occurrence(d, datetime.date(2026, 11, 13)), datetime.date(2027, 11, 12))
		leap = datetime.date(2000, 2, 29)
		self.assertEqual(next_occurrence(leap, datetime.date(2027, 1, 1)), datetime.date(2027, 2, 28))
		self.assertEqual(next_occurrence(leap, datetime.date(2028, 1, 1)), datetime.date(2028, 2, 29))


class RecurringFlagTests(HrBase):
	"""Berulang tiap tahun (bawaan) atau hanya tanggal persis; aturan duplikat mengikuti itu."""

	def post(self, d, recurring, name='X'):
		data = {'name': name, 'date': d, 'is_active': 'on'}
		if recurring:
			data['recurring'] = 'on'
		return self.client.post(reverse('attendance-custom-holiday-add'), data)

	def test_once_only_holiday_can_be_added_and_is_labelled(self):
		from attendance.models import NacionalHoliday
		self.login('admin')
		self.post('2026-04-03', False, 'Sexta Santa')
		self.assertFalse(NacionalHoliday.objects.get().recurring)
		self.assertIn('Dala ida deit', self.client.get(reverse('attendance-custom-holiday-list')).content.decode())

	def test_the_form_checkbox_defaults_to_recurring(self):
		self.login('admin')
		h = self.client.get(reverse('attendance-custom-holiday-add')).content.decode()
		self.assertRegex(h, r'name="recurring"[^>]*checked')

	def test_duplicate_rules_depend_on_recurrence(self):
		from attendance.models import NacionalHoliday
		self.login('admin')
		self.post('2026-04-03', False)
		self.post('2026-04-03', False)                       # tanggal persis ganda: ditolak
		self.post('2027-04-03', False)                       # tahun lain: boleh karena bukan berulang
		self.assertEqual(NacionalHoliday.objects.count(), 2)
		self.post('2000-05-20', True)
		self.post('2000-05-20', True)                        # berulang ganda: ditolak
		self.post('2026-05-20', False)                       # sudah tercakup yang berulang: ditolak
		self.assertEqual(NacionalHoliday.objects.filter(date__month=5, date__day=20).count(), 1)


class ToleranceFromHolidayTests(HrBase):
	"""Tombol '+ Tolerânsia' di baris feriadu: formulir tolerânsia terisi nama dan tanggal; admin menyesuaikan harinya."""

	def setUp(self):
		super().setUp()
		from attendance.models import NacionalHoliday
		self.h = NacionalHoliday.objects.create(name='Natal', date=datetime.date(2000, 12, 25), recurring=True)

	def test_holiday_row_links_to_prefilled_tolerance_form(self):
		from unittest import mock
		self.login('admin')
		with mock.patch.object(timezone, 'now', lambda: datetime.datetime(2026, 11, 11, 10, tzinfo=datetime.timezone.utc)):
			page = self.client.get(reverse('attendance-custom-holiday-list')).content.decode()
			self.assertIn('%s?from=%d' % (reverse('attendance-custom-tolerance-add'), self.h.pk), page)
			form = self.client.get(reverse('attendance-custom-tolerance-add'), {'from': self.h.pk}).content.decode()
		self.assertIn('value="Tolerânsia Natal"', form)
		self.assertIn('value="2026-12-25"', form)

	def test_bad_or_missing_source_gives_an_empty_form(self):
		self.login('admin')
		for src in ('x', '99999', '', '-1', '99999999999999999999'):
			r = self.client.get(reverse('attendance-custom-tolerance-add'), {'from': src})
			self.assertEqual(r.status_code, 200, src)
			self.assertNotIn('Tolerânsia Natal', r.content.decode(), src)

	def test_saving_still_validates_and_creates_the_year(self):
		from attendance.models import Tolerance
		self.login('admin')
		self.client.post(reverse('attendance-custom-tolerance-add'), {'name': 'Tolerânsia Natal', 'date': '2026-12-24', 'is_active': 'on', 'recurring': 'on'})
		self.assertEqual(Tolerance.objects.get().year.year, 2026)

	def test_only_admin_sees_the_prefill_route(self):
		self.login('administrasaun')
		self.assertEqual(self.client.get(reverse('attendance-custom-tolerance-add'), {'from': self.h.pk}).status_code, 403)


class NoTetunLeftoverTests(HrBase):
	"""Merayap semua halaman dalam en/id/pt: tidak boleh ada kata Tetun yang tersisa (data buatan pengguna tidak dihitung)."""
	COMMON = ['Naran', 'Hatudu', 'Ohin', 'Hadia', 'Foun', 'Loron', 'Fulan', 'Tinan', 'Kartaun', 'Aparelu', 'Rezumu', 'Hahu', 'Remata',
		'Laiha', 'Prontu', 'Husu', 'Aban', 'Feriadu', "ne'e", "ne'ebé", 'seidauk', 'labele', 'tenke', 'Absensia', 'Funsionáriu', 'Presensa']
	ONLY_EN_ID = ['Falta', 'Lisensa', 'Servisu', 'Tardi']

	def setUp(self):
		super().setUp()
		from attendance import qr_service as svc
		from attendance.models import AttendanceStatus, Month, Year
		from attendance.models_qr import QRCard, ScanDevice, ScanLog
		self.e = self.emp('Ana', 'Lopes', dob=datetime.date(1990, 11, 11))
		QRCard.objects.create(employee=self.e)
		for c, n in (('F', 'Falta'), ('P', 'Presensa'), ('L', 'Lisensa')):
			AttendanceStatus.objects.get_or_create(code=c, defaults={'name': n})
		self.lt.name, self.lt.code = 'Lisensa', 'L'
		self.lt.save()
		Leaves.objects.create(employee=self.e, leave_type=self.lt, start_date=timezone.localdate(), end_date=timezone.localdate(), is_active=True)
		dev = ScanDevice.objects.create(name='Door', key_sha256=svc.hash_key(svc.new_device_key()))
		ScanLog.objects.create(scanned_at=timezone.now(), code='invalid', device=dev,                  # disimpan dalam Tetun saat scan terjadi
			message="Kartaun ida-ne'e laos kartaun absensia ne'ebé válidu.")
		from health.models import HealthWindow
		HealthWindow.objects.update_or_create(pk=1, defaults={'is_open': True})
		self.login('admin', self.emp('Admin'))

	def urls(self):
		e = self.e
		names = ['home', 'attendance-dash', 'qr-today', 'qr-report', 'qr-cards', 'qr-devices', 'qr-dash', 'qr-dash-chart', 'qr-me', 'qr-me-chart',
			'qr-kiosk', 'leave-mine', 'leave-new', 'leave-all', 'placement-list', 'staff-list', 'employee-add', 'notif-birthdays',
			'attendance-custom-dash', 'attendance-custom-holiday-list', 'attendance-custom-tolerance-list', 'attendance-custom-status-add',
			'attendance-custom-holiday-add', 'attendance-custom-tolerance-add', 'asset-list', 'asset-add', 'asset-mine', 'asset-survey',
			'health-mine', 'health-new', 'health-all', 'qr-board', 'kts-dash', 'kts-tama', 'kts-tama-mine', 'kts-sai', 'kts-sai-add']
		return [reverse(n) for n in names] + [reverse('placement-history', args=[e.pk]), reverse('placement-new', args=[e.pk]),
			reverse('staff-detail', args=[e.pk]), reverse('employee-edit', args=[e.pk]), reverse('employee-address', args=[e.pk])]

	def visible_text(self, html):
		import re
		body = html[html.index('<body'):]
		body = re.sub(r'<script.*?</script>|<style.*?</style>', '', body, flags=re.S)
		return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', body))

	def test_no_tetun_words_remain_in_other_languages(self):
		for lang in ('en', 'id', 'pt'):
			self.client.cookies['mdi_lang'] = lang
			words = self.COMMON + (self.ONLY_EN_ID if lang != 'pt' else [])
			for url in self.urls():
				r = self.client.get(url)
				self.assertEqual(r.status_code, 200, (lang, url))
				text = self.visible_text(r.content.decode())
				found = [w for w in words if w in text]
				self.assertEqual(found, [], (lang, url, found))

	def test_scan_log_message_is_shown_in_the_readers_language(self):
		want = {'tet': 'Kartaun ida-ne', 'en': 'not a valid attendance card', 'id': 'bukan kartu absensi yang sah', 'pt': 'não é um cartão de assiduidade válido'}
		for lang, text in want.items():
			self.client.cookies['mdi_lang'] = lang
			self.assertIn(text, self.client.get(reverse('qr-today')).content.decode(), lang)

	def test_scan_log_stores_params_and_translates_placeholders(self):
		from attendance import qr_i18n as i18n, qr_service as svc
		from attendance.models import AttendanceStatus
		from attendance.models_qr import QRCard, ScanLog
		AttendanceStatus.objects.get_or_create(code='P', defaults={'name': 'Presensa'})
		card = QRCard.objects.get(employee=self.e)
		now = datetime.datetime(2026, 11, 9, 8, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
		svc.process_scan(svc.make_payload(card), now=now, lang='tet')                 # kiosk berbahasa Tetun
		log = ScanLog.objects.filter(code='in_late').first() or ScanLog.objects.order_by('-id').first()
		self.assertTrue(log.params)
		self.assertIn('08:30', i18n.scan_log_text(log.code, log.message, log.params, 'id'))
		self.assertIn('Masuk', i18n.scan_log_text('in_late', 'x', log.params, 'id'))
		# catatan lama tanpa parameter dan pesan ber-placeholder: pakai teks tersimpan apa adanya
		self.assertEqual(i18n.scan_log_text('in_late', 'teks lama', '', 'en'), 'teks lama')
		self.assertEqual(i18n.scan_log_text('kode_tak_dikenal', 'teks lama', '', 'en'), 'teks lama')
		self.assertEqual(i18n.scan_log_text('in_late', 'teks lama', '{rusak', 'en'), 'teks lama')

	def test_default_status_and_leave_type_names_are_translated_but_custom_ones_are_kept(self):
		from attendance.models import AttendanceStatus
		self.client.cookies['mdi_lang'] = 'en'
		h = self.client.get(reverse('attendance-custom-dash')).content.decode()
		self.assertIn('Absent', h)
		AttendanceStatus.objects.filter(code='F').update(name='Mangkir')            # nama buatan admin tidak ditimpa
		self.assertIn('Mangkir', self.client.get(reverse('attendance-custom-dash')).content.decode())
		r = self.client.get(reverse('leave-new')).content.decode()
		self.assertIn('>Leave<', r)                                                  # opsi dropdown tipe lisensa bawaan
		self.assertNotIn('L -&gt; Lisensa', r)


class FormErrorTranslationTests(HrBase):
	"""Pesan galat bawaan Django (yang sebelumnya selalu Inggris) harus ikut bahasa pengguna."""
	ENGLISH = ['This field is required', 'Enter a valid', 'Select a valid choice', 'Ensure this value']

	def test_required_errors_follow_the_language_on_every_form(self):
		want = {'tet': 'Kampu ne\'e tenke prense.', 'en': 'This field is required.', 'id': 'Kolom ini wajib diisi.', 'pt': 'Este campo é obrigatório.'}
		e = self.emp('Maria')
		self.login('admin', self.emp('Admin'))
		posts = [reverse('employee-add'), reverse('leave-new'), reverse('placement-new', args=[e.pk]), reverse('attendance-custom-status-add'),
			reverse('attendance-custom-holiday-add')]
		for lang, text in want.items():
			self.client.cookies['mdi_lang'] = lang
			for url in posts:
				h = self.client.post(url, {'csrfmiddlewaretoken': 'x'}).content.decode()      # browser selalu mengirim token CSRF: POST tidak pernah benar-benar kosong
				from django.utils.html import escape
				self.assertIn(escape(text), h, (lang, url))
				if lang != 'en':
					for phrase in self.ENGLISH:
						self.assertNotIn(phrase, h, (lang, url, phrase))

	def test_invalid_date_number_choice_and_length_are_translated(self):
		self.login('admin', self.emp('Admin'))
		self.client.cookies['mdi_lang'] = 'id'
		h = self.client.post(reverse('employee-add'), {'first_name': 'X' * 60, 'date_of_birth': 'bukan-tanggal', 'status': 999,
			'phone': '1', 'nrf': ''}).content.decode()
		for text in ('Tanggal tidak valid.', 'Pilihan tidak valid.', 'Terlalu panjang (maks. 30 karakter).'):
			self.assertIn(text, h)
		for phrase in self.ENGLISH:
			self.assertNotIn(phrase, h)
		self.client.cookies['mdi_lang'] = 'pt'
		h = self.client.post(reverse('attendance-custom-year-add'), {'year': 'abc'}, follow=True).content.decode()
		self.assertIn('Introduza um número inteiro.', h)


class FourGroupTests(HrBase):
	"""Empat grup: admin, director, administrasaun, staff; pemindahan grup lama dan penetapan grup dari jabatan."""

	def test_legacy_groups_are_merged_into_the_four(self):
		from main import groups
		legacy = {'president': 'director', 'hr': 'administrasaun', 'logistik': 'administrasaun', 'resepsionis': 'staff', 'funsionario': 'staff', 'employee': 'staff'}
		users = {}
		for old in legacy:
			g = Group.objects.create(name=old)
			users[old] = User.objects.create_user('old_' + old)
			users[old].groups.add(g)
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		self.assertEqual(sorted(Group.objects.values_list('name', flat=True)), sorted(groups.GROUPS))
		for old, new in legacy.items():
			self.assertEqual(list(users[old].groups.values_list('name', flat=True)), [new], old)

	def test_position_rules(self):
		from main.groups import group_for_position as gp
		self.assertEqual(gp('Director Ezekutivu MDI'), 'director')
		self.assertEqual(gp('Assistente Adm & Finansa'), 'administrasaun')
		self.assertEqual(gp('Official Logistik'), 'administrasaun')
		self.assertEqual(gp('Director SIS-ASEAN Think Tank'), 'staff')                # bukan direktur eksekutif lembaga
		for p in ('Program Manager', 'Official Cleaner', 'MDI Volunteer IT Technik', 'Koord. Jeral Asuntu Transparansia no Akuntabilidade Sosial', '', None):
			self.assertEqual(gp(p), 'staff', p)

	def test_assign_command_dry_run_then_apply_never_touches_admin(self):
		from io import StringIO
		from employee.models import EmployeePosition
		from custom.models import Position
		boss, fin, plain, sysadm = self.emp('Bos'), self.emp('Fin'), self.emp('Biasa'), self.emp('Sis')
		for e, pos in ((boss, 'Director Ezekutivu'), (fin, 'Assistente Adm & Finansa'), (plain, 'Official Cleaner'), (sysadm, 'Director IT')):
			EmployeePosition.objects.update_or_create(employee=e, defaults={'position': Position.objects.create(name=pos)})
		us = {e.first_name: self.user('staff', e) for e in (boss, fin, plain)}
		us['Sis'] = self.user('admin', sysadm)
		names = lambda u: sorted(u.groups.values_list('name', flat=True))
		call_command('mdi_assign_groups', stdout=StringIO())
		self.assertEqual(names(us['Bos']), ['staff'])                         # tanpa --apply tidak ada yang berubah
		call_command('mdi_assign_groups', '--apply', stdout=StringIO())
		self.assertEqual((names(us['Bos']), names(us['Fin']), names(us['Biasa']), names(us['Sis'])),
						 (['director'], ['administrasaun'], ['staff'], ['admin']))

	def test_new_employee_account_gets_group_from_position(self):
		from custom.models import Position
		self.login('admin')
		pos = Position.objects.create(name='Official Logistik')
		d = {'first_name': 'Lia', 'last_name': 'Costa', 'date_of_birth': '1990-05-17', 'sex': 'Feto', 'status': 1, 'nrf': 'NRF-9',
			'position': pos.pk, 'division': self.div.pk, 'phone': '', 'email': '', 'create_account': 'on'}
		self.client.post(reverse('employee-add'), d)
		u = EmployeeUser.objects.get(employee__first_name='Lia').user
		self.assertEqual(list(u.groups.values_list('name', flat=True)), ['administrasaun'])

	def test_staff_list_shows_group_and_filters_by_it(self):
		a, b = self.emp('Aaa'), self.emp('Bbb')
		self.user('director', a)
		self.user('staff', b)
		self.login('administrasaun')
		html = self.client.get(reverse('staff-list')).content.decode()
		self.assertIn('badge-danger rounded-pill px-2">director', html)
		only = self.client.get(reverse('staff-list'), {'grp': 'director'}).content.decode()
		self.assertIn('Aaa', only)
		self.assertNotIn('Bbb', only)
		none = self.client.get(reverse('staff-list'), {'grp': 'none'}).content.decode()
		self.assertNotIn('Aaa', none)

	def test_role_matrix(self):
		from main import roles
		for g, want in {'admin': dict(employee_edit=1, leave_approver=1, asset_manager=1, health_payer=1, kts_verify=1, kts_dispose=1, kts_register=0),
						'director': dict(employee_edit=0, leave_approver=1, asset_manager=0, health_payer=0, kts_verify=0, kts_dispose=1, kts_register=0),
						'administrasaun': dict(employee_edit=0, leave_approver=0, asset_manager=1, health_payer=1, kts_verify=1, kts_dispose=0, kts_register=0),
						'staff': dict(employee_edit=0, leave_approver=0, asset_manager=0, health_payer=0, kts_verify=0, kts_dispose=0, kts_register=1)}.items():
			u = self.user(g)
			for key, ok in want.items():
				self.assertEqual(roles.has_role(u, key.upper() + '_GROUPS'), bool(ok), (g, key))
			self.assertTrue(roles.has_role(u, 'LEAVE_REQUEST_GROUPS'), g)        # semua grup boleh mengajukan lisensa
			self.assertTrue(roles.has_role(u, 'KTS_OUT_GROUPS'), g)              # semua grup boleh membuat surat keluar


class AccountTests(HrBase):
	def test_requires_login(self):
		for n in ('account', 'password-change'):
			self.assertEqual(self.client.get(reverse(n)).status_code, 302, n)

	def test_menu_has_account_password_and_logout_for_every_group(self):
		for g in ('admin', 'director', 'administrasaun', 'staff'):
			self.login(g, self.emp('M' + g))
			h = self.client.get(reverse('home')).content.decode()
			self.assertIn('href="%s"' % reverse('account'), h, g)
			self.assertIn('href="%s"' % reverse('password-change'), h, g)
			self.assertIn('action="%s"' % reverse('logout'), h, g)

	def test_account_page_shows_group_and_employee(self):
		e = self.emp('Maria', 'Silva')
		self.login('director', e)
		r = self.client.get(reverse('account'))
		self.assertContains(r, 'Maria')
		self.assertContains(r, 'director')

	def test_change_password_rules_and_keeps_session(self):
		u = self.login('staff', self.emp('Ana'))
		u.set_password('Lama-12345'); u.save()
		self.client.force_login(u)
		url = reverse('password-change')
		def post(old, n1, n2):
			return self.client.post(url, {'old': old, 'new1': n1, 'new2': n2})
		self.assertContains(post('salah', 'Baru-98765x', 'Baru-98765x'), 'tidak benar' if False else 'text-danger')       # sandi lama salah
		self.assertContains(post('Lama-12345', 'Baru-98765x', 'beda-98765x'), 'text-danger')
		self.assertContains(post('Lama-12345', '12345678', '12345678'), 'text-danger')                                    # terlalu lemah
		self.assertContains(post('Lama-12345', 'Lama-12345', 'Lama-12345'), 'text-danger')                                # sama dengan lama
		u.refresh_from_db()
		self.assertTrue(u.check_password('Lama-12345'))
		r = post('Lama-12345', 'Baru-98765x', 'Baru-98765x')
		self.assertRedirects(r, reverse('account'), fetch_redirect_response=False)
		u.refresh_from_db()
		self.assertTrue(u.check_password('Baru-98765x'))
		self.assertEqual(self.client.get(reverse('home')).status_code, 200)       # sesi tetap berlaku

	def test_password_pages_in_four_languages(self):
		self.login('staff', self.emp('Ana'))
		for lang, word in (('tet', 'Troka password'), ('en', 'Change password'), ('id', 'Ganti kata sandi'), ('pt', 'Alterar palavra-passe')):
			self.client.cookies['mdi_lang'] = lang
			self.assertContains(self.client.get(reverse('password-change')), word)


class AdminResetPasswordTests(HrBase):
	def setUp(self):
		super().setUp()
		self.target = self.emp('Maria', 'Silva')
		self.tu = self.user('staff', self.target)
		self.tu.set_password('Rahasia-123'); self.tu.save()

	def reset(self, group='admin'):
		self.login(group, self.emp('Op' + group))
		return self.client.post(reverse('staff-reset-password', args=[self.target.pk]))

	def test_only_admin_and_post_only(self):
		for g in ('director', 'administrasaun', 'staff'):
			self.assertEqual(self.reset(g).status_code, 403, g)
		self.tu.refresh_from_db()
		self.assertTrue(self.tu.check_password('Rahasia-123'))
		self.login('admin', self.emp('Adm'))
		self.assertEqual(self.client.get(reverse('staff-reset-password', args=[self.target.pk])).status_code, 405)

	def test_reset_sets_default_password_and_forces_change(self):
		from django.conf import settings
		from django.test import Client
		self.assertEqual(settings.MDI_DEFAULT_PASSWORD, 'mdi@#2026')
		self.assertEqual(self.reset().status_code, 302)
		self.tu.refresh_from_db()
		self.assertTrue(self.tu.check_password('mdi@#2026'))
		self.assertTrue(self.tu.must_change.__class__.objects.filter(user=self.tu).exists())
		c = Client()
		self.assertTrue(c.login(username=self.tu.username, password='mdi@#2026'))
		for url in (reverse('home'), reverse('account'), reverse('kts-dash')):                      # semua halaman dialihkan
			self.assertRedirects(c.get(url), reverse('password-change'), fetch_redirect_response=False)
		self.assertContains(c.get(reverse('password-change')), 'direset oleh admin' if False else 'alert-warning')
		def post(n):
			return c.post(reverse('password-change'), {'old': 'mdi@#2026', 'new1': n, 'new2': n})
		self.assertContains(post('mdi@#2026'), 'text-danger')                                       # tidak boleh tetap sandi awal
		self.assertRedirects(post('Baru-98765x'), reverse('account'), fetch_redirect_response=False)
		self.assertEqual(c.get(reverse('home')).status_code, 200)                                    # bebas setelah mengganti
		self.tu.refresh_from_db()
		self.assertTrue(self.tu.check_password('Baru-98765x'))

	def test_old_session_is_logged_out_and_logout_still_works(self):
		from django.test import Client
		old = Client(); old.force_login(self.tu)
		self.assertEqual(old.get(reverse('home')).status_code, 200)
		self.reset()
		self.assertEqual(old.get(reverse('home')).status_code, 302)                                  # sesi lama tidak berlaku
		c = Client(); c.login(username=self.tu.username, password='mdi@#2026')
		self.assertEqual(c.post(reverse('logout')).status_code, 302)                                 # keluar tetap boleh

	def test_cannot_reset_own_or_accountless(self):
		adm = self.emp('Adm')
		au = self.user('admin', adm)
		self.client.force_login(au)
		self.client.post(reverse('staff-reset-password', args=[adm.pk]))
		au.refresh_from_db()
		self.assertFalse(au.check_password('mdi@#2026'))
		no_acc = self.emp('Tanpa')
		self.assertEqual(self.client.post(reverse('staff-reset-password', args=[no_acc.pk])).status_code, 302)

	def test_button_only_for_admin_on_rows_with_account(self):
		self.login('admin', self.emp('Adm'))
		h = self.client.get(reverse('staff-list')).content.decode()
		self.assertIn(reverse('staff-reset-password', args=[self.target.pk]), h)
		self.emp('Tanpa')
		self.assertEqual(h.count('reset-password/'), 1)
		self.login('administrasaun')
		self.assertNotIn('reset-password/', self.client.get(reverse('staff-list')).content.decode())

	def test_reset_is_audited_and_content_uses_container(self):
		from django.contrib.admin.models import LogEntry
		self.reset()
		self.assertEqual(LogEntry.objects.filter(object_id=str(self.tu.pk), change_message='password reset to default').count(), 1)
		h = self.client.get(reverse('staff-list')).content.decode()
		self.assertNotIn('container-fluid', h[h.index('role="main"'):])


class SimplifiedOrganisationTests(HrBase):
	def test_only_division_remains_as_the_single_unit(self):
		from django.apps import apps
		for gone in ('DG', 'Department', 'Section'):
			with self.assertRaises(LookupError):
				apps.get_model('custom', gone)
		self.assertFalse(any(f.name in ('dg', 'department', 'section') for f in apps.get_model('employee', 'EmployeeDivision')._meta.get_fields()))

	def test_setup_seeds_the_two_programs_once(self):
		from custom.models import Division
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		names = set(Division.objects.values_list('name', flat=True))
		self.assertTrue({'Program Nasional', 'ISIS - Programs ASEAN Think Tank'} <= names)
		self.assertEqual(Division.objects.filter(name='Program Nasional').count(), 1)

	def test_new_employee_form_has_program_but_no_dg_department_section(self):
		self.login('admin')
		h = self.client.get(reverse('employee-add')).content.decode()
		self.assertIn('name="division"', h)
		for gone in ('name="dg"', 'name="department"', 'name="section"', 'hierarchy.js'):
			self.assertNotIn(gone, h)

	def test_new_account_must_change_password_at_first_login(self):
		from django.test import Client
		self.login('admin')
		d = {'first_name': 'Baru', 'last_name': 'Sekali', 'date_of_birth': '1990-05-17', 'sex': 'Feto', 'status': 1, 'nrf': 'NRF-77',
			'position': self.pos1.pk, 'division': self.div.pk, 'phone': '', 'email': '', 'create_account': 'on'}
		r = self.client.post(reverse('employee-add'), d, follow=True)
		pw = [m for m in r.context['messages']] if r.context else []
		u = EmployeeUser.objects.get(employee__first_name='Baru').user
		self.assertTrue(u.must_change.__class__.objects.filter(user=u).exists())
		c = Client()
		c.force_login(u)
		self.assertRedirects(c.get(reverse('home')), reverse('password-change'), fetch_redirect_response=False)


class ForgotPasswordTests(HrBase):
	"""Lupa kata sandi lewat email: tidak membocorkan akun, tautan sekali pakai, wajib-ganti terhapus, dibatasi per IP."""

	def setUp(self):
		super().setUp()
		from django.core import mail
		self.mail = mail
		self.maria = self.emp('Maria', 'Silva')
		self.u = self.user('staff', self.maria)
		self.u.email = 'maria@mdi.tl'
		self.u.set_password('Lama-12345x'); self.u.save()

	def ask(self, email='maria@mdi.tl'):
		return self.client.post(reverse('password-reset'), {'email': email})

	def link(self):
		import re
		body = self.mail.outbox[-1].body
		return re.search(r'https?://[^\s]+/account/reset/[^\s]+/', body).group(0)

	def test_login_page_links_to_forgot(self):
		self.assertContains(self.client.get(reverse('login')), reverse('password-reset'))

	def test_registered_email_gets_a_link_unknown_does_not_and_response_is_identical(self):
		r1, r2 = self.ask(), self.ask('orang@lain.org')
		self.assertRedirects(r1, reverse('password-reset-done'), fetch_redirect_response=False)
		self.assertRedirects(r2, reverse('password-reset-done'), fetch_redirect_response=False)
		self.assertEqual(len(self.mail.outbox), 1)
		m = self.mail.outbox[0]
		self.assertEqual(m.to, ['maria@mdi.tl'])
		self.assertIn(self.u.username, m.body)
		self.assertNotIn('Lama-12345x', m.body)
		self.assertIn('/account/reset/', m.body)

	def test_full_flow_sets_password_and_clears_forced_change(self):
		from django.test import Client
		from main import middleware
		from main.models import MustChangePassword
		MustChangePassword.objects.create(user=self.u)
		middleware.set_flag(self.u.pk, True)
		self.ask()
		c = Client()
		r = c.get(self.link().replace('http://testserver', '').replace('https://testserver', ''), follow=True)
		self.assertContains(r, 'name="new_password1"')
		set_url = r.redirect_chain[-1][0]
		bad = c.post(set_url, {'new_password1': '12345678', 'new_password2': '12345678'})
		self.assertContains(bad, 'lg-alert')
		mismatch = c.post(set_url, {'new_password1': 'Baru-98765x', 'new_password2': 'Beda-98765x'})
		self.assertContains(mismatch, 'lg-alert')
		default = c.post(set_url, {'new_password1': 'mdi@#2026', 'new_password2': 'mdi@#2026'})
		self.assertContains(default, 'lg-alert')
		ok = c.post(set_url, {'new_password1': 'Baru-98765x', 'new_password2': 'Baru-98765x'})
		self.assertRedirects(ok, reverse('password-reset-complete'), fetch_redirect_response=False)
		self.u.refresh_from_db()
		self.assertTrue(self.u.check_password('Baru-98765x'))
		self.assertFalse(MustChangePassword.objects.filter(user=self.u).exists())
		self.assertTrue(Client().login(username=self.u.username, password='Baru-98765x'))

	def test_link_is_single_use_and_tampered_link_is_invalid(self):
		from django.test import Client
		self.ask()
		url = self.link().replace('http://testserver', '')
		c = Client()
		r = c.get(url, follow=True)
		set_url = r.redirect_chain[-1][0]
		c.post(set_url, {'new_password1': 'Baru-98765x', 'new_password2': 'Baru-98765x'})
		self.assertContains(Client().get(url, follow=True), reverse('password-reset'))     # tautan lama: minta baru
		self.assertContains(Client().get(url[:-6] + 'zzzzz/', follow=True), reverse('password-reset'))

	def test_inactive_user_gets_no_mail(self):
		self.u.is_active = False
		self.u.save()
		self.ask()
		self.assertEqual(len(self.mail.outbox), 0)

	def test_requests_are_throttled_per_ip(self):
		for _ in range(15):
			self.ask()
		self.assertEqual(len(self.mail.outbox), 10)

	def test_mail_and_pages_follow_language(self):
		for lang, word in (('en', 'reset your password'), ('id', 'atur ulang kata sandi'), ('pt', 'repor a palavra-passe'), ('tet', 'troka password')):
			self.client.cookies['mdi_lang'] = lang
			self.assertContains(self.client.get(reverse('password-reset')), 'Email')
			self.mail.outbox.clear()
			from django.core.cache import cache
			cache.clear()
			self.ask()
			self.assertIn(word, self.mail.outbox[0].subject.lower() + self.mail.outbox[0].body.lower(), lang)

	def test_email_is_copied_to_the_account_when_the_employee_is_saved(self):
		self.login('admin', self.emp('Adm'))
		d = {'first_name': 'Maria', 'last_name': 'Silva', 'date_of_birth': '1990-05-17', 'sex': 'Feto', 'status': 1, 'nrf': '',
			 'position': self.pos1.pk, 'division': self.div.pk, 'phone': '', 'email': 'baru@mdi.tl'}
		r = self.client.post(reverse('employee-edit', args=[self.maria.pk]), d)
		self.assertEqual(r.status_code, 302)
		self.u.refresh_from_db()
		self.assertEqual(self.u.email, 'baru@mdi.tl')


class UserAdminPageTests(HrBase):
	"""Halaman Pengguna (admin saja): daftar, ganti grup, reset, cetak, Excel, lembar akses."""

	def setUp(self):
		super().setUp()
		from django.conf import settings
		self.D = settings.MDI_DEFAULT_PASSWORD
		self.adm = self.user('admin', self.emp('Adm', 'Sis'))
		self.maria = self.user('staff', self.emp('Maria', 'Silva'))
		self.maria.set_password(self.D); self.maria.save()
		self.joao = self.user('staff', self.emp('Joao', 'Soares'))
		self.joao.set_password('Sandi-Pribadi-77x'); self.joao.save()
		self.client.force_login(self.adm)

	def test_only_admin_can_open_any_user_page(self):
		urls = [reverse('user-list'), reverse('user-print'), reverse('user-xlsx')]
		posts = [reverse('user-slips'), reverse('user-group', args=[self.maria.pk]), reverse('user-reset', args=[self.maria.pk])]
		for g in ('director', 'administrasaun', 'staff'):
			self.login(g, self.emp('X' + g))
			for u in urls:
				self.assertEqual(self.client.get(u).status_code, 403, (g, u))
			for u in posts:
				self.assertEqual(self.client.post(u, {'group': 'admin', 'ids': [self.maria.pk]}).status_code, 403, (g, u))
		self.maria.refresh_from_db()
		self.assertEqual(list(self.maria.groups.values_list('name', flat=True)), ['staff'])
		self.client.logout()
		self.assertEqual(self.client.get(reverse('user-list')).status_code, 302)

	def test_list_shows_users_groups_and_filters(self):
		h = self.client.get(reverse('user-list')).content.decode()
		for text in (self.maria.username, self.joao.username, 'Maria Silva', 'staff', 'admin'):
			self.assertIn(text, h)
		only = self.client.get(reverse('user-list'), {'grp': 'admin'}).content.decode()
		self.assertIn(self.adm.username, only)
		self.assertNotIn(self.maria.username, only)
		self.assertIn(self.maria.username, self.client.get(reverse('user-list'), {'q': 'silva'}).content.decode())

	def test_change_group_replaces_only_the_four_groups_and_is_audited(self):
		from django.contrib.admin.models import LogEntry
		from django.contrib.auth.models import Group
		extra = Group.objects.create(name='lain-lain')
		self.maria.groups.add(extra)
		self.client.post(reverse('user-group', args=[self.maria.pk]), {'group': 'administrasaun'})
		self.assertEqual(sorted(self.maria.groups.values_list('name', flat=True)), ['administrasaun', 'lain-lain'])
		self.assertTrue(LogEntry.objects.filter(object_id=str(self.maria.pk), change_message='group -> administrasaun').exists())
		self.client.post(reverse('user-group', args=[self.maria.pk]), {'group': 'bukan-grup'})
		self.assertIn('administrasaun', self.maria.groups.values_list('name', flat=True))

	def test_cannot_change_own_group_or_demote_the_last_admin(self):
		self.client.post(reverse('user-group', args=[self.adm.pk]), {'group': 'staff'})
		self.assertEqual(list(self.adm.groups.values_list('name', flat=True)), ['admin'])
		other = self.user('admin', self.emp('Dua', 'Admin'))
		self.client.force_login(other)
		self.client.post(reverse('user-group', args=[self.adm.pk]), {'group': 'staff'})        # masih ada 'other' + self.adm -> boleh
		self.assertEqual(list(self.adm.groups.values_list('name', flat=True)), ['staff'])
		self.client.post(reverse('user-group', args=[other.pk]), {'group': 'staff'})           # diri sendiri: ditolak
		self.assertEqual(list(other.groups.values_list('name', flat=True)), ['admin'])
		third = self.user('staff', self.emp('Tiga', 'X'))
		self.client.force_login(third.__class__.objects.get(pk=self.adm.pk))                   # self.adm kini staff -> tidak berhak
		self.assertEqual(self.client.post(reverse('user-group', args=[other.pk]), {'group': 'staff'}).status_code, 403)

	def test_reset_sets_default_password_and_forces_change(self):
		from main.models import MustChangePassword
		self.client.post(reverse('user-reset', args=[self.joao.pk]))
		self.joao.refresh_from_db()
		self.assertTrue(self.joao.check_password(self.D))
		self.assertTrue(MustChangePassword.objects.filter(user=self.joao).exists())
		self.client.post(reverse('user-reset', args=[self.adm.pk]))                           # akun sendiri ditolak
		self.adm.refresh_from_db()
		self.assertFalse(self.adm.check_password(self.D))

	def test_slips_show_only_default_passwords_never_a_changed_one(self):
		r = self.client.post(reverse('user-slips'), {'ids': [self.maria.pk, self.joao.pk]})
		h = r.content.decode()
		self.assertIn(self.maria.username, h)
		self.assertIn(self.D, h)                                                               # kata sandi awal Maria
		self.assertIn(self.joao.username, h)
		self.assertNotIn('Sandi-Pribadi-77x', h)                                               # kata sandi pribadi tidak pernah tampil
		self.assertEqual(h.count(self.D), 1)
		self.assertIn('no-store', r['Cache-Control'])
		self.assertEqual(self.client.post(reverse('user-slips'), {}).status_code, 302)        # tanpa pilihan

	def test_print_and_excel_contain_no_passwords_and_are_formula_safe(self):
		self.maria.email = '=cmd|calc@x.id'
		self.maria.save()
		self.assertNotIn(self.D, self.client.get(reverse('user-print')).content.decode())
		r = self.client.get(reverse('user-xlsx'))
		self.assertEqual(r.status_code, 200)
		self.assertIn('spreadsheetml', r['Content-Type'])
		import io
		from openpyxl import load_workbook
		ws = load_workbook(io.BytesIO(r.content)).active
		cells = [str(c.value) for row in ws.iter_rows() for c in row]
		self.assertIn(self.maria.username, cells)
		self.assertNotIn(self.D, ' '.join(cells))
		self.assertIn("'=cmd|calc@x.id", cells)                                                # rumus dinetralkan

	def test_menu_entry_only_for_admin(self):
		self.assertIn(reverse('user-list'), self.client.get(reverse('home')).content.decode())
		self.login('administrasaun', self.emp('Z'))
		self.assertNotIn(reverse('user-list'), self.client.get(reverse('home')).content.decode())


class GroupedNavbarTests(HrBase):
	"""Navbar admin dikelompokkan dalam dropdown dengan sub-dropdown; bagian lain tidak berubah."""

	def test_admin_navbar_has_groups_and_submenus(self):
		self.login('admin', self.emp('Adm'))
		html = self.client.get(reverse('home')).content.decode()
		nav = html.split('class="nav-links"')[1].split('</ul>')[0]
		self.assertIn('id="ddPeople"', nav)
		self.assertIn('id="ddServ"', nav)
		self.assertGreaterEqual(nav.count('dropdown-submenu'), 5)          # cuti, surat, aset, health, laporan
		self.assertLess(nav.count('class="nl'), 8)                          # tidak lagi deretan 12 menu sejajar

	def test_staff_sees_no_birthday_entry_or_people_group(self):
		self.login('staff', self.emp('Stf'))
		html = self.client.get(reverse('home')).content.decode()
		self.assertNotIn(reverse('notif-birthdays'), html)
		self.assertNotIn('id="ddPeople"', html)


class GroupPermissionPageTests(HrBase):
	"""Grup baru dan izinnya: hanya admin."""

	def test_only_admin_reaches_the_pages(self):
		from django.contrib.auth.models import Group
		g = Group.objects.create(name='Tamu')
		for grp in ('staff', 'director', 'administrasaun'):
			self.login(grp, self.emp('X' + grp))
			for name, args in (('group-list', []), ('group-edit', [g.pk])):
				self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403, (grp, name))
			self.assertEqual(self.client.post(reverse('group-create'), {'name': 'Hack'}).status_code, 403)
			self.assertEqual(self.client.post(reverse('group-edit', args=[g.pk]), {'perm': '1'}).status_code, 403)
			self.assertEqual(self.client.post(reverse('group-delete', args=[g.pk])).status_code, 403)
		self.assertEqual(Group.objects.filter(name='Hack').count(), 0)
		self.assertEqual(g.permissions.count(), 0)

	def test_admin_creates_group_sets_permissions_and_deletes(self):
		from django.contrib.admin.models import LogEntry
		from django.contrib.auth.models import Group, Permission
		self.login('admin', self.emp('Adm'))
		self.assertEqual(self.client.get(reverse('group-list')).status_code, 200)
		r = self.client.post(reverse('group-create'), {'name': '  Tim   Tamu '})
		g = Group.objects.get(name='Tim Tamu')
		self.assertRedirects(r, reverse('group-edit', args=[g.pk]))
		self.client.post(reverse('group-create'), {'name': 'tim tamu'})                 # duplikat (beda huruf) ditolak
		self.assertEqual(Group.objects.filter(name__iexact='tim tamu').count(), 1)
		p = Permission.objects.get(codename='view_employee')
		bad = Permission.objects.filter(content_type__app_label='sessions').first()
		self.client.post(reverse('group-edit', args=[g.pk]), {'perm': [str(p.pk), str(bad.pk) if bad else '0', 'abc']})
		self.assertEqual(list(g.permissions.values_list('codename', flat=True)), ['view_employee'])   # izin tersembunyi/rusak diabaikan
		self.assertContains(self.client.get(reverse('group-edit', args=[g.pk])), 'checked')
		self.assertTrue(LogEntry.objects.filter(object_id=str(g.pk)).count() >= 2)
		self.client.post(reverse('group-delete', args=[g.pk]))
		self.assertFalse(Group.objects.filter(pk=g.pk).exists())

	def test_core_groups_and_groups_with_members_cannot_be_deleted(self):
		from django.contrib.auth.models import Group
		self.login('admin', self.emp('Adm'))
		core = Group.objects.get(name='staff')
		self.client.post(reverse('group-delete', args=[core.pk]))
		self.assertTrue(Group.objects.filter(name='staff').exists())
		g = Group.objects.create(name='Tamu')
		g.user_set.add(self.user('staff', self.emp('Bob')))
		self.client.post(reverse('group-delete', args=[g.pk]))
		self.assertTrue(Group.objects.filter(pk=g.pk).exists())


class GroupRoleGrantTests(HrBase):
	"""Grup baru bisa diberi hak aplikasi (menu dan halaman); hak itu menambah, tidak menggantikan."""

	def setUp(self):
		super().setUp()
		from django.contrib.auth.models import Group
		self.g = Group.objects.create(name='Keuangan')

	def test_staff_in_new_group_gets_only_the_granted_pages(self):
		u = self.login('staff', self.emp('Kei'))
		self.assertEqual(self.client.get(reverse('health-all')).status_code, 403)
		u.groups.add(self.g)
		from main import grants
		self.assertEqual(self.client.get(reverse('health-all')).status_code, 403)         # grup baru belum diberi hak
		grants.set_grants(self.g, ['HEALTH_VIEW_ALL_GROUPS', 'BIRTHDAY_VIEW_GROUPS', 'qr:VIEWER_GROUPS', 'GROUP_ADMIN_GROUPS'])
		self.assertEqual(self.client.get(reverse('health-all')).status_code, 200)
		self.assertEqual(self.client.get(reverse('notif-birthdays')).status_code, 200)
		self.assertEqual(self.client.get(reverse('qr-today')).status_code, 200)
		self.assertEqual(self.client.get(reverse('leave-all')).status_code, 403)          # tidak diberikan
		self.assertEqual(self.client.get(reverse('group-list')).status_code, 403)         # hak tak terdaftar di katalog diabaikan
		self.assertNotContains(self.client.get(reverse('home')), reverse('leave-all'))
		self.assertContains(self.client.get(reverse('home')), reverse('health-all'))

	def test_admin_edits_roles_through_the_page_core_groups_untouched(self):
		from main import grants
		self.login('admin', self.emp('Adm'))
		self.client.post(reverse('group-edit', args=[self.g.pk]), {'role': ['KTS_OUT_GROUPS', 'EMPLOYEE_EDIT_GROUPS', 'bogus']})
		self.assertEqual(grants.of_group(self.g), {'KTS_OUT_GROUPS'})
		from django.contrib.auth.models import Group
		core = Group.objects.get(name='staff')
		self.client.post(reverse('group-edit', args=[core.pk]), {'role': ['LEAVE_APPROVER_GROUPS']})
		self.assertEqual(grants.of_group(core), set())

	def test_extra_groups_assignment_admin_only_and_not_on_self(self):
		from django.contrib.auth.models import Group
		adm = self.user('admin', self.emp('Adm'))
		target = self.user('staff', self.emp('Tgt'))
		self.client.force_login(adm)
		self.client.post(reverse('user-extra', args=[target.pk]), {'extra': ['Keuangan', 'admin']})
		self.assertEqual(sorted(target.groups.values_list('name', flat=True)), ['Keuangan', 'staff'])   # 'admin' (grup inti) diabaikan
		self.client.post(reverse('user-extra', args=[adm.pk]), {'extra': ['Keuangan']})
		self.assertFalse(adm.groups.filter(name='Keuangan').exists())
		self.client.force_login(target)
		self.assertEqual(self.client.post(reverse('user-extra', args=[target.pk]), {'extra': []}).status_code, 403)


class SetupSeedsHolidaysTests(TestCase):
	def test_setup_seeds_holidays_once_and_respects_deletions(self):
		from django.core.management import call_command
		from attendance.models import NacionalHoliday
		call_command('mdi_setup', verbosity=0)
		n = NacionalHoliday.objects.count()
		self.assertGreaterEqual(n, 14)
		NacionalHoliday.objects.filter(name='Natal').delete()
		call_command('mdi_setup', verbosity=0)
		self.assertEqual(NacionalHoliday.objects.count(), n - 1)          # tidak dibuat ulang
		NacionalHoliday.objects.all().delete()
		call_command('mdi_setup', verbosity=0, no_holidays=True)
		self.assertEqual(NacionalHoliday.objects.count(), 0)
