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
        messages.success(request, "测量计划已添加，到期会提醒家人。")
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


@family_required
def record_import(request, elder_id):
    """导入测量数据：CSV/Excel 文件批量导入，或对照照片快速填写。

    照片只预览不落库、不做 OCR 识别（页面写明规划中），数值由家人
    对照照片填，校验与文件导入、手填同一套。
    """
    import base64

    from .importing import (TYPE_MAP, import_rows, parse_datetime,
                            read_csv_rows, read_xlsx_rows, save_record)

    elder = get_family_elder_or_404(request, elder_id)
    context = {"elder": elder, "type_labels": list(TYPE_MAP),
               "back_url": elder_section_url(elder, "measurements"),
               "result": None, "photo_preview": None,
               "now_value": timezone.localtime().strftime("%Y-%m-%dT%H:%M")}
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "file":
            upload = request.FILES.get("data_file")
            if not upload:
                messages.error(request, "请先选择要导入的 CSV 或 Excel 文件。")
            else:
                try:
                    if upload.name.lower().endswith(".xlsx"):
                        rows, recognized = read_xlsx_rows(upload)
                    elif upload.name.lower().endswith(".csv"):
                        rows, recognized = read_csv_rows(upload)
                    else:
                        raise ValueError("只支持 .csv 和 .xlsx 文件。")
                except ValueError as exc:
                    messages.error(request, str(exc))
                else:
                    context["result"] = import_rows(elder, rows, recognized)
        elif action == "photo":
            photo = request.FILES.get("photo")
            if not photo or not photo.content_type.startswith("image/"):
                messages.error(request, "请上传一张测量照片（图片文件）。")
            elif photo.size > 8 * 1024 * 1024:
                messages.error(request, "照片太大了，请压缩到 8MB 以内再传。")
            else:
                encoded = base64.b64encode(photo.read()).decode()
                context["photo_preview"] = f"data:{photo.content_type};base64,{encoded}"
        elif action == "photo_save":
            measured_at = parse_datetime(request.POST.get("measured_at"))
            values = {col: request.POST.get(col, "").strip()
                      for col in ("收缩压", "舒张压", "心率", "血糖", "血氧", "体重")}
            if measured_at is None:
                messages.error(request, "测量时间没填对，请检查。")
            else:
                _, error = save_record(
                    elder, request.POST.get("type_label", ""), measured_at, values)
                if error:
                    messages.error(request, error)
                else:
                    messages.success(request, "已按照片数值保存一条测量记录。")
                    return redirect("record_import", elder_id=elder.id)
    return render(request, "family/record_import.html", context)


@family_required
def import_template_download(request, elder_id):
    from django.http import HttpResponse

    from .importing import template_csv

    get_family_elder_or_404(request, elder_id)
    response = HttpResponse(template_csv().encode("utf-8-sig"),
                            content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="yaoanban-import-template.csv"'
    return response


@family_required
def import_sample_download(request, elder_id):
    from django.http import HttpResponse

    from .importing import sample_csv

    get_family_elder_or_404(request, elder_id)
    response = HttpResponse(sample_csv().encode("utf-8-sig"),
                            content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="yaoanban-sample-14days.csv"'
    return response
