"""自定义周期判断：服药和血压/血糖测量共用。

三种周期：每天 / 每 N 天（以 start_date 为锚点）/ 每周指定星期几。
weekdays 存成 "0,2,4" 这样的字符串，0=周一 … 6=周日（和 date.weekday() 一致）。
"""

CYCLE_CHOICES = [
    ("daily", "每天"),
    ("every_n_days", "每 N 天"),
    ("weekdays", "每周指定星期几"),
]

WEEKDAY_CHOICES = [
    ("0", "周一"), ("1", "周二"), ("2", "周三"), ("3", "周四"),
    ("4", "周五"), ("5", "周六"), ("6", "周日"),
]


def is_due_on(cycle_type, interval_days, weekdays, start_date, day):
    """判断某一天是否在周期内。"""
    if day < start_date:
        return False
    if cycle_type == "daily":
        return True
    if cycle_type == "every_n_days":
        interval = max(int(interval_days or 1), 1)
        return (day - start_date).days % interval == 0
    if cycle_type == "weekdays":
        chosen = {int(w) for w in str(weekdays or "").split(",") if w.strip() != ""}
        return day.weekday() in chosen
    return False


def cycle_text(cycle_type, interval_days, weekdays):
    """把周期翻译成人话，页面上直接显示。"""
    if cycle_type == "daily":
        return "每天"
    if cycle_type == "every_n_days":
        return f"每 {interval_days} 天"
    names = dict(WEEKDAY_CHOICES)
    chosen = [names[w] for w in str(weekdays or "").split(",") if w in names]
    return "每" + "、".join(chosen) if chosen else "每周指定星期几"
