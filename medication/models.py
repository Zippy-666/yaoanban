"""药物、服药记录、复诊模型。

答辩要点：DoseRecord 只存 pending/taken 两种真实状态，
待服/未服药提醒/迟服/漏服是按当前时间动态算出来的显示状态，
这样不用定时任务（惰性判定），打开页面时算即可。
"""
from datetime import time, timedelta

from django.db import models
from django.utils import timezone

from accounts.models import ElderProfile

from .cycles import CYCLE_CHOICES, cycle_text


class Medication(models.Model):
    TIMING_CHOICES = [
        ("before_meal", "饭前"), ("after_meal", "饭后"),
        ("with_meal", "随餐"), ("any", "不限"),
    ]

    elder = models.ForeignKey(
        ElderProfile, on_delete=models.CASCADE, related_name="medications",
        verbose_name="老人",
    )
    name = models.CharField("药名", max_length=100)
    specification = models.CharField("规格", max_length=50, blank=True,
                                     help_text="如 5mg/片")
    dose_quantity = models.DecimalField(
        "每次剂量（片）", max_digits=6, decimal_places=2, default=1)
    stock = models.DecimalField(
        "库存（片）", max_digits=8, decimal_places=2, default=0)
    low_stock_threshold = models.DecimalField(
        "低库存预警阈值（片）", max_digits=8, decimal_places=2, default=7)
    expiry_date = models.DateField("有效期", null=True, blank=True)
    start_date = models.DateField("开始日期", default=timezone.localdate)
    end_date = models.DateField("结束日期（空=长期）", null=True, blank=True)
    timing_note = models.CharField(
        "服药时机", max_length=20, choices=TIMING_CHOICES, default="any")
    cycle_type = models.CharField(
        "周期类型", max_length=20, choices=CYCLE_CHOICES, default="daily")
    interval_days = models.PositiveIntegerField("每 N 天的 N", default=1)
    weekdays = models.CharField("每周几（0=周一）", max_length=20, blank=True)
    # 钙片等保健品：不绑具体钟点，当日服用即可，晚上 8 点还没吃才提醒。
    flexible_time = models.BooleanField(
        "不固定时间（当日服用即可）", default=False,
        help_text="如钙片等保健品：勾选后不用填服药时间，当天吃完即可，晚上8点还没打卡才提醒")
    grace_minutes = models.PositiveIntegerField(
        "漏服宽限（分钟）", default=120,
        help_text="超过服药时间这么久还没打卡，家属端提醒未服药")
    is_active = models.BooleanField("启用中", default=True)

    class Meta:
        verbose_name = "药物"
        verbose_name_plural = "药物"

    def __str__(self):
        return f"{self.elder.relation}的{self.name}"

    @property
    def cycle_display(self):
        return cycle_text(self.cycle_type, self.interval_days, self.weekdays)

    @property
    def is_low_stock(self):
        return self.stock <= self.low_stock_threshold

    @property
    def expiry_warning(self):
        """临近有效期（30 天内）或已过期。"""
        if not self.expiry_date:
            return False
        return self.expiry_date <= timezone.localdate() + timedelta(days=30)


class MedicationSchedule(models.Model):
    """服药时间点：一条药物可有多条（一日三次就是三条）。"""

    medication = models.ForeignKey(
        Medication, on_delete=models.CASCADE, related_name="schedules",
        verbose_name="药物")
    time = models.TimeField("服药时间")

    class Meta:
        verbose_name = "服药时间"
        verbose_name_plural = "服药时间"
        ordering = ["time"]
        constraints = [
            models.UniqueConstraint(
                fields=["medication", "time"], name="uniq_med_time")
        ]

    def __str__(self):
        return f"{self.medication.name} {self.time:%H:%M}"


class DoseRecord(models.Model):
    """一次应服记录：由周期展开生成，打卡后记 taken_at。"""

    STATUS_CHOICES = [("pending", "待确认"), ("taken", "已服")]

    medication = models.ForeignKey(
        Medication, on_delete=models.CASCADE, related_name="dose_records",
        verbose_name="药物")
    scheduled_at = models.DateTimeField("应服时间")
    status = models.CharField(
        "状态", max_length=10, choices=STATUS_CHOICES, default="pending")
    taken_at = models.DateTimeField("实际服药时间", null=True, blank=True)

    class Meta:
        verbose_name = "服药记录"
        verbose_name_plural = "服药记录"
        ordering = ["scheduled_at"]
        constraints = [
            # 同一药物同一应服时间只能有一条，补生成时靠它防重复。
            models.UniqueConstraint(
                fields=["medication", "scheduled_at"], name="uniq_med_scheduled")
        ]

    def __str__(self):
        return f"{self.medication.name} {self.scheduled_at:%Y-%m-%d %H:%M}"

    def display_status(self, now=None):
        """动态判定显示状态（惰性判定核心）。

        返回 (code, 中文)：upcoming 待服 / due 待确认（宽限内）/
        overdue 未服药（超宽限，家属端提醒）/ taken 已服 /
        late 迟服 / missed 漏服（当天已结束仍未打卡）。
        """
        now = now or timezone.now()
        grace_end = self.scheduled_at + timedelta(
            minutes=self.medication.grace_minutes)
        if self.status == "taken":
            # 不固定时间的药当天任何时候吃都算按时，不判迟服。
            if self.medication.flexible_time:
                return "taken", "已服"
            if self.taken_at and self.taken_at > grace_end:
                return "late", "迟服"
            return "taken", "已服"
        local_day = timezone.localtime(self.scheduled_at).date()
        if local_day < timezone.localtime(now).date():
            return "missed", "漏服"
        if self.medication.flexible_time:
            # scheduled_at 是当日 20:00 截止提醒点：之前只是“今日服用”待办，
            # 过了 20:00 还没打卡才算未服药提醒。
            if now <= self.scheduled_at:
                return "today", "今日服用"
            return "overdue", "未服药"
        if now < self.scheduled_at:
            return "upcoming", "待服"
        if now <= grace_end:
            return "due", "待确认"
        return "overdue", "未服药"


class Appointment(models.Model):
    elder = models.ForeignKey(
        ElderProfile, on_delete=models.CASCADE, related_name="appointments",
        verbose_name="老人")
    date = models.DateField("复诊日期")
    time = models.TimeField("复诊时间", null=True, blank=True)
    hospital = models.CharField("医院", max_length=100, blank=True)
    department = models.CharField("科室", max_length=50, blank=True)
    note = models.CharField("备注", max_length=200, blank=True)

    class Meta:
        verbose_name = "复诊"
        verbose_name_plural = "复诊"
        ordering = ["date"]

    def __str__(self):
        return f"{self.elder.relation} {self.date} 复诊"

    @property
    def days_left(self):
        return (self.date - timezone.localdate()).days

    @property
    def is_soon(self):
        """7 天内（含今天）高亮提醒，过期不算即将到来。"""
        return 0 <= self.days_left <= 7
