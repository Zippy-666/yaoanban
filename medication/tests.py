"""验收清单核心项测试：隔离、越权、打卡防重、周期、宽限、依从率、种子幂等。"""
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import ElderProfile, Family, Profile

from .forms import MedicationForm
from .models import DoseRecord, Medication, MedicationSchedule
from .services import adherence_rate, check_in, ensure_dose_records


def make_family(name, code):
    return Family.objects.create(name=name, invite_code=code)


def make_user(username, family, role):
    user = User.objects.create_user(username=username, password="test12345")
    Profile.objects.create(user=user, family=family, role=role)
    return user


def make_med(elder, name="测试药", stock=10, cycle="daily", interval=1,
             weekdays="", start=None, times=(time(8, 0),)):
    med = Medication.objects.create(
        elder=elder, name=name, dose_quantity=Decimal("1"),
        stock=Decimal(stock), low_stock_threshold=Decimal("3"),
        start_date=start or timezone.localdate(), cycle_type=cycle,
        interval_days=interval, weekdays=weekdays, grace_minutes=120)
    for t in times:
        MedicationSchedule.objects.create(medication=med, time=t)
    return med


class BaseCase(TestCase):
    def setUp(self):
        self.family = make_family("我家", "AAAAAA")
        self.family_user = make_user("fam", self.family, "family")
        self.elder_user = make_user("mom", self.family, "elder")
        self.elder = ElderProfile.objects.create(
            family=self.family, user=self.elder_user,
            relation="妈妈", name="王秀兰")


class IsolationTests(BaseCase):
    def test_cross_family_404(self):
        other = make_family("别家", "BBBBBB")
        other_user = make_user("other", other, "family")
        self.client.force_login(other_user)
        resp = self.client.get(
            reverse("elder_detail", args=[self.elder.id]))
        self.assertEqual(resp.status_code, 404)

    def test_elder_cannot_access_family_pages(self):
        self.client.force_login(self.elder_user)
        resp = self.client.get(reverse("family_dashboard"))
        self.assertEqual(resp.status_code, 403)
        resp = self.client.get(reverse("medication_create", args=[self.elder.id]))
        self.assertEqual(resp.status_code, 403)

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse("family_dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/", resp.url)

    def test_root_redirects_by_role(self):
        self.client.force_login(self.family_user)
        self.assertRedirects(self.client.get("/"), reverse("family_dashboard"))
        self.client.force_login(self.elder_user)
        self.assertRedirects(self.client.get("/"), reverse("elder_today"))


class CheckInTests(BaseCase):
    def test_double_checkin_deducts_once(self):
        med = make_med(self.elder, stock=10)
        ensure_dose_records(self.elder)
        dose = DoseRecord.objects.get(medication=med)
        ok1, _ = check_in(dose.id, self.elder)
        ok2, _ = check_in(dose.id, self.elder)
        med.refresh_from_db()
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertEqual(med.stock, Decimal("9"))

    def test_stock_not_negative(self):
        med = make_med(self.elder, stock=0)
        ensure_dose_records(self.elder)
        dose = DoseRecord.objects.get(medication=med)
        ok, text = check_in(dose.id, self.elder)
        med.refresh_from_db()
        dose.refresh_from_db()
        self.assertFalse(ok)
        self.assertIn("库存不足", text)
        self.assertEqual(med.stock, Decimal("0"))
        self.assertEqual(dose.status, "pending")

    def test_ensure_records_idempotent(self):
        make_med(self.elder, times=(time(8, 0), time(12, 0), time(18, 0)))
        ensure_dose_records(self.elder)
        ensure_dose_records(self.elder)
        self.assertEqual(
            DoseRecord.objects.filter(
                scheduled_at__date=timezone.localdate()).count(), 3)


class CycleAndStatusTests(BaseCase):
    def test_every_n_days_anchor(self):
        today = timezone.localdate()
        # 隔天药：start 为锚点，start 当天和 +2 天有，+1 天没有。
        med = make_med(self.elder, cycle="every_n_days", interval=2,
                       start=today - timedelta(days=3))
        ensure_dose_records(self.elder)
        days = {d.scheduled_at.date()
                for d in DoseRecord.objects.filter(medication=med)}
        self.assertIn(today - timedelta(days=3), days)
        self.assertNotIn(today - timedelta(days=2), days)
        self.assertIn(today - timedelta(days=1), days)
        self.assertNotIn(today, days)

    def test_grace_period_status(self):
        med = make_med(self.elder)
        base = timezone.make_aware(
            datetime.combine(timezone.localdate(), time(8, 0)))
        dose = DoseRecord.objects.create(medication=med, scheduled_at=base)
        # 宽限 2 小时内：待确认；超过 2 小时：未服药提醒。
        self.assertEqual(
            dose.display_status(now=base + timedelta(hours=1))[0], "due")
        self.assertEqual(
            dose.display_status(now=base + timedelta(hours=2, minutes=1))[0],
            "overdue")
        # 补打卡记迟服；昨天没打卡记漏服。
        dose.status = "taken"
        dose.taken_at = base + timedelta(hours=3)
        self.assertEqual(dose.display_status()[0], "late")
        yesterday = DoseRecord.objects.create(
            medication=med, scheduled_at=base - timedelta(days=1))
        self.assertEqual(yesterday.display_status()[0], "missed")

    def test_adherence_excludes_future_doses(self):
        med = make_med(self.elder, times=(time(23, 59),))
        ensure_dose_records(self.elder)
        # 今天 23:59 的药还没到时间（除非测试正好在那一分钟跑），
        # 分母不应包含它；没有到期记录时返回 None 而不是 0。
        if timezone.localtime().time() < time(23, 59):
            self.assertIsNone(adherence_rate(self.elder, 7))


class SeedTests(TestCase):
    def test_seed_idempotent(self):
        call_command("seed_demo")
        counts1 = (User.objects.count(), ElderProfile.objects.count(),
                   Medication.objects.count(), DoseRecord.objects.count())
        call_command("seed_demo")
        counts2 = (User.objects.count(), ElderProfile.objects.count(),
                   Medication.objects.count(), DoseRecord.objects.count())
        self.assertEqual(counts1, counts2)
        self.assertEqual(ElderProfile.objects.count(), 2)
        self.assertTrue(
            Medication.objects.filter(name="降糖药",
                                      schedules__time=time(12, 0)).exists())


class FlexibleTimeTests(BaseCase):
    """不固定时间药物（钙片等保健品）+ 开始日期可不填。"""

    def form_data(self, **over):
        data = {
            "name": "钙片", "specification": "600mg/片", "dose_quantity": "1",
            "stock": "40", "low_stock_threshold": "10", "expiry_date": "",
            "start_date": "", "end_date": "", "timing_note": "after_meal",
            "cycle_type": "daily", "interval_days": "1", "grace_minutes": "120",
            "is_active": "on", "times_text": "",
        }
        data.update(over)
        return data

    def test_flexible_form_without_times_and_start_date(self):
        # 勾选不固定时间：不填服药时间、不填开始日期也能保存。
        form = MedicationForm(data=self.form_data(flexible_time="on"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["times_text"], [])
        self.assertEqual(form.cleaned_data["start_date"], timezone.localdate())

    def test_no_times_means_flexible(self):
        # 服药时间选填：不填时间保存成功，自动视为不固定时间。
        form = MedicationForm(data=self.form_data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["flexible_time"])
        self.assertEqual(form.cleaned_data["times_text"], [])
        # 填了时间则按固定时间。
        form = MedicationForm(data=self.form_data(times_text="08:00"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["flexible_time"])

    def test_flexible_dose_status_around_8pm(self):
        med = Medication.objects.create(
            elder=self.elder, name="钙片", dose_quantity=Decimal("1"),
            stock=Decimal("40"), start_date=timezone.localdate(),
            flexible_time=True)
        ensure_dose_records(self.elder)
        doses = list(DoseRecord.objects.filter(medication=med))
        self.assertEqual(len(doses), 1)  # 当日只生成一条
        dose = doses[0]
        self.assertEqual(timezone.localtime(dose.scheduled_at).time(),
                         time(20, 0))
        day = timezone.localdate()
        before = timezone.make_aware(datetime.combine(day, time(19, 59)))
        after = timezone.make_aware(datetime.combine(day, time(20, 1)))
        self.assertEqual(dose.display_status(now=before),
                         ("today", "今日服用"))
        self.assertEqual(dose.display_status(now=after)[0], "overdue")
        # 晚上打卡也算已服，不判迟服。
        dose.status, dose.taken_at = "taken", after
        self.assertEqual(dose.display_status(now=after)[0], "taken")


class BatchFixTests(BaseCase):
    """Jin 收集的 6 条问题里可自动验证的几条。"""

    def test_simple_password_can_register(self):
        resp = self.client.post(reverse("register"), {
            "role": "family", "username": "newfam",
            "password1": "1234", "password2": "1234",
            "family_name": "新家", "invite_code": ""})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.filter(username="newfam").exists())

    def test_unbound_elder_prompt_and_one_click_bind(self):
        # 老人已用邀请码加入家庭但未绑定档案：提示要说清已加入。
        unbound = make_user("dad_new", self.family, "elder")
        dad = ElderProfile.objects.create(
            family=self.family, relation="爸爸", name="李建国")
        self.client.force_login(unbound)
        resp = self.client.get(reverse("elder_today"))
        self.assertContains(resp, "已加入家庭")
        self.assertContains(resp, "绑定到档案")
        # 家属总览有待绑定入口，一键绑定后档案挂上账号。
        self.client.force_login(self.family_user)
        resp = self.client.get(reverse("family_dashboard"))
        self.assertContains(resp, "待绑定")
        self.assertContains(resp, "今日总览")
        self.assertNotContains(resp, "照护总览")
        resp = self.client.post(reverse("elder_bind", args=[dad.id]),
                                {"user_id": unbound.id})
        self.assertEqual(resp.status_code, 302)
        dad.refresh_from_db()
        self.assertEqual(dad.user_id, unbound.id)
