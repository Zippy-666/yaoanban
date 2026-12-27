"""一键导入演示数据：python manage.py seed_demo

幂等：全部用 get_or_create / update_or_create，重复运行不翻倍，
答辩前手滑跑两次也不怕。演示账号见 README。
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import ElderProfile, Family, Profile
from medication.cycles import is_due_on
from medication.models import Appointment, DoseRecord, Medication, MedicationSchedule
from vital.models import MeasurementPlan, MeasurementRecord

PASSWORD = "demo1234"


def make_user(username, family, role):
    user, created = User.objects.get_or_create(username=username)
    if created:
        user.set_password(PASSWORD)
        user.save()
    Profile.objects.get_or_create(
        user=user, defaults={"family": family, "role": role})
    return user


def make_medication(elder, name, spec, times, stock, threshold, start,
                    timing="any", flexible=False, expiry=None):
    med, _ = Medication.objects.update_or_create(
        elder=elder, name=name,
        defaults={
            "specification": spec, "dose_quantity": Decimal("1"),
            "stock": Decimal(stock), "low_stock_threshold": Decimal(threshold),
            "start_date": start, "timing_note": timing, "cycle_type": "daily",
            "grace_minutes": 120, "is_active": True,
            "flexible_time": flexible,
            "expiry_date": expiry or start + timedelta(days=180),
        })
    if flexible:
        med.schedules.all().delete()  # 不固定时间不存具体钟点
    for t in times:
        MedicationSchedule.objects.get_or_create(medication=med, time=t)
    return med


class Command(BaseCommand):
    help = "导入药安伴演示数据（可重复运行）"

    def handle(self, *args, **options):
        today = timezone.localdate()
        start = today - timedelta(days=14)

        family, _ = Family.objects.get_or_create(
            invite_code="DEMO2026", defaults={"name": "演示家庭"})
        make_user("family_demo", family, "family")
        mom_user = make_user("mom_demo", family, "elder")
        dad_user = make_user("dad_demo", family, "elder")

        mom, _ = ElderProfile.objects.update_or_create(
            family=family, relation="妈妈",
            defaults={"user": mom_user, "name": "王秀兰",
                      "diseases": "高血压、2型糖尿病"})
        dad, _ = ElderProfile.objects.update_or_create(
            family=family, relation="爸爸",
            defaults={"user": dad_user, "name": "李建国", "diseases": "高血压、慢阻肺"})

        meds = [
            # 氨氯地平库存 5 片、阈值 7，演示低库存预警。
            make_medication(mom, "降压药", "5mg/片", [time(8, 0)], 5, 7, start),
            make_medication(mom, "降糖药", "0.5g/片",
                            [time(8, 0), time(12, 0), time(18, 0)],
                            60, 10, start, timing="with_meal"),
            make_medication(mom, "降脂药", "20mg/片", [time(20, 0)],
                            30, 7, start),
            # 钙片是保健品：不固定时间，当日服用即可。本想演示每周一三五，
            # 但选每天，确保提交/答辩当天老人端一定能看到这条。
            make_medication(mom, "钙片", "600mg/片", [], 40, 10, start,
                            timing="after_meal", flexible=True,
                            expiry=date(2027, 12, 31)),
            make_medication(dad, "降压药", "80mg/片", [time(8, 0)], 28, 7, start),
        ]

        # 过去 14 天打卡：大多按时，固定留 2 次漏服、2 次迟服演示统计。
        for med in meds:
            # 不固定时间的药历史剂量在当日 20:00 截止点生成一条。
            dose_times = [time(20, 0)] if med.flexible_time else \
                [s.time for s in med.schedules.all()]
            for offset in range(14, 0, -1):
                day = today - timedelta(days=offset)
                for t in dose_times:
                    scheduled = timezone.make_aware(datetime.combine(day, t))
                    dose, _ = DoseRecord.objects.get_or_create(
                        medication=med, scheduled_at=scheduled)
                    if offset == 3 and t == time(8, 0):
                        dose.status, dose.taken_at = "pending", None  # 漏服
                    elif offset == 5 and t == time(8, 0):
                        dose.status = "taken"  # 迟服：晚 3 小时
                        dose.taken_at = scheduled + timedelta(hours=3)
                    elif med.flexible_time:
                        dose.status = "taken"  # 晚饭后吃，20:00 截止前
                        dose.taken_at = scheduled - timedelta(hours=1)
                    else:
                        dose.status = "taken"
                        dose.taken_at = scheduled + timedelta(minutes=10)
                    dose.save()

        Appointment.objects.update_or_create(
            elder=mom, hospital="市第一人民医院",
            defaults={"date": today + timedelta(days=5),
                      "department": "心内科", "note": "带血压记录本"})

        # 血压：每天晨起计划 + 过去 14 天记录（数值小幅波动）。
        bp_plan, _ = MeasurementPlan.objects.update_or_create(
            elder=mom, type="bp", time_label="晨起",
            defaults={"cycle_type": "daily", "start_date": start,
                      "remind_time": time(7, 30), "is_active": True})
        for offset in range(14, 0, -1):
            day = today - timedelta(days=offset)
            measured = timezone.make_aware(datetime.combine(day, time(7, 35)))
            MeasurementRecord.objects.update_or_create(
                elder=mom, plan=bp_plan, measured_at=measured,
                defaults={"type": "bp",
                          "systolic": 132 + (offset % 5) - 2,
                          "diastolic": 84 + (offset % 3) - 1,
                          "pulse": 72})
        # 血糖：每周一三五空腹计划 + 到期日记录。
        glu_plan, _ = MeasurementPlan.objects.update_or_create(
            elder=mom, type="glucose", time_label="空腹",
            defaults={"cycle_type": "weekdays", "weekdays": "0,2,4",
                      "start_date": start, "remind_time": time(7, 0),
                      "is_active": True})
        for offset in range(14, 0, -1):
            day = today - timedelta(days=offset)
            if not is_due_on("weekdays", 1, "0,2,4", start, day):
                continue
            measured = timezone.make_aware(datetime.combine(day, time(7, 5)))
            MeasurementRecord.objects.update_or_create(
                elder=mom, plan=glu_plan, measured_at=measured,
                defaults={"type": "glucose", "context": "fasting",
                          "glucose_value": Decimal("6.5") + Decimal(offset % 4) / 10})

        # 爸爸血氧+心率：每天晨起计划 + 过去 14 天记录（慢阻肺老人看血氧）。
        for type_, values, label in [
            ("spo2", [95 + (o % 4) for o in range(14, 0, -1)], "晨起"),
            ("heart_rate", [68 + (o % 6) * 2 for o in range(14, 0, -1)], "晨起"),
        ]:
            plan, _ = MeasurementPlan.objects.update_or_create(
                elder=dad, type=type_, time_label=label,
                defaults={"cycle_type": "daily", "start_date": start,
                          "remind_time": time(7, 30), "is_active": True})
            for offset, value in zip(range(14, 0, -1), values):
                day = today - timedelta(days=offset)
                measured = timezone.make_aware(datetime.combine(day, time(7, 40)))
                MeasurementRecord.objects.update_or_create(
                    elder=dad, plan=plan, measured_at=measured,
                    defaults={"type": type_, "value": Decimal(value)})
        # 妈妈体重：每天晨起计划 + 过去 14 天记录（58–59kg 缓慢变化）。
        weight_plan, _ = MeasurementPlan.objects.update_or_create(
            elder=mom, type="weight", time_label="晨起",
            defaults={"cycle_type": "daily", "start_date": start,
                      "remind_time": time(7, 30), "is_active": True})
        for offset in range(14, 0, -1):
            day = today - timedelta(days=offset)
            measured = timezone.make_aware(datetime.combine(day, time(7, 20)))
            MeasurementRecord.objects.update_or_create(
                elder=mom, plan=weight_plan, measured_at=measured,
                defaults={"type": "weight",
                          "value": Decimal("58.6") + Decimal((14 - offset) % 5) / 10})

        self.stdout.write(self.style.SUCCESS(
            "演示数据就绪。家属 family_demo / 妈妈 mom_demo / 爸爸 dad_demo，"
            f"密码均为 {PASSWORD}，家庭邀请码 DEMO2026。"))
