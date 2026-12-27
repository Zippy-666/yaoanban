"""药物与复诊表单，含校验（负数、日期先后、时间格式）。"""
from datetime import datetime

from django.utils import timezone

from django import forms

from .cycles import WEEKDAY_CHOICES
from .models import Appointment, Medication


class MedicationForm(forms.ModelForm):
    times_text = forms.CharField(
        label="服药时间（选填，不填=当日服用即可；多个用逗号隔开）",
        required=False,
        help_text="如一日三次填 08:00,12:00,20:00；钙片等保健品不填即可")
    weekday_choices = forms.MultipleChoiceField(
        label="每周几（周期选“每周指定星期几”时勾）",
        choices=WEEKDAY_CHOICES, required=False,
        widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Medication
        fields = [
            "name", "specification", "dose_quantity", "stock",
            "low_stock_threshold", "expiry_date", "start_date", "end_date",
            "timing_note", "flexible_time", "cycle_type", "interval_days",
            "grace_minutes", "is_active",
        ]
        labels = {"start_date": "开始日期（不填=今天）"}
        widgets = {
            "expiry_date": forms.DateInput(attrs={"type": "date"}),
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def clean_dose_quantity(self):
        value = self.cleaned_data["dose_quantity"]
        if value <= 0:
            raise forms.ValidationError("每次剂量必须大于 0。")
        return value

    def clean_stock(self):
        value = self.cleaned_data["stock"]
        if value < 0:
            raise forms.ValidationError("库存不能为负数。")
        return value

    def clean_low_stock_threshold(self):
        value = self.cleaned_data["low_stock_threshold"]
        if value < 0:
            raise forms.ValidationError("预警阈值不能为负数。")
        return value

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 开始日期可不填，clean 时补今天。
        self.fields["start_date"].required = False

    def clean_times_text(self):
        raw = (self.cleaned_data["times_text"] or "").replace("，", ",")
        times = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                times.append(datetime.strptime(part, "%H:%M").time())
            except ValueError:
                raise forms.ValidationError(
                    f"时间“{part}”格式不对，请用 08:00 这样的格式。")
        return sorted(set(times))

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("start_date"):
            cleaned["start_date"] = timezone.localdate()
        if cleaned.get("flexible_time") or not cleaned.get("times_text"):
            # 不填时间即自动视为不固定时间（当日服用即可）；
            # 勾选不固定时间时忽略时间输入，不存具体钟点。
            cleaned["flexible_time"] = True
            cleaned["times_text"] = []
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "结束日期不能早于开始日期。")
        if cleaned.get("cycle_type") == "weekdays" and not cleaned.get(
                "weekday_choices"):
            self.add_error("weekday_choices", "周期选了每周指定星期几，请至少勾一天。")
        if cleaned.get("cycle_type") == "every_n_days" and (
                cleaned.get("interval_days") or 0) < 1:
            self.add_error("interval_days", "每 N 天的 N 至少为 1。")
        return cleaned


class AppointmentForm(forms.ModelForm):
    class Meta:
        model = Appointment
        fields = ["date", "time", "hospital", "department", "note"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }
