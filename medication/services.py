"""核心业务逻辑：补生成服药记录、打卡扣库存、依从率。

答辩重点就讲这三个函数。
"""
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from .cycles import is_due_on
from .models import DoseRecord, Medication


def ensure_dose_records(elder, up_to=None):
    """按周期把缺失的 DoseRecord 补生成到今天（幂等）。

    几天没人打开页面也不会丢历史：每次访问家属/老人端时，
    从最近 31 天（或药物开始日，取较晚者）逐日检查周期，
    缺哪天补哪天。get_or_create + 唯一约束保证重复刷新不重复生成。
    """
    today = up_to or timezone.localdate()
    medications = Medication.objects.filter(
        elder=elder, is_active=True).prefetch_related("schedules")
    for med in medications:
        # 改过服药方式后，旧规则生成的未打卡记录要自动清掉，
        # 否则今日用药会出现两条同名药（一条旧时间、一条新规则）。
        # 已打卡的历史不动。
        valid_times = {time(20, 0)} if med.flexible_time else \
            {s.time for s in med.schedules.all()}
        stale = [d.id for d in med.dose_records.filter(status="pending")
                 if timezone.localtime(d.scheduled_at).time() not in valid_times
                 or not is_due_on(med.cycle_type, med.interval_days,
                                  med.weekdays, med.start_date,
                                  timezone.localtime(d.scheduled_at).date())]
        if stale:
            med.dose_records.filter(id__in=stale).delete()
        start = max(med.start_date, today - timedelta(days=30))
        end = min(today, med.end_date) if med.end_date else today
        day = start
        while day <= end:
            if is_due_on(med.cycle_type, med.interval_days, med.weekdays,
                         med.start_date, day):
                # 不固定时间的药（如钙片）不绑钟点：应服日只生成一条，
                # scheduled_at 定为当日 20:00 作为“当日截止提醒点”，
                # 20:00 前是待办、之后未打卡才提醒（见 display_status）。
                times = [time(20, 0)] if med.flexible_time else \
                    [s.time for s in med.schedules.all()]
                for t in times:
                    scheduled = timezone.make_aware(datetime.combine(day, t))
                    DoseRecord.objects.get_or_create(
                        medication=med, scheduled_at=scheduled)
            day += timedelta(days=1)


def check_in(dose_id, elder):
    """老人打卡：事务内改状态 + 扣库存，防重复点击重复扣。

    返回 (成功与否, 提示语)。库存不足时不打卡、不扣成负数，提示补货。
    """
    with transaction.atomic():
        # select_for_update 锁行：连点两次，第二次进来时状态已是 taken。
        dose = (DoseRecord.objects.select_for_update()
                .select_related("medication")
                .filter(id=dose_id, medication__elder=elder).first())
        if dose is None:
            return False, "这条服药记录不存在。"
        if dose.status == "taken":
            return False, "已经打过卡了，不用重复点。"
        med = Medication.objects.select_for_update().get(id=dose.medication_id)
        if med.stock < med.dose_quantity:
            return False, f"{med.name}库存不足（剩 {med.stock} 片），请家属先补货。"
        dose.status = "taken"
        dose.taken_at = timezone.now()
        dose.save(update_fields=["status", "taken_at"])
        med.stock -= med.dose_quantity
        med.save(update_fields=["stock"])
    code, label = dose.display_status()
    return True, f"{med.name}打卡成功（{label}），库存剩 {med.stock} 片。"


def adherence_rate(elder, days):
    """近 N 天依从率 = 已服 ÷ 应服。

    分母只算已经到时间的药（scheduled_at <= 现在），
    今天还没到点的药不算，否则早上依从率永远难看。
    没有应服记录时返回 None，页面显示“暂无数据”，不除零。
    """
    now = timezone.now()
    start = now - timedelta(days=days)
    records = DoseRecord.objects.filter(
        medication__elder=elder, scheduled_at__gt=start, scheduled_at__lte=now)
    total = records.count()
    if total == 0:
        return None
    taken = records.filter(status="taken").count()
    return round(taken * 100 / total, 1)
