"""测量到期提醒：空腹记录不误消餐后提醒。"""
from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.models import ElderProfile, Family, Profile

from .models import MeasurementPlan, MeasurementRecord
from .services import bp_chart, due_measurements, glucose_chart


class DueMeasurementTests(TestCase):
    def setUp(self):
        family = Family.objects.create(name="我家", invite_code="CCCCCC")
        user = User.objects.create_user(username="mom", password="test12345")
        Profile.objects.create(user=user, family=family, role="elder")
        self.elder = ElderProfile.objects.create(
            family=family, user=user, relation="妈妈", name="王秀兰")
        today = timezone.localdate()
        self.fasting = MeasurementPlan.objects.create(
            elder=self.elder, type="glucose", cycle_type="daily",
            start_date=today, time_label="空腹", remind_time=time(7, 0))
        self.post = MeasurementPlan.objects.create(
            elder=self.elder, type="glucose", cycle_type="daily",
            start_date=today, time_label="餐后2小时", remind_time=time(9, 0))

    def test_fasting_record_does_not_clear_postprandial(self):
        self.assertEqual(len(due_measurements(self.elder)), 2)
        MeasurementRecord.objects.create(
            elder=self.elder, plan=self.fasting, type="glucose",
            context="fasting", glucose_value="6.5")
        due = due_measurements(self.elder)
        self.assertEqual([p.id for p in due], [self.post.id])

    def test_chart_empty_ok(self):
        self.assertIsNone(bp_chart(self.elder))


class NewVitalTypeTests(TestCase):
    """血氧/心率/体重：到期提醒、录入校验、老人只看本人。"""

    def setUp(self):
        family = Family.objects.create(name="我家", invite_code="DDDDDD")
        self.dad_user = User.objects.create_user(username="dad2", password="x")
        Profile.objects.create(user=self.dad_user, family=family, role="elder")
        self.dad = ElderProfile.objects.create(
            family=family, user=self.dad_user, relation="爸爸", name="李建国")
        mom_user = User.objects.create_user(username="mom2", password="x")
        Profile.objects.create(user=mom_user, family=family, role="elder")
        self.mom = ElderProfile.objects.create(
            family=family, user=mom_user, relation="妈妈", name="王秀兰")
        self.spo2_plan = MeasurementPlan.objects.create(
            elder=self.dad, type="spo2", cycle_type="daily",
            start_date=timezone.localdate(), time_label="晨起")

    def test_spo2_plan_due_until_recorded(self):
        self.assertIn(self.spo2_plan, due_measurements(self.dad))
        MeasurementRecord.objects.create(
            elder=self.dad, plan=self.spo2_plan, type="spo2", value="97")
        self.assertNotIn(self.spo2_plan, due_measurements(self.dad))

    def test_record_form_range_validation(self):
        from .forms import MeasurementRecordForm
        base = {"measured_at": "2026-12-24T07:40"}
        bad = MeasurementRecordForm({**base, "type": "spo2", "value": "120"})
        self.assertFalse(bad.is_valid())
        self.assertIn("value", bad.errors)
        ok = MeasurementRecordForm({**base, "type": "weight", "value": "58.6"})
        self.assertTrue(ok.is_valid(), ok.errors)

    def test_elder_sees_only_own_spo2(self):
        MeasurementRecord.objects.create(
            elder=self.dad, type="spo2", value="97")
        # 妈妈账号绑定的档案是 mom，看不到爸爸的血氧卡片数值
        self.client.force_login(self.mom.user)
        resp = self.client.get("/elder/trends/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "还没有血氧记录")
        self.client.force_login(self.dad_user)
        resp = self.client.get("/elder/trends/")
        self.assertContains(resp, "血氧 95–100%")

    def test_plan_form_start_date_optional(self):
        # 开始日期不填默认今天。
        from .forms import MeasurementPlanForm
        form = MeasurementPlanForm({
            "type": "bp", "cycle_type": "daily", "interval_days": "1",
            "start_date": "", "time_label": "晨起", "remind_time": "07:30",
            "is_active": "on"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["start_date"], timezone.localdate())


class GlucoseChartAxisTests(TestCase):
    """血糖图横坐标按日期：同一天空腹/餐后落在同一处附近。"""

    def test_same_day_fasting_and_post_share_x(self):
        family = Family.objects.create(name="我家", invite_code="EEEEEE")
        elder = ElderProfile.objects.create(
            family=family, relation="妈妈", name="王秀兰")
        day = timezone.localdate() - timedelta(days=6)
        def at(d, h):
            return timezone.make_aware(datetime.combine(d, time(h, 0)))
        MeasurementRecord.objects.create(
            elder=elder, type="glucose", context="fasting",
            glucose_value="6.6", measured_at=at(day, 8))
        today = timezone.localdate()
        MeasurementRecord.objects.create(
            elder=elder, type="glucose", context="fasting",
            glucose_value="6.8", measured_at=at(today, 8))
        MeasurementRecord.objects.create(
            elder=elder, type="glucose", context="postprandial",
            glucose_value="8.4", measured_at=at(today, 16))
        chart = glucose_chart(elder)
        series = {row["name"]: row["points"] for row in chart["data"]["series"]}
        fasting_ts = series["空腹"][-1][0]
        post_ts = series["餐后"][-1][0]
        # 同一天只差钟点（8 小时），远小于跨 6 天的距离；餐后不在最左边。
        self.assertEqual(post_ts - fasting_ts, 8 * 3600 * 1000)
        self.assertGreater(post_ts, series["空腹"][0][0])
        self.assertIn("空腹血糖", chart["note"])
        self.assertNotIn("血压", chart["note"])
