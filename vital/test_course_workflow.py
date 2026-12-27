from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import ElderProfile, Family, Profile
from medication.models import Appointment

from .models import MeasurementPlan, MeasurementRecord
from .services import plan_overview


class CourseWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        family = Family.objects.create(name="测试家庭", invite_code="COURSE")
        cls.caregiver = User.objects.create_user(username="caregiver")
        elder_user = User.objects.create_user(username="elder")
        Profile.objects.create(user=cls.caregiver, family=family, role="family")
        Profile.objects.create(user=elder_user, family=family, role="elder")
        cls.elder = ElderProfile.objects.create(
            family=family, user=elder_user, relation="妈妈", name="测试老人")
        cls.day = timezone.localdate() - timedelta(days=1)
        cls.measured_at = timezone.make_aware(datetime.combine(cls.day, time(8)))
        for type_, fields in {
            "bp": {"systolic": 123, "diastolic": 75, "pulse": 70},
            "glucose": {"glucose_value": "6.80", "context": "fasting"},
            "spo2": {"value": "98.00"},
            "heart_rate": {"value": "72.00"},
            "weight": {"value": "58.65"},
        }.items():
            MeasurementRecord.objects.create(elder=cls.elder, type=type_,
                                             measured_at=cls.measured_at, **fields)

    def setUp(self):
        self.client.force_login(self.caregiver)
        self.detail = reverse("elder_detail", args=[self.elder.id])
        self.charts = reverse("vital_charts", args=[self.elder.id])
        self.record = reverse("record_create", args=[self.elder.id])

    def test_five_tabs_render_one_panel_and_keep_selection(self):
        panels = ["medications", "appointments", "measurements", "trends", "records"]
        for selected in panels:
            with self.subTest(selected=selected):
                url = self.charts if selected == "trends" else f"{self.detail}?section={selected}"
                for _ in range(2):
                    response = self.client.get(url)
                    self.assertContains(response, f'id="{selected}"')
                    self.assertContains(response, 'aria-current="page"')
                    for other in set(panels) - {selected}:
                        self.assertNotContains(response, f'id="{other}"')

    def test_charts_use_echarts_with_json_data_on_both_ends(self):
        # 图表由 ECharts 画：页面引入 CDN、容器和后端注入的数据 JSON 都在，
        # 数据点是 [毫秒时间戳, 数值]，悬浮提示由前端按时间戳格式化。
        ts = int(self.measured_at.timestamp() * 1000)
        for url, prefix in ((self.charts, "chart"), (reverse("elder_trends"), "elder-chart")):
            if url != self.charts:
                self.client.force_login(self.elder.user)
            response = self.client.get(url)
            self.assertContains(
                response,
                "https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js")
            for name in ("bp", "glucose", "spo2", "heart_rate", "weight"):
                self.assertContains(response, f'id="{prefix}-{name}"')
                self.assertContains(response, f'id="{prefix}-{name}-data"')
            for value in ("123.0", "75.0", "6.8", "98.0", "72.0", "58.65"):
                self.assertContains(response, f"[{ts}, {value}]")

    def test_all_add_links_render_with_empty_charts_and_nonempty_charts(self):
        for empty in (False, True):
            if empty:
                self.elder.measurement_records.all().delete()
            charts = self.client.get(self.charts)
            chooser = self.client.get(self.detail, {"section": "records"})
            for kind, label in MeasurementPlan.TYPE_CHOICES:
                self.assertContains(charts, f'?type={kind}&amp;from=trends')
                self.assertContains(charts, f'aria-label="添加{label}记录"')
                self.assertContains(chooser, f'?type={kind}"')

    def test_each_record_form_has_only_relevant_fields_and_saves_to_origin(self):
        for kind, inputs in {
            "bp": {"systolic": "125", "diastolic": "78", "pulse": "71"},
            "glucose": {"glucose_value": "6.7", "context": "postprandial"},
            "spo2": {"value": "98"},
            "heart_rate": {"value": "75"},
            "weight": {"value": "60.25"},
        }.items():
            with self.subTest(kind=kind):
                url = f"{self.record}?type={kind}&from=trends"
                response = self.client.get(url)
                self.assertEqual(set(response.context["form"].fields), {"type", "measured_at", *inputs})
                self.assertContains(response, f'href="{self.charts}">← 返回数据图表')
                self.assertRedirects(self.client.post(url, {
                    "type": "wrong", "measured_at": self.measured_at.strftime("%Y-%m-%dT%H:%M"), **inputs,
                }), self.charts)
                saved = self.elder.measurement_records.latest("id")
                self.assertEqual(saved.type, kind)

    def test_record_back_links_follow_dashboard_plan_and_records(self):
        plan = MeasurementPlan.objects.create(
            elder=self.elder, type="bp", time_label="晨起", start_date=self.day)
        dashboard = reverse("family_dashboard")
        for query, url, label in [
            (f"plan={plan.id}&from=dashboard", dashboard, "今日总览"),
            (f"plan={plan.id}", f"{self.detail}?section=measurements", "测量计划"),
            ("type=bp", f"{self.detail}?section=records", "录入数据"),
        ]:
            response = self.client.get(f"{self.record}?{query}")
            self.assertContains(response, f'href="{url}">← 返回{label}')
        editor = reverse("elder_edit", args=[self.elder.id])
        for section, url in [("appointments", f"{self.detail}?section=appointments"),
                             ("trends", self.charts)]:
            response = self.client.get(f"{editor}?section={section}")
            self.assertContains(response, f'href="{url}">← 返回档案')

    def test_appointment_time_optional_and_calendar_data_present(self):
        Appointment.objects.create(elder=self.elder, date=self.day, hospital="旧医院")
        url = reverse("appointment_create", args=[self.elder.id])
        appointments = f"{self.detail}?section=appointments"
        self.assertContains(self.client.get(url), f'href="{appointments}">← 返回复诊安排')
        self.assertRedirects(self.client.post(url, {
            "date": self.day.isoformat(), "time": "14:30", "hospital": "新医院", "department": "心内科",
        }), appointments)
        saved = self.elder.appointments.get(hospital="新医院")
        self.assertEqual(saved.time, time(14, 30))
        response = self.client.get(appointments)
        for text in (f'data-date="{self.day.isoformat()}"', "14:30", "时间待定", "新医院", "心内科"):
            self.assertContains(response, text)

    def test_plan_overview_for_daily_interval_weekdays_and_inactive(self):
        day = timezone.localdate()
        plan = MeasurementPlan.objects.create(
            elder=self.elder, type="bp", time_label="晨起", start_date=day)
        self.assertEqual(plan_overview(plan, day), {"status": "今日待测", "due": True, "next_date": day})
        MeasurementRecord.objects.create(
            elder=self.elder, plan=plan, type="bp", systolic=115, diastolic=71)
        self.assertEqual(plan_overview(plan, day)["next_date"], day + timedelta(days=1))
        self.assertEqual(plan_overview(plan, day)["status"], "今日已测")
        plan.cycle_type, plan.interval_days = "every_n_days", 3
        self.assertEqual(plan_overview(plan, day)["next_date"], day + timedelta(days=3))
        plan.cycle_type, plan.weekdays = "weekdays", str((day.weekday() + 4) % 7)
        self.assertEqual(plan_overview(plan, day)["next_date"], day + timedelta(days=4))
        plan.is_active = False
        self.assertIsNone(plan_overview(plan, day)["next_date"])

    def test_elder_trends_self_record_entry_and_family_routes_forbidden(self):
        self.client.force_login(self.elder.user)
        response = self.client.get(reverse("elder_trends"))
        self.assertContains(response, "← 返回今日用药")
        # 长辈可以自己记测量（大按钮入口），但家属编辑页仍进不去。
        self.assertContains(response, "记一次测量")
        for url in (self.charts, self.record, reverse("plan_create", args=[self.elder.id]),
                    reverse("appointment_create", args=[self.elder.id])):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)


class RangeSwitchAndRenameTests(TestCase):
    """日/周/月/半年切换 + 录入数据/数据图表改名。"""

    @classmethod
    def setUpTestData(cls):
        family = Family.objects.create(name="范围家庭", invite_code="RANGE1")
        cls.caregiver = User.objects.create_user(username="range_caregiver")
        elder_user = User.objects.create_user(username="range_elder")
        cls.elder_user = elder_user
        Profile.objects.create(user=cls.caregiver, family=family, role="family")
        Profile.objects.create(user=elder_user, family=family, role="elder")
        cls.elder = ElderProfile.objects.create(
            family=family, user=elder_user, relation="妈妈", name="范围老人")
        today = timezone.localdate()
        # 今天一条、10 天前一条：日范围只剩今天，周范围也只剩今天，月/半年两条都在。
        for days_ago, systolic in [(0, 131), (10, 145)]:
            MeasurementRecord.objects.create(
                elder=cls.elder, type="bp", systolic=systolic, diastolic=82,
                measured_at=timezone.make_aware(datetime.combine(
                    today - timedelta(days=days_ago), time(8))))

    def test_range_filters_family_charts(self):
        self.client.force_login(self.caregiver)
        charts = reverse("vital_charts", args=[self.elder.id])
        day = self.client.get(charts + "?range=day")
        self.assertContains(day, "131")
        self.assertNotContains(day, "145")
        month = self.client.get(charts + "?range=month")
        self.assertContains(month, "145")
        half = self.client.get(charts + "?range=half")
        self.assertEqual(half.status_code, 200)
        bad = self.client.get(charts + "?range=xyz")
        self.assertEqual(bad.status_code, 200)  # 非法参数回退默认，不报错

    def test_range_switch_and_renames_render(self):
        self.client.force_login(self.caregiver)
        charts = self.client.get(reverse("vital_charts", args=[self.elder.id]))
        for label in ["日", "周", "月", "半年"]:
            self.assertContains(charts, f">{label}</a>")
        self.assertContains(charts, "数据图表")
        detail = self.client.get(reverse("elder_detail", args=[self.elder.id]))
        self.assertContains(detail, "录入数据")
        self.assertContains(detail, "数据图表")
        self.assertNotContains(detail, "录入记录")
        self.assertNotContains(detail, "趋势图")

    def test_elder_trends_range_default_week(self):
        self.client.force_login(self.elder_user)
        trends = reverse("elder_trends")
        default = self.client.get(trends)
        self.assertEqual(default.status_code, 200)
        self.assertContains(default, "我的变化")
        self.assertContains(default, '?range=week" aria-current="page">周</a>')
        month = self.client.get(trends + "?range=month")
        self.assertContains(month, '?range=month" aria-current="page">月</a>')


class ElderSelfRecordTests(TestCase):
    """长辈自己记测量：存本人档案，家属端立刻可见；记不到别人头上。"""

    @classmethod
    def setUpTestData(cls):
        family = Family.objects.create(name="自记家庭", invite_code="SELF01")
        cls.caregiver = User.objects.create_user(username="self_caregiver")
        cls.mom_user = User.objects.create_user(username="self_mom")
        cls.dad_user = User.objects.create_user(username="self_dad")
        cls.unbound_user = User.objects.create_user(username="self_unbound")
        Profile.objects.create(user=cls.caregiver, family=family, role="family")
        for user in (cls.mom_user, cls.dad_user, cls.unbound_user):
            Profile.objects.create(user=user, family=family, role="elder")
        cls.mom = ElderProfile.objects.create(
            family=family, user=cls.mom_user, relation="妈妈", name="自记妈妈")
        cls.dad = ElderProfile.objects.create(
            family=family, user=cls.dad_user, relation="爸爸", name="自记爸爸")

    def test_elder_record_visible_on_family_charts(self):
        self.client.force_login(self.mom_user)
        url = reverse("elder_record_create")
        page = self.client.get(url + "?type=glucose_fasting")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "← 返回我的变化")
        self.assertContains(page, "血糖 · 空腹")
        now = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(url, {
            "choice": "glucose_fasting", "glucose_value": "7.35",
            "measured_at": now})
        self.assertRedirects(response, reverse("elder_trends"))
        record = MeasurementRecord.objects.get(elder=self.mom, type="glucose")
        self.assertEqual(record.context, "fasting")
        self.assertEqual(str(record.glucose_value), "7.35")
        # 家属端数据图表立刻能看到同一条（同一数据库，天然同步）。
        self.client.force_login(self.caregiver)
        charts = self.client.get(reverse("vital_charts", args=[self.mom.id]))
        self.assertContains(charts, "7.35")

    def test_elder_cannot_record_for_someone_else(self):
        self.client.force_login(self.mom_user)
        now = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
        # 就算伪造传入爸爸的档案 id，也只会记到自己（妈妈）档案上。
        self.client.post(reverse("elder_record_create"), {
            "choice": "bp", "systolic": 128, "diastolic": 79,
            "measured_at": now, "elder": self.dad.id,
            "elder_id": self.dad.id})
        self.assertEqual(
            MeasurementRecord.objects.filter(elder=self.dad).count(), 0)
        self.assertEqual(
            MeasurementRecord.objects.filter(elder=self.mom, type="bp").count(), 1)

    def test_unbound_elder_gets_friendly_prompt(self):
        self.client.force_login(self.unbound_user)
        page = self.client.get(reverse("elder_record_create"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "还差家人把你的账号绑定到档案上")
        now = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
        self.client.post(reverse("elder_record_create"), {
            "choice": "weight", "value": "60.5", "measured_at": now})
        self.assertEqual(MeasurementRecord.objects.count(), 0)

    def test_entry_copy_does_not_make_user_call_self_elder(self):
        login = self.client.get(reverse("login"))
        self.assertContains(login, "我来管爸妈的药")
        self.assertContains(login, "我自己吃药")
        self.assertContains(login, "看提醒、打卡、记测量")
        self.assertNotContains(login, "我是老人")
        register = self.client.get(reverse("register"))
        self.assertContains(register, "我来管爸妈的药")
        self.assertContains(register, "我自己吃药")
        self.assertNotContains(register, "我是老人")
