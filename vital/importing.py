"""测量数据文件导入：CSV / Excel 智能识别、校验与去重。

不用按模板改表：系统自己认表头。列名别名（高压/上压/sys 都算收缩压）、
标题行、带单位的数值、132/84 合并血压列都能认；没有「类型」列时按
有值的列推断，一行多个指标拆成多条记录。原模板格式完全兼容。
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

# 表头别名 -> 内部列名。内部列名在 COLUMNS 之外还有：
# 血压合并（132/84 一列）、空腹血糖/餐后血糖（分列时）、备注。
HEADER_ALIASES = {
    "日期时间": ["日期时间", "测量时间", "记录时间", "测量日期", "记录日期",
                 "日期", "时间", "datetime", "date", "time"],
    "类型": ["类型", "项目", "指标", "测量项目", "测量类型", "type"],
    "收缩压": ["收缩压", "高压", "上压", "sys", "sbp", "systolic"],
    "舒张压": ["舒张压", "低压", "下压", "dia", "dbp", "diastolic"],
    "心率": ["心率", "脉搏", "脉率", "hr", "pulse", "heartrate"],
    "空腹血糖": ["空腹血糖", "空腹"],
    "餐后血糖": ["餐后2小时血糖", "餐后两小时血糖", "餐后血糖", "餐后"],
    "血糖": ["血糖值", "血糖", "glucose", "glu"],
    "血氧": ["血氧饱和度", "氧饱和度", "血氧", "spo2", "sao2"],
    "体重": ["体重值", "体重", "weight", "kg"],
    "血压合并": ["血压", "bp"],
    "备注": ["备注", "说明", "备注说明", "note", "notes", "remark"],
}

# 类型列里的写法 -> 标准类型
TYPE_ALIASES = {
    "血压": "血压", "bp": "血压",
    "空腹血糖": "空腹血糖", "空腹": "空腹血糖",
    "餐后血糖": "餐后血糖", "餐后": "餐后血糖",
    "餐后2小时": "餐后血糖", "餐后两小时": "餐后血糖",
    "血糖": "血糖", "glucose": "血糖",
    "血氧": "血氧", "氧饱和度": "血氧", "血氧饱和度": "血氧", "spo2": "血氧",
    "心率": "心率", "脉搏": "心率", "脉率": "心率", "hr": "心率",
    "体重": "体重", "weight": "体重",
}

_DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d",
    "%Y.%m.%d %H:%M", "%Y.%m.%d",
    "%Y年%m月%d日 %H:%M", "%Y年%m月%d日%H时%M分",
    "%Y年%m月%d日 %H时%M分", "%Y年%m月%d日%H时", "%Y年%m月%d日",
    "%m月%d日 %H:%M", "%m月%d日",
    "%m-%d %H:%M", "%m-%d", "%m/%d %H:%M", "%m/%d",
]

_UNIT_RE = re.compile(
    r"(mmhg|mmol\s*/\s*l|mmol|bpm|次\s*/\s*分|次/分钟|公斤|千克|kg|%)",
    re.IGNORECASE)
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
_BP_PAIR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)")


def parse_datetime(value):
    """容错解析日期时间，返回带时区的 datetime；解析不了返回 None。

    支持 Excel 的 datetime/date 单元格和序列号（如 46000），以及
    2026-12-27 08:00、2026/12/27、2026年12月27日、12-27 等写法；
    只写月-日的按今年算，只写日期的默认早上 8 点。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, time(8, 0))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        dt = _excel_serial(value)
        if dt is None:
            return None
    else:
        text = re.sub(r"\s+", " ", str(value).strip())
        # 纯数字按 Excel 序列日期认（如 46000、46000.5）
        if re.fullmatch(r"\d{5}(?:\.\d+)?", text):
            dt = _excel_serial(float(text))
            if dt is None:
                return None
        else:
            dt = _parse_date_text(text)
            if dt is None:
                return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _excel_serial(value):
    """Excel 序列日期转 datetime（1899-12-30 为第 0 天）。"""
    if not 20000 <= value <= 80000:
        return None
    dt = datetime(1899, 12, 30) + timedelta(days=float(value))
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
        dt = dt.replace(hour=8)
    return dt


def _parse_date_text(text):
    text = text.replace("T", " ")
    afternoon = "下午" in text or "晚上" in text
    text = re.sub(r"(上午|下午|早上|晚上|中午)", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    else:
        return None
    if dt.year == 1900:  # 只写了月-日
        dt = dt.replace(year=timezone.localdate().year)
    if afternoon and dt.hour < 12:
        dt = dt.replace(hour=dt.hour + 12)
    if dt.hour == 0 and dt.minute == 0 and ":" not in text and "时" not in text:
        dt = dt.replace(hour=8)
    return dt


def _num(value):
    """单元格转数字字符串；空返回 ''，非数字返回 None。

    自动剥离单位：132mmHg、6.6mmol/L、97%、58.6kg、72次/分 都能认。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return str(Decimal(str(value)))
        except InvalidOperation:
            return None
    text = _UNIT_RE.sub("", str(value).strip())
    match = _NUMBER_RE.search(text)
    if not match:
        return None
    try:
        return str(Decimal(match.group()))
    except InvalidOperation:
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


def _infer_types(values, remark):
    """无类型列时按有值的列推断，返回 [(类型, 该条用的 values), ...]。

    一行多个指标拆多条：血压+心率+体重同行 -> 三条（心率另成一条，
    这样心率图表才有数据；血压记录里也保留脉搏）。
    """
    inferred = []
    if values.get("收缩压") and values.get("舒张压"):
        inferred.append(("血压", values))
    for label in ("空腹血糖", "餐后血糖"):
        if values.get(label):
            inferred.append((label, {**values, "血糖": values[label]}))
    if values.get("血糖"):
        if "餐后" in remark:
            label = "餐后血糖"
        elif "空腹" in remark:
            label = "空腹血糖"
        else:
            label = "空腹血糖"  # 没说明默认空腹，最常见
        inferred.append((label, values))
    if values.get("血氧"):
        inferred.append(("血氧", values))
    if values.get("心率"):
        inferred.append(("心率", values))
    if values.get("体重"):
        inferred.append(("体重", values))
    return inferred


def import_rows(elder, rows, recognized=None):
    """rows: [(行号, {内部列名: 单元格}), ...]，逐行导入，坏行不中断。

    返回 {success, skipped, errors, recognized}；recognized 是列映射
    说明（如「高压→收缩压」），给结果页让用户确认系统认对了。
    """
    result = {"success": 0, "skipped": 0, "errors": [],
              "recognized": recognized or []}
    for line_no, row in rows:
        cells = {k: ("" if v is None else v) for k, v in row.items()}
        if all(str(v).strip() == "" for v in cells.values()):
            continue  # 空行跳过
        measured_at = parse_datetime(cells.get("日期时间"))
        if measured_at is None:
            result["errors"].append((line_no, "日期时间解析不了，请写如 2026-12-27 08:00"))
            continue
        remark = str(cells.get("备注", "") or "")

        # 数值解析：剥单位；132/84 合并列拆开
        values, bad = {}, None
        for col in ("收缩压", "舒张压", "心率", "血糖", "空腹血糖",
                    "餐后血糖", "血氧", "体重"):
            raw = cells.get(col, "")
            if col == "收缩压" and isinstance(raw, str) and _BP_PAIR_RE.search(raw):
                pair = _BP_PAIR_RE.search(raw)
                raw = pair.group(1)
                if not str(cells.get("舒张压", "")).strip():
                    cells["舒张压"] = pair.group(2)
            num = _num(raw)
            if num is None:
                bad = f"“{col}”不是数字：{raw}"
                break
            if col in ("收缩压", "舒张压", "心率") and num:
                num = str(int(Decimal(num)))
            values[col] = num
        if bad:
            result["errors"].append((line_no, bad))
            continue
        combined = cells.get("血压合并", "")
        if combined not in ("", None):
            pair = _BP_PAIR_RE.search(str(combined))
            if pair:
                if not values.get("收缩压"):
                    values["收缩压"] = str(int(Decimal(pair.group(1))))
                if not values.get("舒张压"):
                    values["舒张压"] = str(int(Decimal(pair.group(2))))
            elif not values.get("收缩压"):
                num = _num(combined)
                if num:
                    values["收缩压"] = str(int(Decimal(num)))

        # 决定这一行要导入哪些记录
        type_raw = str(cells.get("类型", "") or "").strip()
        if type_raw:
            type_label = TYPE_ALIASES.get(type_raw.lower(), type_raw)
            if type_label not in TYPE_MAP:
                result["errors"].append(
                    (line_no, f"类型“{type_raw}”不认识，应填 {'/'.join(TYPE_MAP)}"))
                continue
            if type_label == "血糖":  # 备注里写了餐后/空腹就按备注分
                if "餐后" in remark:
                    type_label = "餐后血糖"
                elif "空腹" in remark:
                    type_label = "空腹血糖"
            if type_label in ("空腹血糖", "餐后血糖") and not values.get("血糖"):
                values["血糖"] = values.get(type_label, "")
            records = [(type_label, values)]
        else:
            records = _infer_types(values, remark)
            if not records:
                if values.get("收缩压") or values.get("舒张压"):
                    reason = "血压要收缩压和舒张压都有值（或写成 132/84 一列）"
                else:
                    reason = "这一行没有认出可导入的测量数值"
                result["errors"].append((line_no, reason))
                continue

        for type_label, record_values in records:
            if _is_duplicate(elder, type_label, measured_at):
                result["skipped"] += 1
                continue
            _, error = save_record(elder, type_label, measured_at, record_values)
            if error:
                prefix = f"{type_label}：" if len(records) > 1 else ""
                result["errors"].append((line_no, prefix + error))
            else:
                result["success"] += 1
    return result


# ---------- 表头识别 ----------

def _normalize_header(value):
    text = str(value or "").strip().lower()
    text = re.sub(r"[\s_\-—–·/\\]+", "", text)
    text = re.sub(r"[（(【\[].*?[）)】\]]", "", text)  # 去掉（mmHg）等括号说明
    return text


def _match_header(value):
    """一个表头单元格 -> 内部列名，认不出返回 None。"""
    original = str(value or "")
    if "血糖" in original and "餐后" in original:
        return "餐后血糖"
    if "血糖" in original and "空腹" in original:
        return "空腹血糖"
    raw = _normalize_header(value)
    if not raw:
        return None
    # 先精确匹配（kg 这种短别名只能精确认，避免误伤）
    for field, aliases in HEADER_ALIASES.items():
        if raw in aliases:
            return field
    stripped = _UNIT_RE.sub("", raw)
    for field, aliases in HEADER_ALIASES.items():
        if stripped in aliases:
            return field
    # 再包含匹配，长别名优先（餐后血糖 先于 血糖，收缩压 先于 血压）
    candidates = [(alias, field) for field, aliases in HEADER_ALIASES.items()
                  for alias in aliases if len(alias) >= 2]
    for alias, field in sorted(candidates, key=lambda x: -len(x[0])):
        if alias in stripped:
            return field
    return None


def _rows_from_grid(grid):
    """二维表 -> ([(行号, {内部列名: 值})], 列映射说明)。

    前 10 行内找表头行（空行/标题/说明行跳过，首列可为空）：
    认出的列最多、且含日期列和至少一个指标/类型列的那行。
    """
    best = None  # (得分, 行下标, [(列下标, 原表头, 内部列名)])
    for idx, row in enumerate(grid[:10]):
        mapping = []
        for col_idx, cell in enumerate(row):
            field = _match_header(cell)
            if field:
                mapping.append((col_idx, str(cell).strip(), field))
        fields = {f for _, _, f in mapping}
        if "日期时间" not in fields:
            continue
        if not (fields - {"日期时间", "备注"}):
            continue
        if best is None or len(fields) > best[0]:
            best = (len(fields), idx, mapping)
    if best is None:
        raise ValueError(
            "没认出表头：表格里要有日期列和测量数值列（如高压、低压、血糖）。"
            "自己的表格可直接传，不确定格式可下载模板参考。")
    _, header_idx, mapping = best
    recognized = []
    for _, original, field in mapping:
        label = "血压" if field == "血压合并" else field
        text = original if original == label else f"{original}→{label}"
        if text not in recognized:
            recognized.append(text)
    rows = []
    for idx in range(header_idx + 1, len(grid)):
        cells = {}
        for col_idx, _, field in mapping:
            value = grid[idx][col_idx] if col_idx < len(grid[idx]) else ""
            # 同一指标出现两列（如心率+脉搏）：取先有值的那列
            if field not in cells or (
                    str(cells[field]).strip() == "" and str(value or "").strip()):
                cells[field] = "" if value is None else value
        rows.append((idx + 1, cells))  # 行号与文件一致
    return rows, recognized


def read_csv_rows(upload):
    """读 CSV，兼容 utf-8-sig / gbk，分隔符逗号/制表符/分号都认。

    返回 (rows, 列映射说明)。
    """
    raw = upload.read()
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("文件编码读不了，请另存为 UTF-8 的 CSV 或 .xlsx 再试")
    lines = [ln for ln in text.splitlines() if ln.strip()][:10]
    delimiter = max([",", "\t", ";"],
                    key=lambda d: sum(ln.count(d) for ln in lines))
    grid = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    return _rows_from_grid(grid)


def read_xlsx_rows(upload):
    """读 .xlsx 第一个工作表，表头行自动定位。返回 (rows, 列映射说明)。"""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(upload, read_only=True, data_only=True)
    except Exception:
        raise ValueError("Excel 文件读不了，请确认是 .xlsx 格式（.xls 请另存为 .xlsx）")
    grid = [list(row) for row in workbook.active.iter_rows(values_only=True)]
    return _rows_from_grid(grid)


def template_csv():
    """导入模板：表头 + 三行示例，照着改即可（自己的表格也可直接传）。"""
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
