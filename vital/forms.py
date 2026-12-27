from django import forms
from django.utils import timezone

from medication.cycles import WEEKDAY_CHOICES

from .models import MeasurementPlan, MeasurementRecord


class MeasurementPlanForm(forms.ModelForm):
    weekday_choices = forms.MultipleChoiceField(
        label="每周几（周期选“每周指定星期几”时勾）",
        choices=WEEKDAY_CHOICES, required=False,
        widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = MeasurementPlan
        fields = ["type", "cycle_type", "interval_days", "start_date",
                  "time_label", "remind_time", "is_active"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "remind_time": forms.TimeInput(attrs={"type": "time"}),
        }
        labels = {"start_date": "开始日期（不填=今天）"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start_date"].required = False

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("start_date"):
            cleaned["start_date"] = timezone.localdate()
        if cleaned.get("cycle_type") == "weekdays" and not cleaned.get(
                "weekday_choices"):
            self.add_error("weekday_choices", "周期选了每周指定星期几，请至少勾一天。")
        return cleaned


class MeasurementRecordForm(forms.ModelForm):
    METRIC_FIELDS = {
        "bp": ("systolic", "diastolic", "pulse"),
        "glucose": ("glucose_value", "context"),
        "spo2": ("value",),
        "heart_rate": ("value",),
        "weight": ("value",),
    }
    VALUE_LABELS = {"spo2": "血氧（%）", "heart_rate": "心率（次/分）", "weight": "体重（kg）"}

    def __init__(self, *args, record_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        if record_type is None:
            return
        visible = {"type", "measured_at", *self.METRIC_FIELDS[record_type]}
        for name in list(self.fields):
            if name not in visible:
                del self.fields[name]
        # 类型已由指标入口或计划指定，不能在此表单中改成另一种。
        self.initial["type"] = record_type
        self.fields["type"].widget = forms.HiddenInput()
        self.fields["type"].disabled = True
        if "value" in self.fields:
            self.fields["value"].label = self.VALUE_LABELS[record_type]

    class Meta:
        model = MeasurementRecord
        fields = ["type", "systolic", "diastolic", "pulse",
                  "glucose_value", "value", "context", "measured_at"]
        widgets = {
            "measured_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("type") == "bp":
            for field, label in [("systolic", "收缩压"), ("diastolic", "舒张压")]:
                value = cleaned.get(field)
                if value is None or value <= 0:
                    self.add_error(field, f"{label}必须填大于 0 的数值。")
            sys_v, dia_v = cleaned.get("systolic"), cleaned.get("diastolic")
            if sys_v and dia_v and sys_v <= dia_v:
                self.add_error("systolic", "收缩压应大于舒张压，请检查是否填反。")
        # 血氧/心率/体重共用 value 字段，按类型做合理范围校验，防手滑填错位。
        ranges = {"spo2": ("血氧", 50, 100, "%"),
                  "heart_rate": ("心率", 30, 200, "次/分"),
                  "weight": ("体重", 20, 200, "kg")}
        if cleaned.get("type") in ranges:
            label, low, high, unit = ranges[cleaned["type"]]
            value = cleaned.get("value")
            if value is None:
                self.add_error("value", f"请填写{label}数值。")
            elif not low <= value <= high:
                self.add_error("value", f"{label}应在 {low}–{high} {unit} 之间，请检查。")
        if cleaned.get("type") == "glucose":
            value = cleaned.get("glucose_value")
            if value is None or value <= 0:
                self.add_error("glucose_value", "血糖必须填大于 0 的数值。")
        return cleaned
