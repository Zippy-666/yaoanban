"""测量数据文件导入：CSV / Excel 解析、校验与去重。

列格式（模板下载即此格式）：
    日期时间,类型,收缩压,舒张压,心率,血糖,血氧,体重
类型填 血压/空腹血糖/餐后血糖/血氧/心率/体重，无关列留空。
校验复用录入表单 MeasurementRecordForm，保证范围与手填一致。
"""
import csv
import io
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from .forms import MeasurementRecordForm
from .models import MeasurementRecord

COLUMNS = ["日期时间", "类型", "收缩压", "舒张压", "心率", "血糖", "血氧", "体重"]

# 文件里的中文类型 -> (模型 type, context)
TYPE_MAP = {
    "血压": ("bp", ""),
    "空腹血糖": ("glucose", "fasting"),
    "餐后血糖": ("glucose", "postprandial"),
    "血糖": ("glucose", ""),
    "血氧": ("spo2", ""),
    "心率": ("heart_rate", ""),
    "体重": ("weight", ""),
}

_DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d",
    "%Y年%m月%d日 %H:%M", "%Y年%m月%d日",
    "%m-%d %H:%M", "%m-%d", "%m/%d %H:%M", "%m/%d",
]


def parse_datetime(value):
    """容错解析日期时间，返回带时区的 datetime；解析不了返回 None。

    支持 Excel 的 datetime/date 单元格，以及 2026-12-27 08:00、
    2026/12/27、12-27 等常见写法；只写月-日的按今年算，只写日期的
    默认早上 8 点（晨起测量最常见）。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, time(8, 0))
    else:
        text = re.sub(r"\s+", " ", str(value).strip())
        dt = None
        for fmt in _DATE_FORMATS:
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return None
        if dt.year == 1900:  # 只写了月-日
            dt = dt.replace(year=timezone.localdate().year)
        if dt.hour == 0 and dt.minute == 0 and ":" not in text:
            dt = dt.replace(hour=8)
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _num(value):
    """单元格转数字字符串；空返回 ''，非数字返回 None。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    try:
        return str(Decimal(str(value).strip()))
    except (InvalidOperation, ValueError):
        return None


def save_record(elder, type_label, measured_at, values):
    """按中文类型保存一条记录，返回 (record, 错误信息)。

    values 是 {收缩压:.., 舒张压:.., 心率:.., 血糖:.., 血氧:.., 体重:..}，
    校验走 MeasurementRecordForm，与手动录入同一套范围。
    """
    if type_label not in TYPE_MAP:
        return None, f"类型“{type_label}”不认识，应填 {'/'.join(TYPE_MAP)}"
    record_type, context = TYPE_MAP[type_label]
    data = {"type": record_type, "context": context,
            "measured_at": timezone.localtime(measured_at).strftime("%Y-%m-%dT%H:%M")}
    if record_type == "bp":
        data.update(systolic=values.get("收缩压", ""),
                    diastolic=values.get("舒张压", ""),
                    pulse=values.get("心率", ""))
    elif record_type == "glucose":
        data["glucose_value"] = values.get("血糖", "")
    elif record_type == "spo2":
        data["value"] = values.get("血氧", "")
    elif record_type == "heart_rate":
        data["value"] = values.get("心率", "")
    elif record_type == "weight":
        data["value"] = values.get("体重", "")
    form = MeasurementRecordForm(data, record_type=record_type)
    if not form.is_valid():
        errors = "；".join(
            f"{form.fields[name].label}：{'、'.join(msgs)}"
            for name, msgs in form.errors.items())
        return None, errors
    record = form.save(commit=False)
    record.elder = elder
    record.measured_at = measured_at
    record.save()
    return record, ""


def _is_duplicate(elder, type_label, measured_at):
    record_type, context = TYPE_MAP[type_label]
    return MeasurementRecord.objects.filter(
        elder=elder, type=record_type, context=context,
        measured_at=measured_at).exists()


def import_rows(elder, rows):
    """rows: [(行号, {列名: 单元格}), ...]，逐行导入，坏行不中断。

    返回 {success: 条数, skipped: 重复条数, errors: [(行号, 原因), ...]}。
    """
    result = {"success": 0, "skipped": 0, "errors": []}
    for line_no, row in rows:
        cells = {k: ("" if v is None else v) for k, v in row.items()}
        if all(str(v).strip() == "" for v in cells.values()):
            continue  # 空行跳过
        type_label = str(cells.get("类型", "")).strip()
        measured_at = parse_datetime(cells.get("日期时间"))
        if measured_at is None:
            result["errors"].append((line_no, "日期时间解析不了，请写如 2026-12-27 08:00"))
            continue
        if type_label not in TYPE_MAP:
            result["errors"].append(
                (line_no, f"类型“{type_label}”不认识，应填 {'/'.join(TYPE_MAP)}"))
            continue
        values, bad = {}, None
        for col in COLUMNS[2:]:
            num = _num(cells.get(col, ""))
            if num is None:
                bad = f"“{col}”不是数字：{cells.get(col)}"
                break
            # 整数列（收缩压/舒张压/心率）去掉小数尾巴，如 132.0 -> 132
            if col in ("收缩压", "舒张压", "心率") and num:
                num = str(int(Decimal(num)))
            values[col] = num
        if bad:
            result["errors"].append((line_no, bad))
            continue
        if _is_duplicate(elder, type_label, measured_at):
            result["skipped"] += 1
            continue
        _, error = save_record(elder, type_label, measured_at, values)
        if error:
            result["errors"].append((line_no, error))
        else:
            result["success"] += 1
    return result


def read_csv_rows(upload):
    """读 CSV 上传文件，兼容 utf-8-sig（Excel 导出）和 gbk（旧版 Excel）。"""
    raw = upload.read()
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("文件编码读不了，请另存为 UTF-8 的 CSV 或 .xlsx 再试")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "类型" not in [f.strip() for f in reader.fieldnames if f]:
        raise ValueError("没找到表头，请用页面提供的模板填写（第一行是列名）")
    rows = []
    for i, row in enumerate(reader, start=2):  # 第 1 行是表头
        rows.append((i, {(k or "").strip(): v for k, v in row.items()}))
    return rows


def read_xlsx_rows(upload):
    """读 .xlsx 第一个工作表，第一行是表头。"""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(upload, read_only=True, data_only=True)
    except Exception:
        raise ValueError("Excel 文件读不了，请确认是 .xlsx 格式（.xls 请另存为 .xlsx）")
    sheet = workbook.active
    iterator = sheet.iter_rows(values_only=True)
    header = next(iterator, None)
    if not header or "类型" not in [str(h).strip() for h in header if h]:
        raise ValueError("没找到表头，请用页面提供的模板填写（第一行是列名）")
    names = [str(h).strip() if h else "" for h in header]
    rows = []
    for i, values in enumerate(iterator, start=2):
        rows.append((i, dict(zip(names, values))))
    return rows


def template_csv():
    """导入模板：表头 + 三行示例，照着改即可。"""
    today = timezone.localdate()
    lines = [",".join(COLUMNS),
             f"{today} 08:00,血压,132,84,72,,,",
             f"{today} 07:00,空腹血糖,,,,6.6,,",
             f"{today} 08:00,体重,,,,,,58.6"]
    return "\n".join(lines) + "\n"


def sample_csv():
    """示例数据：近 14 天血压/血糖/血氧/心率/体重，演示一键导入用。"""
    today = timezone.localdate()
    lines = [",".join(COLUMNS)]
    for offset in range(13, -1, -1):
        day = today - timedelta(days=offset)
        systolic = 130 + (offset * 7) % 6
        diastolic = 82 + (offset * 3) % 4
        pulse = 70 + (offset * 5) % 7
        lines.append(f"{day} 08:00,血压,{systolic},{diastolic},{pulse},,,")
        lines.append(f"{day} 07:00,空腹血糖,,,,{6.4 + (offset % 5) * 0.1:.1f},,")
        lines.append(f"{day} 10:00,餐后血糖,,,,{8.5 + (offset % 4) * 0.2:.1f},,")
        lines.append(f"{day} 08:05,血氧,,,,,{96 + offset % 3},")
        lines.append(f"{day} 08:05,心率,,,{pulse},,,")
        lines.append(f"{day} 07:30,体重,,,,,,{58.6 + (offset % 5) * 0.1:.1f}")
    return "\n".join(lines) + "\n"
