import datetime
import os
import shutil
import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from leave.models import Leaves
from main.tests import HrBase

from . import services
from .models import HealthClaim, HealthWindow, HealthWindowEvent

PDF = b'%PDF-1.4\n%fake but valid header\n'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 20
JPG = b'\xff\xd8\xff\xe0' + b'\x00' * 20


class HealthBase(HrBase):
	def setUp(self):
		super().setUp()
		self.tmp = tempfile.mkdtemp()
		self.addCleanup(shutil.rmtree, self.tmp, True)
		self._ov = override_settings(MEDIA_ROOT=self.tmp)
		self._ov.enable()
		self.addCleanup(self._ov.disable)
		self.maria = self.emp('Maria', 'Silva')
		self.boss = self.emp('Bos', 'Besar')
		HealthWindow.objects.update_or_create(pk=1, defaults={'is_open': True})        # pengajuan dibuka administrator

	def today(self):
		return timezone.localdate()

	def data(self, **kw):
		d = {'claim_date': (self.today() - datetime.timedelta(days=3)).isoformat(), 'description': 'Konsultasi',
			'receipt': SimpleUploadedFile('resibu.pdf', PDF, 'application/pdf')}
		d.update(kw)
		return d

	def submit(self, **kw):
		return self.client.post(reverse('health-new'), self.data(**kw))

	def claim(self, employee=None, amount='50', status='pending', **kw):
		c = HealthClaim(employee=employee or self.maria, claim_date=kw.pop('claim_date', self.today()), amount=Decimal(amount), status=status,
			receipt=SimpleUploadedFile('r.pdf', PDF), **kw)
		c.save()
		return c


class RequestTests(HealthBase):
	def test_staff_can_request_and_it_waits_for_approval(self):
		self.login('staff', self.maria)
		r = self.submit()
		self.assertRedirects(r, reverse('health-mine'))
		c = HealthClaim.objects.get()
		self.assertEqual((c.employee, c.status, c.amount, c.approved_amount), (self.maria, 'pending', Decimal('50.00'), None))      # bonus tetap US$ 50
		self.assertContains(self.client.get(reverse('health-mine')), 'Hein')

	def test_all_groups_can_open_the_form_but_need_a_linked_employee(self):
		for g in ('admin', 'staff', 'director', 'administrasaun', 'administrasaun', 'staff', 'staff'):
			self.login(g, self.emp('P' + g))
			self.assertEqual(self.client.get(reverse('health-new')).status_code, 200, g)
		self.login('staff')                                                       # akun tanpa pegawai tertaut
		self.assertEqual(self.client.post(reverse('health-new'), self.data()).status_code, 302)
		self.assertEqual(HealthClaim.objects.count(), 0)

	def test_validation(self):
		self.login('staff', self.maria)
		d = self.today()
		bad = [dict(claim_date=(d + datetime.timedelta(days=1)).isoformat()),                    # masa depan
			dict(claim_date=(d - datetime.timedelta(days=200)).isoformat()),                     # terlalu lama
			dict(receipt=SimpleUploadedFile('a.exe', b'MZ' + b'\x00' * 20)),                     # tipe salah
			dict(receipt=SimpleUploadedFile('a.pdf', b'<html>bukan pdf</html>')),                # isi bukan PDF
			dict(receipt=SimpleUploadedFile('a.png', PDF)),                                      # ekstensi tidak cocok dengan isi
			dict(receipt=SimpleUploadedFile('a.pdf', PDF + b'0' * (5 * 1024 * 1024 + 1)))]       # > 5 MB
		for b in bad:
			self.assertEqual(self.submit(**b).status_code, 200, list(b))
		self.assertEqual(HealthClaim.objects.count(), 0)

	def test_image_receipts_are_accepted_and_names_are_random_and_private(self):
		self.login('staff', self.maria)
		self.submit(receipt=SimpleUploadedFile('Foto Resibu.PNG', PNG), claim_date=(self.today() - datetime.timedelta(days=5)).isoformat())
		self.submit(receipt=SimpleUploadedFile('x.jpg', JPG), claim_date=(self.today() - datetime.timedelta(days=6)).isoformat())
		names = [c.receipt.name for c in HealthClaim.objects.all()]
		for n in names:
			self.assertRegex(n, r'^health_receipts/%d/[0-9a-f]{32}\.(png|jpg)$' % self.maria.pk)
			self.assertNotIn('Foto', n)
		self.assertEqual(len(set(names)), 2)

	def test_one_bonus_per_illness_but_rejected_ones_can_be_resubmitted(self):
		self.login('staff', self.maria)
		self.submit()
		self.submit()                                                              # tanggal sakit yang sama
		self.assertEqual(HealthClaim.objects.count(), 1)
		HealthClaim.objects.update(status='rejected')
		self.submit()
		self.assertEqual(HealthClaim.objects.count(), 2)

	def test_same_sick_leave_cannot_be_claimed_twice(self):
		lv = Leaves.objects.create(employee=self.maria, leave_type=self.lt, start_date=self.today(), end_date=self.today(), is_active=True, is_confirm=True)
		self.login('staff', self.maria)
		self.submit(leave=lv.pk)
		self.submit(leave=lv.pk, claim_date=(self.today() - datetime.timedelta(days=9)).isoformat())     # tanggal beda, cuti sama
		self.assertEqual(HealthClaim.objects.count(), 1)

	def test_the_amount_is_fixed_and_the_client_cannot_choose_it(self):
		self.login('staff', self.maria)
		self.submit(amount='9999')
		self.assertEqual(HealthClaim.objects.get().amount, Decimal('50.00'))

	def test_bonus_is_configurable_with_a_safe_default(self):
		self.assertEqual(services.bonus_amount(), Decimal('50.00'))
		for value, want in ((75, '75.00'), ('62.5', '62.50'), ('', '50.00'), ('abc', '50.00'), (0, '50.00'), (-3, '50.00')):
			with override_settings(MDI_HEALTH_BONUS=value):
				self.assertEqual(services.bonus_amount(), Decimal(want), value)
		self.login('staff', self.maria)
		with override_settings(MDI_HEALTH_BONUS=75):
			self.submit()
		self.assertEqual(HealthClaim.objects.get().amount, Decimal('75.00'))

	def test_optional_sick_leave_link_only_lists_own_approved_leaves(self):
		lt = self.lt
		mine = Leaves.objects.create(employee=self.maria, leave_type=lt, start_date=self.today(), end_date=self.today(), is_active=True, is_confirm=True)
		Leaves.objects.create(employee=self.maria, leave_type=lt, start_date=self.today(), end_date=self.today(), is_active=True, is_confirm=False)
		other = Leaves.objects.create(employee=self.boss, leave_type=lt, start_date=self.today(), end_date=self.today(), is_active=True, is_confirm=True)
		self.login('staff', self.maria)
		html = self.client.get(reverse('health-new')).content.decode()
		self.assertEqual(html.count('<option value="%d"' % mine.pk), 1)
		self.assertNotIn('<option value="%d"' % other.pk, html)
		self.submit(leave=other.pk)                                                # milik orang lain: ditolak
		self.assertEqual(HealthClaim.objects.count(), 0)
		self.submit(leave=mine.pk)
		self.assertEqual(HealthClaim.objects.get().leave, mine)

	def test_cancel_only_own_pending(self):
		c = self.claim()
		self.login('staff', self.boss)
		self.assertEqual(self.client.post(reverse('health-cancel', args=[c.pk])).status_code, 404)    # milik orang lain
		self.login('staff', self.maria)
		self.client.post(reverse('health-cancel', args=[c.pk]))
		self.assertEqual(HealthClaim.objects.count(), 0)
		d = self.claim(status='approved')
		self.client.post(reverse('health-cancel', args=[d.pk]))
		self.assertEqual(HealthClaim.objects.count(), 1)                          # sudah diputuskan: tidak bisa dibatalkan


class PrivacyAndReceiptTests(HealthBase):
	def test_only_owner_and_privileged_roles_can_download_the_receipt(self):
		c = self.claim()
		url = reverse('health-receipt', args=[c.pk])
		self.login('staff', self.maria)
		r = self.client.get(url)
		self.assertEqual(r.status_code, 200)
		self.assertIn('attachment', r['Content-Disposition'])
		self.assertEqual(r['X-Content-Type-Options'], 'nosniff')
		self.assertIn('no-store', r['Cache-Control'])
		self.assertEqual(b''.join(r.streaming_content), PDF)
		for g in ('administrasaun', 'director', 'admin'):
			self.login(g, self.emp('Z' + g))
			self.assertEqual(self.client.get(url).status_code, 200, g)
		for g in ('staff',):
			self.login(g, self.emp('Y' + g))
			self.assertEqual(self.client.get(url).status_code, 403, g)
		self.client.logout()
		self.assertEqual(self.client.get(url).status_code, 302)

	def test_missing_file_gives_404_not_500(self):
		c = self.claim()
		os.remove(c.receipt.path)
		self.login('administrasaun', self.emp('H'))
		self.assertEqual(self.client.get(reverse('health-receipt', args=[c.pk])).status_code, 404)

	def test_lists_are_private(self):
		self.claim(self.maria, '10')
		self.claim(self.boss, '20')
		self.login('staff', self.maria)
		h = self.client.get(reverse('health-mine')).content.decode()
		self.assertIn('US$ 10', h)
		self.assertNotIn('US$ 20', h)
		self.assertEqual(self.client.get(reverse('health-all')).status_code, 403)
		for g in ('administrasaun', 'director', 'admin'):
			self.login(g, self.emp('A' + g))
			h = self.client.get(reverse('health-all'), {'status': 'all'}).content.decode()
			self.assertIn('US$ 10', h)
			self.assertIn('US$ 20', h)

	def test_admin_does_not_expose_the_receipt_field(self):
		from django.contrib import admin
		ma = admin.site._registry[HealthClaim]
		self.assertIn('receipt', ma.exclude)


class DecisionTests(HealthBase):
	def test_president_approves_and_marks_paid(self):
		c = self.claim()
		self.login('director', self.boss)
		self.client.post(reverse('health-decide', args=[c.pk, 'approve']), {})
		c.refresh_from_db()
		self.assertEqual((c.status, c.approved_amount, c.decided_by.username.startswith('u_director')), ('approved', Decimal('50.00'), True))
		self.assertIsNotNone(c.decided_at)
		self.client.post(reverse('health-pay', args=[c.pk]))
		c.refresh_from_db()
		self.assertEqual(c.status, 'approved')                                     # direktur memutuskan; administrasi yang membayar
		self.login('administrasaun', self.emp('Kasir'))
		self.client.post(reverse('health-pay', args=[c.pk]))
		c.refresh_from_db()
		self.assertEqual(c.status, 'paid')
		self.assertIsNotNone(c.paid_at)

	def test_the_director_decides_not_the_admin(self):
		c = self.claim()
		for g in ('admin', 'administrasaun', 'staff', 'administrasaun', 'staff'):
			self.login(g, self.emp('Q' + g))
			self.assertEqual(self.client.post(reverse('health-decide', args=[c.pk, 'approve']), {}).status_code, 403, g)
			self.assertEqual(self.client.post(reverse('health-decide', args=[c.pk, 'reject']), {}).status_code, 403, g)
		c.refresh_from_db()
		self.assertEqual(c.status, 'pending')

	def test_admin_page_shows_no_approve_buttons_and_the_django_admin_is_read_only(self):
		from django.contrib import admin
		c = self.claim()
		self.login('admin', self.emp('Adm'))
		h = self.client.get(reverse('health-all')).content.decode()
		self.assertNotIn(reverse('health-decide', args=[c.pk, 'approve']), h)
		ma = admin.site._registry[HealthClaim]
		self.assertFalse(ma.has_add_permission(None))
		self.assertFalse(ma.has_change_permission(None))
		self.assertFalse(ma.has_delete_permission(None))

	def test_admin_and_director_can_mark_an_approved_claim_as_paid_others_cannot(self):
		c = self.claim(status='approved', approved_amount=Decimal('50'))
		for g in ('director', 'staff'):                                   # administrasi dan admin yang membayar; direktur hanya memutuskan
			self.login(g, self.emp('P' + g))
			self.assertEqual(self.client.post(reverse('health-pay', args=[c.pk])).status_code, 403, g)
		self.login('admin', self.emp('Adm2'))
		self.client.post(reverse('health-pay', args=[c.pk]))
		c.refresh_from_db()
		self.assertEqual(c.status, 'paid')
		d = self.claim(self.boss, status='pending')
		self.client.post(reverse('health-pay', args=[d.pk]))                      # belum disetujui: tidak bisa dibayar
		d.refresh_from_db()
		self.assertEqual(d.status, 'pending')

	def test_decisions_are_post_only(self):
		c = self.claim()
		self.login('director', self.boss)
		self.assertEqual(self.client.get(reverse('health-decide', args=[c.pk, 'approve'])).status_code, 405)
		self.assertEqual(self.client.get(reverse('health-pay', args=[c.pk])).status_code, 405)

	def test_cannot_approve_own_claim_or_decide_twice(self):
		own = self.claim(self.boss)
		self.login('director', self.boss)
		self.assertEqual(self.client.post(reverse('health-decide', args=[own.pk, 'approve']), {}).status_code, 403)
		own.refresh_from_db()
		self.assertEqual(own.status, 'pending')
		c = self.claim()
		self.client.post(reverse('health-decide', args=[c.pk, 'reject']), {'note': 'tidak lengkap'})
		self.client.post(reverse('health-decide', args=[c.pk, 'approve']), {})                              # sudah diputuskan
		c.refresh_from_db()
		self.assertEqual((c.status, c.decision_note), ('rejected', 'tidak lengkap'))
		self.client.post(reverse('health-pay', args=[c.pk]))                                                # ditolak: tak bisa dibayar
		c.refresh_from_db()
		self.assertEqual(c.status, 'rejected')

	def test_a_posted_amount_cannot_change_the_fixed_bonus(self):
		c = self.claim()
		self.login('director', self.boss)
		self.client.post(reverse('health-decide', args=[c.pk, 'approve']), {'approved_amount': '999'})
		c.refresh_from_db()
		self.assertEqual(c.approved_amount, Decimal('50.00'))

	@override_settings(MDI_HEALTH_BONUS=100, MDI_HEALTH_ANNUAL_LIMIT=150)
	def test_annual_limit_still_applies_per_employee_and_year(self):
		self.login('director', self.boss)
		a = self.claim(amount='100', claim_date=datetime.date(2026, 3, 1))
		b = self.claim(amount='100', claim_date=datetime.date(2026, 6, 1))
		c27 = self.claim(amount='100', claim_date=datetime.date(2027, 2, 1))
		other = self.claim(self.boss, amount='100', claim_date=datetime.date(2026, 2, 2))
		self.client.post(reverse('health-decide', args=[a.pk, 'approve']), {})
		self.client.post(reverse('health-decide', args=[b.pk, 'approve']), {})                               # 100 + 100 > 150: tidak bisa
		b.refresh_from_db()
		self.assertEqual(b.status, 'pending')
		self.client.post(reverse('health-decide', args=[c27.pk, 'approve']), {})                             # tahun lain: batas baru
		c27.refresh_from_db()
		self.assertEqual(c27.status, 'approved')
		s = services.year_summary(self.maria, 2026)
		self.assertEqual((s['used'], s['limit'], s['left']), (Decimal('100.00'), Decimal('150'), Decimal('50.00')))

	def test_no_limit_by_default(self):
		self.assertIsNone(services.annual_limit())
		self.assertIsNone(services.year_summary(self.maria, 2026)['left'])

	def test_summary_is_shown_to_the_employee(self):
		with override_settings(MDI_HEALTH_ANNUAL_LIMIT=500):
			self.login('staff', self.maria)
			h = self.client.get(reverse('health-mine')).content.decode()
		self.assertIn('Limite tinan-tinan: US$ 500', h)
		self.assertIn('Sobra: US$ 500', h)
		self.assertIn('US$ 50', h)                                                  # bonus tetap tampil di halaman

	def test_approve_button_only_for_director_pending_not_own(self):
		c = self.claim(self.boss)
		other = self.claim(self.maria)
		self.login('director', self.boss)
		h = self.client.get(reverse('health-all')).content.decode()
		self.assertIn(reverse('health-decide', args=[other.pk, 'approve']), h)
		self.assertNotIn(reverse('health-decide', args=[c.pk, 'approve']), h)
		self.assertNotIn('approved_amount', h)                                      # tidak ada isian jumlah lagi


class NotifAndI18nTests(HealthBase):
	def test_bell_counts_pending_health_for_approvers_and_broken_assets_for_managers(self):
		from assets.models import Asset, AssetCategory
		self.claim(self.maria)
		self.claim(self.boss)
		Asset.objects.create(code='B1', name='Rusak', category=AssetCategory.objects.first(), status='broken')
		self.login('director', self.boss)
		d = self.client.get(reverse('notif-badge')).json()
		self.assertEqual((d['health'], d['assets']), (1, 0))                        # klaim sendiri tidak dihitung; bukan pengelola aset
		self.login('admin', self.emp('Adm3'))
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['health'], 1)       # admin hanya melihat klaim direktur (klaim Bos)
		self.login('administrasaun', self.emp('Log'))
		d = self.client.get(reverse('notif-badge')).json()
		self.assertEqual((d['health'], d['assets']), (0, 1))
		self.login('staff', self.emp('H2'))
		d = self.client.get(reverse('notif-badge')).json()
		self.assertEqual((d['health'], d['assets']), (0, 0))

	def test_translations_and_privacy_hint_in_four_languages(self):
		self.login('staff', self.maria)
		want = {'tet': 'Husu bónus saúde', 'en': 'Request health care bonus', 'id': 'Ajukan bonus health care', 'pt': 'Pedir bónus de saúde'}
		for lang, text in want.items():
			self.client.cookies['mdi_lang'] = lang
			self.assertContains(self.client.get(reverse('health-new')), text)
		self.client.cookies['mdi_lang'] = 'id'
		self.submit()
		r = self.submit()
		self.assertContains(r, 'Sakit ini (tanggal atau cuti sakit yang sama) sudah diklaim.')
		self.assertContains(self.client.get(reverse('health-new')), 'Bonus health care tetap: US$ 50.00 per sakit.')

	def test_menu_entries_per_role(self):
		self.login('staff', self.maria)
		h = self.client.get(reverse('home')).content.decode()
		self.assertIn(reverse('health-new'), h)
		self.assertNotIn(reverse('health-all'), h)
		self.login('administrasaun', self.emp('H3'))
		self.assertIn(reverse('health-all'), self.client.get(reverse('home')).content.decode())


class DirectorClaimTests(HealthBase):
	"""Klaim milik direktur hanya disetujui admin; klaim lain tetap hanya oleh direktur."""

	def setUp(self):
		super().setUp()
		self.director_emp = self.emp('Direktur', 'Utama')
		self.director = self.login('director', self.director_emp)
		self.other_director_emp = self.emp('Direktur', 'Dua')
		self.other_director = self.user('director', self.other_director_emp)
		self.admin_emp = self.emp('Admin', 'Satu')
		self.admin_user = self.user('admin', self.admin_emp)
		self.dclaim = self.claim(self.director_emp)

	def post(self, user, claim, action='approve'):
		self.client.force_login(user)
		return self.client.post(reverse('health-decide', args=[claim.pk, action]), {})

	def test_admin_approves_the_directors_claim(self):
		r = self.post(self.admin_user, self.dclaim)
		self.assertEqual(r.status_code, 302)
		self.dclaim.refresh_from_db()
		self.assertEqual((self.dclaim.status, self.dclaim.approved_amount, self.dclaim.decided_by), ('approved', Decimal('50.00'), self.admin_user))

	def test_no_director_can_decide_a_directors_claim_not_even_a_colleague(self):
		for u in (self.director, self.other_director):
			self.assertEqual(self.post(u, self.dclaim).status_code, 403)
			self.assertEqual(self.post(u, self.dclaim, 'reject').status_code, 403)
		self.dclaim.refresh_from_db()
		self.assertEqual(self.dclaim.status, 'pending')

	def test_admin_still_cannot_decide_ordinary_claims(self):
		c = self.claim(self.maria)
		self.assertEqual(self.post(self.admin_user, c).status_code, 403)
		self.assertEqual(self.post(self.director, c).status_code, 302)
		c.refresh_from_db()
		self.assertEqual(c.status, 'approved')

	def test_admin_cannot_approve_own_claim(self):
		own = self.claim(self.admin_emp)
		self.assertEqual(self.post(self.admin_user, own).status_code, 403)
		self.assertEqual(self.post(self.director, own).status_code, 302)          # klaim admin disetujui direktur
		own.refresh_from_db()
		self.assertEqual(own.status, 'approved')

	def test_buttons_follow_the_rule_on_the_list(self):
		c = self.claim(self.maria)
		self.client.force_login(self.admin_user)
		h = self.client.get(reverse('health-all')).content.decode()
		self.assertIn(reverse('health-decide', args=[self.dclaim.pk, 'approve']), h)
		self.assertNotIn(reverse('health-decide', args=[c.pk, 'approve']), h)
		self.client.force_login(self.director)
		h = self.client.get(reverse('health-all')).content.decode()
		self.assertIn(reverse('health-decide', args=[c.pk, 'approve']), h)
		self.assertNotIn(reverse('health-decide', args=[self.dclaim.pk, 'approve']), h)

	def test_bell_counts_follow_the_rule(self):
		c = self.claim(self.maria)
		self.client.force_login(self.admin_user)
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['health'], 1)      # hanya klaim direktur
		self.client.force_login(self.director)
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['health'], 1)      # klaim Maria (klaim sendiri tidak dihitung)
		HealthClaim.objects.filter(pk=self.dclaim.pk).update(status='approved')
		self.client.force_login(self.admin_user)
		self.assertEqual(self.client.get(reverse('notif-badge')).json()['health'], 0)

	def test_paid_marking_unchanged(self):
		self.post(self.admin_user, self.dclaim)
		self.client.force_login(self.admin_user)
		self.client.post(reverse('health-pay', args=[self.dclaim.pk]))
		self.dclaim.refresh_from_db()
		self.assertEqual(self.dclaim.status, 'paid')


class WindowTests(HealthBase):
	"""Pengajuan klaim hanya jalan saat dibuka administrator; staf tetap bisa melihat klaim miliknya."""

	def setUp(self):
		super().setUp()
		HealthWindow.objects.all().delete()                                   # bawaan: tertutup

	def test_closed_by_default_blocks_staff_but_not_viewing(self):
		self.login('staff', self.maria)
		r = self.client.get(reverse('health-mine'))
		self.assertEqual(r.status_code, 200)
		self.assertNotContains(r, 'btn-mdi" href="%s' % reverse('health-new'))
		self.assertContains(r, 'fa-lock')
		self.assertRedirects(self.client.get(reverse('health-new')), reverse('health-mine'))
		self.assertEqual(self.client.post(reverse('health-new'), self.data()).status_code, 302)
		self.assertEqual(HealthClaim.objects.count(), 0)

	def test_only_window_groups_can_toggle(self):
		for g in ('staff', 'director'):
			self.login(g, self.emp('X' + g))
			self.assertEqual(self.client.get(reverse('health-window')).status_code, 403, g)
			self.assertEqual(self.client.post(reverse('health-window'), {'action': 'open'}).status_code, 403, g)
		self.assertFalse(services.is_open())
		self.login('administrasaun', self.emp('Adm'))
		self.client.post(reverse('health-window'), {'action': 'open'})
		self.assertTrue(services.is_open())

	def test_open_then_staff_can_submit_then_close(self):
		admin = self.user('admin', self.emp('Boss'))
		services.set_window(admin, True, note='Des')
		self.login('staff', self.maria)
		self.assertRedirects(self.submit(), reverse('health-mine'))
		self.assertEqual(HealthClaim.objects.count(), 1)
		services.set_window(admin, False)
		self.submit()
		self.assertEqual(HealthClaim.objects.count(), 1)
		self.assertEqual(list(HealthWindowEvent.objects.values_list('opened', flat=True)), [False, True])

	def test_until_date_auto_closes_and_past_date_rejected(self):
		d = self.today()
		services.set_window(self.user('admin'), True, until=d)
		self.assertTrue(services.is_open(d))
		self.assertFalse(services.is_open(d + datetime.timedelta(days=1)))
		self.login('admin', self.emp('Boss'))
		self.client.post(reverse('health-window'), {'action': 'open', 'until': (d - datetime.timedelta(days=1)).isoformat()})
		self.assertEqual(HealthWindowEvent.objects.count(), 1)               # tanggal lampau ditolak
