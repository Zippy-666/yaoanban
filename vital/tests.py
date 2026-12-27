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


class RecordImportTests(TestCase):
    """文件导入：CSV/xlsx、重复跳过、坏行不中断、权限隔离。"""

    def setUp(self):
        from django.core.files.uploadedfile import SimpleUploadedFile  # noqa
        family = Family.objects.create(name="我家", invite_code="EEEEEE")
        self.family_user = User.objects.create_user(username="jin", password="x")
        Profile.objects.create(user=self.family_user, family=family, role="family")
        self.elder = ElderProfile.objects.create(
            family=family, relation="妈妈", name="王秀兰")
        from django.urls import reverse
        self.url = reverse("record_import", args=[self.elder.id])
        self.client.force_login(self.family_user)

    def _upload(self, name, content, content_type="text/csv"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post(self.url, {
            "action": "file",
            "data_file": SimpleUploadedFile(name, content, content_type=content_type)})

    def test_csv_import_and_duplicate_skip(self):
        csv_text = ("日期时间,类型,收缩压,舒张压,心率,血糖,血氧,体重\n"
                    "2026-12-20 08:00,血压,132,84,72,,,\n"
                    "2026/12/21,空腹血糖,,,,6.6,,\n"
                    "12-22 07:30,体重,,,,,,58.6\n")
        resp = self._upload("data.csv", csv_text.encode("utf-8-sig"))
        self.assertContains(resp, "成功 3 条")
        self.assertEqual(MeasurementRecord.objects.filter(elder=self.elder).count(), 3)
        resp = self._upload("data.csv", csv_text.encode("gbk"))  # gbk 也能读
        self.assertContains(resp, "重复跳过 3 条")
        self.assertEqual(MeasurementRecord.objects.filter(elder=self.elder).count(), 3)

    def test_xlsx_import(self):
        import io
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active
        ws.append(["日期时间", "类型", "收缩压", "舒张压", "心率", "血糖", "血氧", "体重"])
        ws.append([datetime(2026, 12, 20, 8, 0), "血压", 130, 82, 70, None, None, None])
        ws.append(["2026-12-20 08:05", "血氧", None, None, None, None, 97, None])
        buf = io.BytesIO(); wb.save(buf)
        resp = self._upload("data.xlsx", buf.getvalue(),
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertContains(resp, "成功 2 条")
        self.assertEqual(MeasurementRecord.objects.filter(elder=self.elder).count(), 2)

    def test_bad_rows_reported_not_fatal(self):
        csv_text = ("日期时间,类型,收缩压,舒张压,心率,血糖,血氧,体重\n"
                    "2026-12-20 08:00,血压,132,84,72,,,\n"
                    "不是日期,血压,132,84,72,,,\n"
                    "2026-12-20 09:00,血氧,,,,,120,\n"
                    "2026-12-20 10:00,未知类型,,,,,,\n"
                    "\n"
                    "2026-12-21 08:00,心率,,,75,,,\n")
        resp = self._upload("data.csv", csv_text.encode())
        self.assertContains(resp, "成功 2 条")
        self.assertContains(resp, "失败 3 条")
        self.assertContains(resp, "第 3 行")
        self.assertEqual(MeasurementRecord.objects.filter(elder=self.elder).count(), 2)

    def test_import_permission_isolation(self):
        other_family = Family.objects.create(name="别家", invite_code="FFFFFF")
        other_elder = ElderProfile.objects.create(
            family=other_family, relation="爸爸", name="李建国")
        from django.urls import reverse
        resp = self.client.get(reverse("record_import", args=[other_elder.id]))
        self.assertEqual(resp.status_code, 404)
        elder_user = User.objects.create_user(username="mom3", password="x")
        Profile.objects.create(user=elder_user, family=self.elder.family, role="elder")
        self.client.force_login(elder_user)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_alias_headers_and_title_row(self):
        # 标题行 + 别名表头（高压/低压/脉搏），无类型列按列推断
        csv_text = ("妈妈测量记录表,,,,\n"
                    "日期,高压,低压,脉搏,备注\n"
                    "2026年12月20日,132,84,72,晨起\n"
                    "2026-12-21,130,82,70,\n")
        resp = self._upload("alias.csv", csv_text.encode())
        self.assertContains(resp, "高压→收缩压")
        self.assertContains(resp, "脉搏→心率")
        # 每行拆血压+心率两条
        self.assertContains(resp, "成功 4 条")
        self.assertEqual(
            MeasurementRecord.objects.filter(elder=self.elder, type="bp").count(), 2)
        self.assertEqual(
            MeasurementRecord.objects.filter(
                elder=self.elder, type="heart_rate").count(), 2)

    def test_xlsx_header_on_sixth_row_empty_first_column(self):
        # GPT 模拟表：前 5 行空行/标题/说明，表头在第 6 行且首列为空
        import io
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active
        ws.append([])
        ws.append([None, "个人血压记录（模拟）"])
        ws.append([None, "血压记录"])
        ws.append([])
        ws.append([None, "2026-11-01 至 2026-12-27，虚构示例数据，非真实测量"])
        ws.append([None, "测量日期与时间", "收缩压（mmHg）", "舒张压（mmHg）",
                   "脉搏（次/分）", "备注"])
        ws.append([None, datetime(2026, 11, 1, 7, 52), 129, 79, 70, None])
        ws.append([None, datetime(2026, 11, 2, 7, 18), 131, 74, 69, None])
        buf = io.BytesIO(); wb.save(buf)
        resp = self._upload(
            "2026_11-12.xlsx", buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertContains(resp, "测量日期与时间→日期时间")
        self.assertContains(resp, "脉搏（次/分）→心率")
        # 每行拆血压+心率两条
        self.assertContains(resp, "成功 4 条")
        self.assertEqual(
            MeasurementRecord.objects.filter(elder=self.elder, type="bp").count(), 2)
        self.assertEqual(
            MeasurementRecord.objects.filter(
                elder=self.elder, type="heart_rate").count(), 2)

    def test_combined_bp_column_and_units(self):
        csv_text = ("时间,血压,血糖,血氧,体重\n"
                    "2026-12-20 08:00,132/84,6.6mmol/L,97%,58.6kg\n"
                    "2026-12-20 10:00,,8.9mmol/L,,\n")
        resp = self._upload("units.csv", csv_text.encode())
        self.assertContains(resp, "成功 5 条")  # 血压+空腹血糖+血氧+体重，+空腹血糖
        bp = MeasurementRecord.objects.get(elder=self.elder, type="bp")
        self.assertEqual((bp.systolic, bp.diastolic), (132, 84))
        self.assertEqual(
            MeasurementRecord.objects.filter(
                elder=self.elder, type="glucose", context="fasting").count(), 2)

    def test_one_row_many_metrics_split(self):
        csv_text = ("测量时间,收缩压（mmHg）,舒张压（mmHg）,心率（次/分）,体重（kg）\n"
                    "2026-12-20 08:00,135,85,75,59.0\n")
        resp = self._upload("many.csv", csv_text.encode())
        self.assertContains(resp, "成功 3 条")
        types = set(MeasurementRecord.objects.filter(elder=self.elder)
                    .values_list("type", flat=True))
        self.assertEqual(types, {"bp", "heart_rate", "weight"})

    def test_no_type_column_glucose_context(self):
        # 餐后血糖列名推断餐后；备注含餐后也推断餐后
        csv_text = ("日期,餐后血糖,备注\n"
                    "2026-12-20 10:00,9.1,\n"
                    "2026-12-21 10:00,,餐后两小时\n")
        resp = self._upload("post.csv", csv_text.encode())
        self.assertContains(resp, "成功 1 条")
        record = MeasurementRecord.objects.get(elder=self.elder, type="glucose")
        self.assertEqual(record.context, "postprandial")
        csv_text2 = ("日期,血糖,备注\n"
                     "2026-12-22 10:00,9.3,餐后\n"
                     "2026-12-23 07:00,6.5,空腹\n")
        resp = self._upload("post2.csv", csv_text2.encode())
        self.assertContains(resp, "成功 2 条")
        contexts = set(MeasurementRecord.objects.filter(
            elder=self.elder, type="glucose").values_list("context", flat=True))
        self.assertEqual(contexts, {"postprandial", "fasting"})

    def test_excel_serial_date_and_english_headers(self):
        csv_text = ("date,sys,dia,hr,spo2,weight\n"
                    "46000,128,80,68,98,58.2\n")
        resp = self._upload("en.csv", csv_text.encode())
        self.assertContains(resp, "sys→收缩压")
        self.assertContains(resp, "成功 4 条")  # 血压+心率+血氧+体重
        bp = MeasurementRecord.objects.get(elder=self.elder, type="bp")
        self.assertEqual(bp.systolic, 128)

    def test_template_and_sample_download(self):
        resp = self.client.get(self.url + "template/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("日期时间,类型".encode("utf-8-sig"), resp.content)
        resp = self.client.get(self.url + "sample/")
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(resp.content.decode("utf-8-sig").count("\n"), 80)
