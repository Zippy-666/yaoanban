"""家属端与老人端视图。所有查询都按当前用户家庭过滤（隔离）。"""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.contrib.auth.models import User
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from accounts.forms import ElderProfileForm
from accounts.models import ElderProfile
from accounts.permissions import elder_required, family_required, get_family_elder_or_404
from vital.services import (
    BP_DIASTOLIC_NORMAL, BP_SYSTOLIC_NORMAL, GLUCOSE_FASTING_NORMAL,
    BP_NOTE, GLUCOSE_NOTE, HEART_RATE_NORMAL, HEART_RATE_NOTE, SPO2_NORMAL,
    ORANGE, RANGE_DAYS, RANGE_OPTIONS, SPO2_NOTE, TEAL, WEIGHT_NOTE,
    due_measurements, make_chart_data, parse_range, plan_overview,
)

from vital.forms import MeasurementRecordForm
from vital.models import MeasurementPlan

from .forms import AppointmentForm, MedicationForm
from .models import Appointment, DoseRecord, Medication, MedicationSchedule
from .services import adherence_rate, check_in, ensure_dose_records


def elder_section_url(elder, section="medications"):
    if section == "trends":
        return reverse("vital_charts", args=[elder.id])
    url = reverse("elder_detail", args=[elder.id])
    if section in {"appointments", "measurements", "records"}:
        return url + f"?section={section}"
    return url


# ---------- 家属端 ----------
@family_required
def dashboard(request):
    """家属总览：每位老人今日应服/已服/未服药提醒 + 预警 + 测量提醒。"""
    family = request.user.profile.family
    elders = list(family.elders.all())
    today = timezone.localdate()
    cards = []
    for elder in elders:
        ensure_dose_records(elder)
        today_doses = list(
            DoseRecord.objects.filter(
                medication__elder=elder, scheduled_at__date=today)
            .select_related("medication").order_by("scheduled_at"))
        for dose in today_doses:
            dose.code, dose.label = dose.display_status()
        cards.append({
            "elder": elder,
            "doses": today_doses,
            "taken": sum(1 for d in today_doses if d.code in ("taken", "late")),
            "overdue": [d for d in today_doses if d.code == "overdue"],
            "warnings": [m for m in elder.medications.filter(is_active=True)
                         if m.is_low_stock or m.expiry_warning],
            "appointments": [a for a in elder.appointments.all() if a.is_soon],
            "due_measurements": due_measurements(elder),
            "rate7": adherence_rate(elder, 7),
            "rate30": adherence_rate(elder, 30),
        })
    return render(request, "family/dashboard.html", {
        "family": family, "cards": cards,
        "unbound_accounts": _unbound_elder_accounts(family),
    })


@family_required
def elder_list(request):
    elders = request.user.profile.family.elders.all()
    return render(request, "family/elder_list.html", {"elders": elders})


@family_required
def elder_create(request):
    family = request.user.profile.family
    form = ElderProfileForm(request.POST or None, family=family)
    if request.method == "POST" and form.is_valid():
        elder = form.save(commit=False)
        elder.family = family
        elder.save()
        messages.success(request, f"已添加{elder.relation}的档案。")
        return redirect("elder_detail", elder_id=elder.id)
    from_dashboard = request.GET.get("from") == "dashboard"
    return render(request, "family/elder_form.html", {
        "form": form, "title": "添加老人",
        "back_url": reverse("family_dashboard" if from_dashboard else "elder_list"),
        "back_label": "今日总览" if from_dashboard else "老人档案列表",
    })


@family_required
def elder_edit(request, elder_id):
    elder = get_family_elder_or_404(request, elder_id)
    back_url = elder_section_url(elder, request.GET.get("section"))
    form = ElderProfileForm(
        request.POST or None, instance=elder, family=elder.family)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect(back_url)
    return render(request, "family/elder_form.html",
                  {"form": form, "elder": elder, "back_url": back_url,
                   "title": f"编辑{elder.relation}档案"})


def elder_detail_context(elder, section):
    return {
        "elder": elder,
        "section": section,
        "rate7": adherence_rate(elder, 7),
        "rate30": adherence_rate(elder, 30),
        "unbound_accounts": _unbound_elder_accounts(elder.family),
    }


@family_required
def elder_detail(request, elder_id):
    elder = get_family_elder_or_404(request, elder_id)
    section = request.GET.get("section", "medications")
    if section == "trends":
        return redirect("vital_charts", elder_id=elder.id)
    if section not in {"medications", "appointments", "measurements", "records"}:
        section = "medications"

    ensure_dose_records(elder)
    context = elder_detail_context(elder, section)
    if section == "medications":
        context["medications"] = elder.medications.prefetch_related("schedules")
    elif section == "appointments":
        context["appointments"] = elder.appointments.order_by("date", "time", "id")
        context["calendar_today"] = timezone.localdate()
    elif section == "measurements":
        context["plans"] = plans = list(elder.measurement_plans.prefetch_related("records"))
        for plan in plans:
            plan.overview = plan_overview(plan)
        context["due_measurements"] = due_measurements(elder)
    else:
        context["measurement_types"] = MeasurementPlan.TYPE_CHOICES
    return render(request, "family/elder_detail.html", context)


def _unbound_elder_accounts(family):
    """本家庭已用邀请码加入、但还没绑定到老人档案的老人账号。"""
    return list(User.objects.filter(
        profile__family=family, profile__role="elder",
        elder_profile__isnull=True).order_by("username"))


@family_required
@require_POST
def elder_bind(request, elder_id):
    """一键把待绑定的老人账号绑到这份档案（只限本家庭未绑定账号）。"""
    elder = get_family_elder_or_404(request, elder_id)
    user = User.objects.filter(
        id=request.POST.get("user_id"), profile__family=elder.family,
        profile__role="elder", elder_profile__isnull=True).first()
    if elder.user_id:
        messages.error(request, "这份档案已经绑定账号了。")
    elif user is None:
        messages.error(request, "请选择本家庭待绑定的老人账号。")
    else:
        elder.user = user
        elder.save(update_fields=["user"])
        messages.success(request, f"已把账号 {user.username} 绑定到{elder.relation}档案。")
    if request.POST.get("next") == "elder_detail":
        return redirect(elder_section_url(elder, request.POST.get("section")))
    return redirect("family_dashboard")


def _save_medication(form, elder):
    med = form.save(commit=False)
    med.elder = elder
    med.weekdays = ",".join(form.cleaned_data["weekday_choices"])
    med.save()
    # 服药时间整组重建：删旧建新，简单好讲。
    med.schedules.all().delete()
    MedicationSchedule.objects.bulk_create(
        [MedicationSchedule(medication=med, time=t)
         for t in form.cleaned_data["times_text"]])
    return med


@family_required
def medication_create(request, elder_id):
    elder = get_family_elder_or_404(request, elder_id)
    form = MedicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        _save_medication(form, elder)
        messages.success(request, "药物已录入，长辈的今日用药里会按周期出现。")
        return redirect("elder_detail", elder_id=elder.id)
    return render(request, "family/medication_form.html",
                  {"form": form, "elder": elder, "title": "录入药物"})


@family_required
def medication_edit(request, elder_id, med_id):
    elder = get_family_elder_or_404(request, elder_id)
    med = get_object_or_404(Medication, id=med_id, elder=elder)
    initial = {
        "times_text": ",".join(
            f"{s.time:%H:%M}" for s in med.schedules.all()),
        "weekday_choices": med.weekdays.split(",") if med.weekdays else [],
    }
    form = MedicationForm(request.POST or None, instance=med, initial=initial)
    if request.method == "POST" and form.is_valid():
        _save_medication(form, elder)
        return redirect("elder_detail", elder_id=elder.id)
    return render(request, "family/medication_form.html",
                  {"form": form, "elder": elder, "title": f"编辑{med.name}"})


@family_required
@require_POST
def medication_delete(request, elder_id, med_id):
    elder = get_family_elder_or_404(request, elder_id)
    med = get_object_or_404(Medication, id=med_id, elder=elder)
    med.delete()
    messages.success(request, "药物已删除。")
    return redirect("elder_detail", elder_id=elder.id)


@family_required
@require_POST
def medication_restock(request, elder_id, med_id):
    elder = get_family_elder_or_404(request, elder_id)
    med = get_object_or_404(Medication, id=med_id, elder=elder)
    try:
        amount = Decimal(request.POST.get("amount", ""))
    except InvalidOperation:
        amount = Decimal("0")
    if amount <= 0:
        messages.error(request, "补货数量必须大于 0。")
    else:
        med.stock += amount
        med.save(update_fields=["stock"])
        messages.success(request, f"{med.name}已补货 {amount} 片，库存 {med.stock} 片。")
    return redirect("elder_detail", elder_id=elder.id)


@family_required
def appointment_create(request, elder_id):
    elder = get_family_elder_or_404(request, elder_id)
    form = AppointmentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        appt = form.save(commit=False)
        appt.elder = elder
        appt.save()
        return redirect(elder_section_url(elder, "appointments"))
    return render(request, "family/appointment_form.html",
                  {"form": form, "elder": elder, "title": "添加复诊"})


@family_required
def appointment_edit(request, elder_id, appt_id):
    elder = get_family_elder_or_404(request, elder_id)
    appt = get_object_or_404(Appointment, id=appt_id, elder=elder)
    form = AppointmentForm(request.POST or None, instance=appt)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect(elder_section_url(elder, "appointments"))
    return render(request, "family/appointment_form.html",
                  {"form": form, "elder": elder, "title": "编辑复诊"})


@family_required
@require_POST
def appointment_delete(request, elder_id, appt_id):
    elder = get_family_elder_or_404(request, elder_id)
    get_object_or_404(Appointment, id=appt_id, elder=elder).delete()
    return redirect(elder_section_url(elder, "appointments"))


# ---------- 老人端 ----------
@elder_required
def elder_today(request):
    """老人端今日用药：大字大按钮，页面每 60 秒自动刷新提醒。"""
    elder = getattr(request.user, "elder_profile", None)
    doses = []
    if elder is not None:
        ensure_dose_records(elder)
        doses = list(
            DoseRecord.objects.filter(
                medication__elder=elder,
                scheduled_at__date=timezone.localdate())
            .select_related("medication").order_by("scheduled_at"))
        for dose in doses:
            dose.code, dose.label = dose.display_status()
    return render(request, "elder/today.html", {"elder": elder, "doses": doses})


@elder_required
@require_POST
def elder_checkin(request, dose_id):
    elder = getattr(request.user, "elder_profile", None)
    if elder is None:
        messages.error(request, "你已加入家庭，还差家属把你的账号绑定到档案上，请让家属在档案页点绑定。")
        return redirect("elder_today")
    ok, text = check_in(dose_id, elder)
    (messages.success if ok else messages.error)(request, text)
    return redirect("elder_today")


@elder_required
@require_safe
def elder_trends(request):
    """本人用药及测量变化。只读取已有记录，刷新不生成或更新数据。"""
    elder = getattr(request.user, "elder_profile", None)
    if elder is None:
        return render(request, "elder/trends.html", {"elder": None})

    now = timezone.now()
    today = timezone.localdate(now)
    # 时间范围切换（日/周/月/半年），默认周；非法参数回退默认。
    range_key = parse_range(request.GET.get("range"), default="week")
    range_days = RANGE_DAYS[range_key]
    chart_start = today - timedelta(days=range_days - 1)
    records = elder.measurement_records.filter(measured_at__lte=now).order_by("-measured_at", "-id")
    bp = records.filter(type="bp", systolic__isnull=False, diastolic__isnull=False)
    glucose = records.filter(type="glucose", glucose_value__isnull=False)
    recent_bp, recent_glucose = list(bp[:5]), list(glucose[:5])
    period_bp = list(bp.filter(measured_at__date__gte=chart_start).reverse())
    period_glucose = list(glucose.filter(measured_at__date__gte=chart_start).reverse())

    def chart(groups, axis_step, bands=(), note="", unit=""):
        """把本人记录组装成 ECharts 数据（JSON 注入模板）。

        groups: [(记录列表, 取值字段, 颜色, 名称)]；纵轴包含正常带，
        上下各留边距并向外取整，多条线共用同一纵轴可比较。
        """
        values = [getattr(record, field) for rows, field, _, _ in groups for record in rows]
        if not values:
            return None
        low, high = min(values), max(values)
        for band_lo, band_hi, _ in bands:
            low = min(low, Decimal(str(band_lo)))
            high = max(high, Decimal(str(band_hi)))
        padding = max(axis_step, (high - low) * Decimal("0.12"))
        low = max(0, ((low - padding) // axis_step) * axis_step)
        high = (((high + padding) // axis_step) + 1) * axis_step
        # 收缩压/空腹数字标点上方，舒张压/餐后标点下方，避免重叠。
        specs = [
            (label, color, rows, field,
             "bottom" if label in ("舒张压", "餐后") else "top")
            for rows, field, color, label in groups
        ]
        return {
            "data": make_chart_data(specs, bands, unit, low, high),
            "note": note,
            # 图例文字颜色与线条一致（CSS 类名在 base.html 里定义）
            "legend": [{"label": label, "color": css}
                       for rows, _, _, label in groups if rows
                       for css in [{"收缩压": "bp-high", "舒张压": "bp-low",
                                    "空腹": "sugar-fast", "餐后": "sugar-post",
                                    "不区分": "sugar-other"}.get(label, "")]],
        }

    bp_plot = chart([
        (period_bp, "systolic", ORANGE, "收缩压"),
        (period_bp, "diastolic", TEAL, "舒张压"),
    ], Decimal("10"), bands=[
        (*BP_SYSTOLIC_NORMAL, "收缩压正常 90–120"),
        (*BP_DIASTOLIC_NORMAL, "舒张压正常 60–80"),
    ], note=BP_NOTE, unit="mmHg")
    glucose_plot = chart([
        ([row for row in period_glucose if row.context == context], "glucose_value", color, label)
        for context, color, label in [
            ("fasting", TEAL, "空腹"), ("postprandial", ORANGE, "餐后"),
            ("", "#546a64", "不区分"),
        ]
    ], Decimal("0.5"), bands=[(*GLUCOSE_FASTING_NORMAL, "空腹正常 3.9–6.1")],
        note=GLUCOSE_NOTE, unit="mmol/L")

    # 血氧/心率/体重：单个数字，共用 value 字段，只看本人记录。
    vital_cards = []
    for type_, title, unit, color, step, bands, note in [
        ("spo2", "血氧", "%", TEAL, Decimal("1"),
         [(*SPO2_NORMAL, "血氧正常 95–100%")], SPO2_NOTE),
        ("heart_rate", "心率", "次/分", ORANGE, Decimal("10"),
         [(*HEART_RATE_NORMAL, "心率正常 60–100")], HEART_RATE_NOTE),
        ("weight", "体重", "kg", TEAL, Decimal("1"), [], WEIGHT_NOTE),
    ]:
        rows = records.filter(type=type_, value__isnull=False)
        recent = list(rows[:5])
        period = list(rows.filter(measured_at__date__gte=chart_start).reverse())
        card = {"type": type_, "title": title, "unit": unit, "recent": recent,
                "plot": chart([(period, "value", color, title)], step,
                              bands=bands, note=note, unit=unit),
                "note": note, "delta7": None}
        if type_ == "weight" and period:
            target = period[-1].measured_at - timedelta(days=7)
            older = [r for r in period[:-1]
                     if r.measured_at <= target + timedelta(days=1)]
            if older:
                card["delta7"] = float(period[-1].value) - float(older[-1].value)
        vital_cards.append(card)

    monday = today - timedelta(days=today.weekday())
    week = [
        {"label": label, "day": monday + timedelta(days=index), "counts": []}
        for index, label in enumerate("一二三四五六日")
    ]
    due = DoseRecord.objects.filter(
        medication__elder=elder, scheduled_at__date__gte=monday, scheduled_at__lte=now,
    ).select_related("medication").order_by("scheduled_at")
    for dose in due:
        index = (timezone.localdate(dose.scheduled_at) - monday).days
        week[index]["counts"].append(dose.display_status(now)[0])

    week_codes = []
    for day in week:
        codes = day.pop("counts")
        week_codes.extend(codes)
        if "missed" in codes:
            day.update(state="missed", status="有漏服")
        elif any(code in {"due", "overdue", "today"} for code in codes):
            day.update(state="pending", status="有待确认")
        elif "late" in codes:
            day.update(state="late", status="已服，含迟服")
        elif codes:
            day.update(state="done", status="均已按时服药")
        else:
            day.update(state="empty", status="未到期" if day["day"] >= today else "暂无到期记录")

    return render(request, "elder/trends.html", {
        "elder": elder,
        "recent_bp": recent_bp,
        "recent_glucose": recent_glucose,
        "bp_plot": bp_plot,
        "glucose_plot": glucose_plot,
        "vital_cards": vital_cards,
        "chart_start": chart_start,
        "range_key": range_key,
        "range_options": RANGE_OPTIONS,
        "today": today,
        "week": week,
        "on_time_count": week_codes.count("taken"),
        "late_count": week_codes.count("late"),
        "missed_count": week_codes.count("missed"),
        "pending_count": (week_codes.count("due")
                          + week_codes.count("overdue")
                          + week_codes.count("today")),
        "has_week_records": bool(week_codes),
        "rate7": adherence_rate(elder, 7),
        "medications": elder.medications.filter(is_active=True).order_by("name"),
    })


# 长辈自己记测量：类型选项把血糖拆成空腹/餐后，选哪个就只填哪个数值。
ELDER_RECORD_TYPES = [
    ("bp", "血压"), ("glucose_fasting", "血糖 · 空腹"),
    ("glucose_postprandial", "血糖 · 餐后"), ("spo2", "血氧"),
    ("heart_rate", "心率"), ("weight", "体重"),
]


@elder_required
def elder_record_create(request):
    """长辈自己记一次测量，存进本人档案，家人那边立刻能看到。

    档案只取登录账号绑定的那一份，不接受任何传入的档案 id，
    所以记不到别人头上；校验复用家属端同一个表单（范围一致）。
    """
    elder = getattr(request.user, "elder_profile", None)
    if elder is None:
        return render(request, "elder/record_form.html", {"elder": None})
    choice = request.POST.get("choice") or request.GET.get("type") or "bp"
    if choice not in dict(ELDER_RECORD_TYPES):
        choice = "bp"
    record_type = "glucose" if choice.startswith("glucose") else choice
    initial = {"measured_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M")}
    if record_type == "glucose":
        initial["context"] = choice.removeprefix("glucose_")
    form = MeasurementRecordForm(request.POST or None, initial=initial,
                                 record_type=record_type)
    if record_type == "glucose":
        # 空腹/餐后已由上面的类型选择决定，不再让长辈填第二遍。
        form.fields["context"].widget = forms.HiddenInput()
        form.fields["context"].disabled = True
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        record.elder = elder
        record.plan = None
        record.save()
        messages.success(request, "记好了，家人那边也能看到。")
        return redirect("elder_trends")
    return render(request, "elder/record_form.html", {
        "elder": elder, "form": form, "choice": choice,
        "type_options": ELDER_RECORD_TYPES,
        "type_label": dict(ELDER_RECORD_TYPES)[choice],
    })
