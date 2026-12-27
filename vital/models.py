"""血压/血糖/血氧/心率/体重测量计划与记录（家属端）。

计划带自定义周期（复用 medication.cycles），到期未记录时家属端提醒；
记录录入后画趋势折线观察变化。
"""
from django.db import models
from django.utils import timezone

from accounts.models import ElderProfile
from medication.cycles import CYCLE_CHOICES, cycle_text


class MeasurementPlan(models.Model):
    TYPE_CHOICES = [("bp", "血压"), ("glucose", "血糖"), ("spo2", "血氧"),
                    ("heart_rate", "心率"), ("weight", "体重")]

    elder = models.ForeignKey(
        ElderProfile, on_delete=models.CASCADE,
        related_name="measurement_plans", verbose_name="老人")
    type = models.CharField("类型", max_length=10, choices=TYPE_CHOICES)
    cycle_type = models.CharField(
        "周期类型", max_length=20, choices=CYCLE_CHOICES, default="daily")
    interval_days = models.PositiveIntegerField("每 N 天的 N", default=1)
    weekdays = models.CharField("每周几（0=周一）", max_length=20, blank=True)
    start_date = models.DateField("开始日期", default=timezone.localdate)
    time_label = models.CharField(
        "时间点", max_length=20, help_text="如：晨起、睡前、空腹、餐后2小时")
    remind_time = models.TimeField("提醒时间", null=True, blank=True)
    is_active = models.BooleanField("启用中", default=True)

    class Meta:
        verbose_name = "测量计划"
        verbose_name_plural = "测量计划"

    def __str__(self):
        return f"{self.elder.relation}{self.get_type_display()}（{self.time_label}）"

    @property
    def cycle_display(self):
        return cycle_text(self.cycle_type, self.interval_days, self.weekdays)


class MeasurementRecord(models.Model):
    CONTEXT_CHOICES = [("fasting", "空腹"), ("postprandial", "餐后"), ("", "不区分")]

    elder = models.ForeignKey(
        ElderProfile, on_delete=models.CASCADE,
        related_name="measurement_records", verbose_name="老人")
    plan = models.ForeignKey(
        MeasurementPlan, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="records", verbose_name="对应计划")
    type = models.CharField(
        "类型", max_length=10, choices=MeasurementPlan.TYPE_CHOICES)
    systolic = models.PositiveIntegerField("收缩压", null=True, blank=True)
    diastolic = models.PositiveIntegerField("舒张压", null=True, blank=True)
    pulse = models.PositiveIntegerField("心率", null=True, blank=True)
    glucose_value = models.DecimalField(
        "血糖（mmol/L）", max_digits=5, decimal_places=2, null=True, blank=True)
    # 血氧（%）/心率（次/分）/体重（kg）都是单个数字，共用这一个通用数值字段，
    # 具体含义由 type 决定；血压/血糖仍用上面各自的字段。
    value = models.DecimalField(
        "数值（血氧%/心率次/分/体重kg）", max_digits=6, decimal_places=2,
        null=True, blank=True)
    context = models.CharField(
        "空腹/餐后", max_length=20, choices=CONTEXT_CHOICES, blank=True, default="")
    measured_at = models.DateTimeField("测量时间", default=timezone.now)

    class Meta:
        verbose_name = "测量记录"
        verbose_name_plural = "测量记录"
        ordering = ["measured_at"]

    def __str__(self):
        return f"{self.elder.relation} {self.get_type_display()} {self.measured_at:%m-%d}"
