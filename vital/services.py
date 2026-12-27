"""测量到期判断与数据图表数据（后端组装 JSON，前端 ECharts 画图）。"""
from datetime import timedelta

from django.utils import timezone

from medication.cycles import is_due_on


def due_measurements(elder, day=None):
    """今天到期且还没记录的测量计划列表（家属端提醒用）。

    按计划匹配记录：录了空腹血糖，不会误消餐后血糖的提醒，
    因为两个计划各查各的 records。
    """
    day = day or timezone.localdate()
    due = []
    plans = elder.measurement_plans.filter(is_active=True)
    for plan in plans:
        if not is_due_on(plan.cycle_type, plan.interval_days, plan.weekdays,
                         plan.start_date, day):
            continue
        done = plan.records.filter(measured_at__date=day).exists()
        if not done:
            due.append(plan)
    return due


def plan_overview(plan, today=None):
    """按现有周期算下一次，并区分今天已测、待测或无需测量。"""
    today = today or timezone.localdate()

    def is_due(day):
        return is_due_on(plan.cycle_type, plan.interval_days, plan.weekdays,
                         plan.start_date, day)

    if not plan.is_active:
        return {"status": "已停用", "due": False, "next_date": None}
    due = is_due(today)
    done = any(timezone.localdate(row.measured_at) == today for row in plan.records.all())
    status = "今日已测" if done else "今日待测" if due else "今日无需测量"
    candidate = max(plan.start_date, today + timedelta(days=1) if done else today)
    if plan.cycle_type == "every_n_days":
        interval = max(plan.interval_days, 1)
        offset = (candidate - plan.start_date).days
        next_date = candidate + timedelta(days=(-offset) % interval)
    else:
        week = (candidate + timedelta(days=offset) for offset in range(7))
        next_date = next((day for day in week if is_due(day)), None)
    return {"status": status, "due": due and not done, "next_date": next_date}


# 数据图表时间范围（仿 iPhone 健康）：日/周/月/半年，含今天往前数。
RANGE_DAYS = {"day": 1, "week": 7, "month": 30, "half": 180}
RANGE_OPTIONS = [("day", "日"), ("week", "周"), ("month", "月"), ("half", "半年")]


def parse_range(value, default="month"):
    """校验 ?range= 参数，非法值回退默认，不报错。"""
    return value if value in RANGE_DAYS else default


def range_start_date(range_key):
    from django.utils import timezone
    return timezone.localdate() - timedelta(days=RANGE_DAYS[range_key] - 1)


# 一般成人参考范围（图表标注用，具体目标以医生要求为准）
BP_SYSTOLIC_NORMAL = (90, 120)
BP_DIASTOLIC_NORMAL = (60, 80)
GLUCOSE_FASTING_NORMAL = (3.9, 6.1)
BP_NOTE = "一般成人参考：血压低于 120/80 mmHg；具体目标以医生要求为准。"
GLUCOSE_NOTE = ("一般成人参考：空腹血糖 3.9–6.1 mmol/L，"
                "餐后2小时低于 7.8 mmol/L；具体目标以医生要求为准。")
SPO2_NORMAL = (95, 100)
HEART_RATE_NORMAL = (60, 100)
SPO2_NOTE = "一般成人参考：血氧 95–100%，低于 95% 请留意，持续偏低及时就医；具体目标以医生要求为准。"
HEART_RATE_NOTE = "一般成人参考：静息心率 60–100 次/分；具体目标以医生要求为准。"
WEIGHT_NOTE = "体重看变化：短期内涨 2 公斤以上可能是水肿，请及时就医。"

# 图表配色与站点一致：深青绿 + 暖橙。
TEAL = "#0f766e"
ORANGE = "#e07b24"
GREY = "#546a64"


def _points(records, field):
    """把记录变成 ECharts 时间轴能吃的 [毫秒时间戳, 数值] 列表。

    横轴是真正的时间轴，所以同一天的空腹/餐后自然落在同一处附近，
    按钟点微偏，不会像按序号排那样跑到图最左边。
    """
    return [[int(r.measured_at.timestamp() * 1000), float(getattr(r, field))]
            for r in records]


def make_chart_data(series_specs, bands, unit, lo, hi):
    """组装一张 ECharts 折线图的数据（JSON 注入模板，前端 setOption）。

    series_specs: [(名称, 颜色, 记录列表, 取值字段, 数值标注位置 top/bottom)]
    bands: [(正常带下限, 上限, 带名)]，前端画成 markArea 浅绿带。
    lo/hi 是纵轴上下限：多条线共用同一纵轴，避免各自缩放夸大波动；
    且纵轴包含正常带，看得出离正常还有多远。
    """
    return {
        "unit": unit,
        "y_min": float(lo),
        "y_max": float(hi),
        "bands": [{"label": label, "lo": float(b_lo), "hi": float(b_hi)}
                  for b_lo, b_hi, label in bands],
        "series": [
            {"name": name, "color": color, "label_position": position,
             "points": _points(records, field)}
            for name, color, records, field, position in series_specs if records
        ],
    }


def bp_chart(elder, since=None):
    """血压数据：收缩压、舒张压两条线，共用同一纵轴。

    两条线必须按同一把尺子画：若各自按自己的最小/最大值缩放，
    130→134 的小波动会被拉满整张图，看起来像血压在剧烈跳动。
    纵轴上下各留 10 mmHg 边距，并包含正常范围带。
    """
    qs = elder.measurement_records.filter(type="bp", systolic__isnull=False, diastolic__isnull=False)
    if since is not None:
        qs = qs.filter(measured_at__date__gte=since)
    records = list(reversed(list(qs.order_by("-measured_at")[:200])))
    if not records:
        return None
    lo = min(min(r.diastolic for r in records) - 10, BP_DIASTOLIC_NORMAL[0] - 5)
    hi = max(max(r.systolic for r in records) + 10, BP_SYSTOLIC_NORMAL[1] + 5)
    return {
        "data": make_chart_data(
            [("收缩压", ORANGE, records, "systolic", "top"),
             ("舒张压", TEAL, records, "diastolic", "bottom")],
            [(*BP_SYSTOLIC_NORMAL, "收缩压正常 90–120"),
             (*BP_DIASTOLIC_NORMAL, "舒张压正常 60–80")],
            "mmHg", lo, hi),
        "note": BP_NOTE,
        "records": records,
    }


def glucose_chart(elder, since=None):
    """血糖数据：空腹、餐后（及不区分）分开几条线，同一时间轴。"""
    records = elder.measurement_records.filter(type="glucose", glucose_value__isnull=False)
    if since is not None:
        records = records.filter(measured_at__date__gte=since)
    fasting = list(reversed(list(records.filter(context="fasting").order_by("-measured_at")[:200])))
    post = list(reversed(list(records.filter(context="postprandial").order_by("-measured_at")[:200])))
    other = list(reversed(list(records.filter(context="").order_by("-measured_at")[:200])))
    all_records = fasting + post + other
    if not all_records:
        return None
    values = [float(r.glucose_value) for r in all_records]
    lo, hi = min(values) - 0.5, max(values) + 0.5
    if hi - lo < 2:  # 纵轴至少留 2 mmol/L，避免小波动画成过山车
        mid = (lo + hi) / 2
        lo, hi = mid - 1, mid + 1
    # 纵轴包含空腹正常带 3.9–6.1
    lo = min(lo, GLUCOSE_FASTING_NORMAL[0] - 0.4)
    hi = max(hi, GLUCOSE_FASTING_NORMAL[1] + 0.4)
    return {
        "data": make_chart_data(
            [("空腹", TEAL, fasting, "glucose_value", "top"),
             ("餐后", ORANGE, post, "glucose_value", "bottom"),
             ("不区分", GREY, other, "glucose_value", "top")],
            [(*GLUCOSE_FASTING_NORMAL, "空腹正常 3.9–6.1")],
            "mmol/L", round(lo, 1), round(hi, 1)),
        "note": GLUCOSE_NOTE,
        "has_other": bool(other),
        "records": sorted(all_records, key=lambda row: (row.measured_at, row.id), reverse=True),
    }


def single_chart(elder, type_, unit, color, normal=None, band_label="",
                 note="", pad_value=2, since=None):
    """血氧/心率/体重这类单个数字的趋势数据（圆点+数值标注+正常带）。

    normal 为 (低, 高) 时画浅绿正常带且纵轴包含它；体重无统一正常带，
    normal=None 只画线，并附与 7 天前对比的增减（delta7）。
    """
    qs = elder.measurement_records.filter(type=type_, value__isnull=False)
    if since is not None:
        qs = qs.filter(measured_at__date__gte=since)
    records = list(reversed(list(qs.order_by("-measured_at")[:200])))
    if not records:
        return None
    values = [float(r.value) for r in records]
    lo, hi = min(values) - pad_value, max(values) + pad_value
    if normal:
        lo = min(lo, normal[0] - pad_value)
        hi = max(hi, normal[1] + pad_value)
    if hi - lo < pad_value * 2:  # 纵轴别太窄，小波动画成过山车
        mid = (lo + hi) / 2
        lo, hi = mid - pad_value, mid + pad_value
    bands = [(*normal, band_label)] if normal else []
    result = {
        "data": make_chart_data(
            [(records[0].get_type_display(), color, records, "value", "top")],
            bands, unit, lo, hi),
        "note": note,
        "records": records,
        "latest": records[-1],
    }
    if type_ == "weight":
        # 与 7 天前最接近的一条记录对比增减（没有就为 None）。
        target = records[-1].measured_at - timedelta(days=7)
        older = [r for r in records[:-1] if r.measured_at <= target + timedelta(days=1)]
        result["delta7"] = (float(records[-1].value) - float(older[-1].value)
                            if older else None)
    return result


def spo2_chart(elder, since=None):
    return single_chart(elder, "spo2", "%", TEAL, SPO2_NORMAL,
                        "血氧正常 95–100%", SPO2_NOTE, pad_value=2, since=since)


def heart_rate_chart(elder, since=None):
    return single_chart(elder, "heart_rate", "次/分", ORANGE, HEART_RATE_NORMAL,
                        "心率正常 60–100", HEART_RATE_NOTE, pad_value=10, since=since)


def weight_chart(elder, since=None):
    return single_chart(elder, "weight", "kg", TEAL, None, "",
                        WEIGHT_NOTE, pad_value=1, since=since)
