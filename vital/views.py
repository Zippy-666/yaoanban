from django.contrib import messages
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import family_required, get_family_elder_or_404

from medication.views import elder_detail_context, elder_section_url

from .forms import MeasurementPlanForm, MeasurementRecordForm
from .models import MeasurementPlan
from .services import (RANGE_OPTIONS, bp_chart, glucose_chart, heart_rate_chart,
                       parse_range, range_start_date, spo2_chart, weight_chart)


@family_required
def plan_create(request, elder_id):
    elder = get_family_elder_or_404(request, elder_id)
    form = MeasurementPlanForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        plan = form.save(commit=False)
        plan.elder = elder
        plan.weekdays = ",".join(form.cleaned_data["weekday_choices"])
        plan.save()
        messages.success(request, "测量计划已添加，到期会在家属端提醒。")
        return redirect(elder_section_url(elder, "measurements"))
    return render(request, "family/plan_form.html",
                  {"form": form, "elder": elder, "title": "添加测量计划"})


@family_required
@require_POST
def plan_delete(request, elder_id, plan_id):
    elder = get_family_elder_or_404(request, elder_id)
    get_object_or_404(MeasurementPlan, id=plan_id, elder=elder).delete()
    return redirect(elder_section_url(elder, "measurements"))


@family_required
def record_create(request, elder_id):
    """录入测量数据；带 ?plan= 时自动关联计划，录完对应提醒消失。"""
    elder = get_family_elder_or_404(request, elder_id)
    plan = None
    plan_id = request.GET.get("plan") or request.POST.get("plan")
    if plan_id:
        plan = get_object_or_404(MeasurementPlan, id=plan_id, elder=elder)
    initial = {"measured_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M")}
    if plan:
        initial["type"] = plan.type
        if "空腹" in plan.time_label:
            initial["context"] = "fasting"
        elif "餐后" in plan.time_label:
            initial["context"] = "postprandial"
    record_type = plan.type if plan else request.GET.get("type") or request.POST.get("type") or "bp"
    metric_names = dict(MeasurementPlan.TYPE_CHOICES)
    if record_type not in metric_names:
        return HttpResponseBadRequest("请选择有效的测量类型。")
    source = request.GET.get("from", "")
    if source == "dashboard":
        back_url, back_label = reverse("family_dashboard"), "今日总览"
    elif source == "trends":
        back_url, back_label = reverse("vital_charts", args=[elder.id]), "数据图表"
    else:
        section, back_label = ("measurements", "测量计划") if plan else ("records", "录入数据")
        back_url = elder_section_url(elder, section)
    form = MeasurementRecordForm(request.POST or None, initial=initial, record_type=record_type)
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        record.elder = elder
        record.plan = plan
        record.save()
        messages.success(request, "测量记录已保存。")
        return redirect(back_url)
    return render(request, "family/record_form.html",
                  {"form": form, "elder": elder, "plan": plan,
                   "metric_name": metric_names[record_type],
                   "back_url": back_url, "back_label": back_label})


@family_required
def charts(request, elder_id):
    elder = get_family_elder_or_404(request, elder_id)
    range_key = parse_range(request.GET.get("range"), default="month")
    since = range_start_date(range_key)
    return render(request, "family/charts.html", {
        **elder_detail_context(elder, "trends"),
        "range_key": range_key,
        "range_options": RANGE_OPTIONS,
        "bp": bp_chart(elder, since=since),
        "glucose": glucose_chart(elder, since=since),
        "singles": [
            {"type": "spo2", "title": "血氧", "unit": "%", "color": "#0f766e",
             "chart": spo2_chart(elder, since=since), "empty": "这个时间范围暂无血氧记录，换个范围看看或点＋录入。"},
            {"type": "heart_rate", "title": "心率", "unit": "次/分", "color": "#e07b24",
             "chart": heart_rate_chart(elder, since=since), "empty": "这个时间范围暂无心率记录，换个范围看看或点＋录入。"},
            {"type": "weight", "title": "体重", "unit": "kg", "color": "#0f766e",
             "chart": weight_chart(elder, since=since), "empty": "这个时间范围暂无体重记录，换个范围看看或点＋录入。"},
        ],
    })
