"""七日计划与统计的用例实现：生成、调整执行、重排、首页摘要与处理统计。

本模块管理 daily_plan 与 plan_entry。库存扣减、有效期、风险与提醒均调用对应业务模块。
"""
import json
from datetime import date, timedelta
from itertools import groupby
from operator import itemgetter

from app.commonbase.clock import today
from app.commonbase.constants import ItemType, ReminderStatus
from app.commonbase.db import transaction
from app.commonbase.errors import ApiError
from app.commonbase.validation import (invalid, validate_date, validate_date_order, validate_enum,
                                       validate_nonneg_int, validate_required, validate_text)
from app.services import stock
from app.routes.refresh import refresh_derived
from app.services.foodstock.service import consume_for_plan
from app.services.planstats import repository as repo
from app.services.remindercenter import repository as reminder_repo
from app.services.remindercenter.service import refresh_plan_reminders

PERIOD_DAYS = 7
MAX_CAPACITY = 9999
LEVEL_ORDER = {"正常": 1, "关注": 2, "预警": 3, "紧急": 4}
ACTIONS = ("COMPLETE", "SKIP", "ADJUST")
CAPACITY_KIND = "CAPACITY"
EXCLUDED_KIND = "EXCLUDED"


# ---------------------------------------------------------------- 通用小工具
def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _percent(part, total):
    """完成率与处理率都是 0—100 的百分数；分母为 0 时返回 None，界面显示“—”。"""
    return None if not total else round(part * 100.0 / total, 1)


def _days(start, end):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def _window(start):
    first = date.fromisoformat(start)
    if first > date.max - timedelta(days=PERIOD_DAYS - 1):
        invalid("start_date", "起始日必须能形成完整的七天周期", "DATE_ORDER_ERROR")
    return first.isoformat(), (first + timedelta(days=PERIOD_DAYS - 1)).isoformat()


def _expiry(batch):
    """有效截止日复用库存模块的派生规则（包装期与开封期取小）。"""
    try:
        return stock.effective_expiry(batch)
    except (ValueError, TypeError):
        return None


def _sort_key(batch):
    """有效截止日升序 → 风险等级降序 → 分数降序 → 批次编号升序，保证同输入必得同输出。"""
    return (batch["effective_expiry"], -LEVEL_ORDER.get(batch.get("level"), 0),
            -(batch.get("score") or 0), batch["item_id"])


def _assignable(batch, day, start, end):
    """候选资格：有余量、在库、有效期已知且落在“计算日起、周期内”。"""
    if not batch["quantity"] or batch["stock_status"] != "ACTIVE":
        return False
    expiry = _expiry(batch)
    if expiry is None:
        return False
    batch["effective_expiry"] = expiry
    return max(day, start) <= expiry <= end and expiry >= day


def _allocate(candidates, capacities, completed_slots=()):
    """逐份分配到不晚于截止日的最早可用日；剩余部分计入未安排（风险预警值）。"""
    assignments, unassigned = [], []
    for batch in candidates:
        left, expiry = batch["quantity"], batch["effective_expiry"]
        for plan_date in sorted(capacities):
            if left <= 0 or plan_date > expiry:
                break
            if (batch["item_id"], plan_date) in completed_slots:
                continue
            take = min(left, capacities[plan_date])
            if take > 0:
                capacities[plan_date] -= take
                left -= take
                assignments.append({"item_id": batch["item_id"], "plan_date": plan_date,
                                    "quantity": take, "effective_expiry": expiry, "name": batch["name"]})
        if left > 0:
            unassigned.append({"item_id": batch["item_id"], "quantity": left, "kind": CAPACITY_KIND,
                               "reason": f"截止日 {expiry} 前容量不足"})
    return assignments, unassigned


def _entry(entry):
    """计划项对外视图：附带批次余量与有效截止日，前端不必再请求一次批次详情。"""
    return {
        "entry_id": entry["entry_id"], "plan_id": entry["plan_id"], "item_id": entry["item_id"],
        "plan_date": entry["plan_date"], "quantity": entry["quantity"],
        "entry_status": entry["entry_status"], "reason": entry["reason"],
        "event_id": entry["event_id"], "name": entry["name"], "display_unit": entry["display_unit"],
        "stock_quantity": entry["stock_quantity"], "stock_status": entry["stock_status"],
        "effective_expiry": _expiry(entry), "level": entry.get("level"), "score": entry.get("score"),
    }


def _progress(entries):
    completed = sum(e["quantity"] for e in entries if e["entry_status"] == "COMPLETED")
    skipped = sum(e["quantity"] for e in entries if e["entry_status"] == "SKIPPED")
    total = sum(e["quantity"] for e in entries)
    return {"completed_quantity": completed, "skipped_quantity": skipped,
            "pending_quantity": total - completed - skipped, "total_quantity": total,
            "completion_rate": _percent(completed, total)}


def _plan_detail(plan_id):
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise ApiError("NOT_FOUND", "找不到这个计划", 404)
    entries = [_entry(e) for e in repo.entries_of_plan(plan_id)]
    days = []
    for plan_date in _days(plan["start_date"], plan["end_date"]):
        same_day = [e for e in entries if e["plan_date"] == plan_date]
        days.append({
            "plan_date": plan_date, "capacity": plan["daily_capacity"],
            "planned_quantity": sum(e["quantity"] for e in same_day),
            "completed_quantity": sum(e["quantity"] for e in same_day if e["entry_status"] == "COMPLETED"),
            "entries": same_day,
        })
    return {
        "plan_id": plan["plan_id"], "start_date": plan["start_date"], "end_date": plan["end_date"],
        "daily_capacity": plan["daily_capacity"], "potential_waste": plan["potential_waste"],
        "is_current": bool(plan["is_current"]), "generated_date": plan["generated_date"],
        "selection_scope": plan["selection_scope"], "unassigned_details": plan["unassigned_details"],
        "days": days, "entries": entries, "progress": _progress(entries),
    }


def _scope(payload):
    raw = payload.get("scope", {})
    if not isinstance(raw, dict):
        invalid("scope", "筛选条件必须是对象")
    scope = {}
    if raw.get("category_id") not in (None, ""):
        scope["category_id"] = validate_nonneg_int(raw["category_id"], "scope.category_id", 2**63 - 1, 1)
    if raw.get("storage_location") not in (None, ""):
        scope["storage_location"] = validate_text(raw["storage_location"], "scope.storage_location", 1, 30)
    if raw.get("item_ids") not in (None, "", []):
        values = raw["item_ids"]
        if not isinstance(values, list):
            values = [values]
        scope["item_ids"] = sorted({validate_nonneg_int(v, "scope.item_ids", 2**63 - 1, 1) for v in values})
    return scope


# ---------------------------------------------------------------- 1 生成计划
def generate_plan(payload):
    validate_required(payload, ["start_date", "daily_capacity"])
    start = validate_date(payload["start_date"], "start_date").isoformat()
    capacity = validate_nonneg_int(payload["daily_capacity"], "daily_capacity", MAX_CAPACITY, 1)
    replace_current = payload.get("replace_current", False)
    if not isinstance(replace_current, bool):
        invalid("replace_current", "请使用 true 或 false")
    scope = _scope(payload)
    day = today()
    if start < day:
        invalid("start_date", "起始日不能早于计算日", "DATE_ORDER_ERROR")
    start_date, end_date = _window(start)

    with transaction() as db:
        refresh_derived(None, calculation_date=day, connection=db)
        return _generate(db, scope, day, start_date, end_date, capacity, replace_current)


def _generate(db, scope, day, start_date, end_date, capacity, replace_current):
    batches = repo.candidates(scope)
    candidates = sorted((b for b in batches if _assignable(b, day, start_date, end_date)), key=_sort_key)
    if not candidates:
        # 先判候选再判冲突：用户在没有可安排批次时不该被要求确认“替换现有计划”。
        return {"plan": None, "candidate_count": 0, "selection_scope": scope,
                "message": "该周期内没有可安排的食品批次，现有计划保持不变。"}

    current = repo.current_plan()
    if current is not None and not replace_current:
        raise ApiError("STATE_CONFLICT",
                       f"已存在当前计划（plan_id={current['plan_id']}），如需替换请传 replace_current=true",
                       409, "replace_current")

    capacities = {plan_date: capacity for plan_date in _days(start_date, end_date)}
    assignments, unassigned = _allocate(candidates, capacities)
    potential_waste = sum(item["quantity"] for item in unassigned)
    if current is not None:
        repo.demote_plans(db)
    plan_id = repo.insert_plan(db, {
        "start_date": start_date, "end_date": end_date, "daily_capacity": capacity,
        "potential_waste": potential_waste, "is_current": 1,
        "selection_scope": _json({"category_id": scope.get("category_id"),
                                  "storage_location": scope.get("storage_location"),
                                  "item_ids": scope.get("item_ids"),
                                  "candidate_item_ids": [b["item_id"] for b in candidates]}),
        "unassigned_details": _json(unassigned), "generated_date": day,
    })
    created = repo.insert_entries(db, plan_id, assignments)
    refresh_plan_reminders(day, db)
    return {"plan": _plan_detail(plan_id), "candidate_count": len(candidates), "selection_scope": scope,
            "entry_count": len(created),
            "message": f"已安排 {len(created)} 项，未安排 {len(unassigned)} 项。"}


# ---------------------------------------------------------------- 2 读取计划
def get_current_plan():
    with transaction() as db:
        current = repo.current_plan(db)
        if current is None:
            return None
        refresh_derived(None, calculation_date=today(), connection=db)
        return _plan_detail(current["plan_id"])


def list_entries(plan_id):
    with transaction() as db:
        plan = repo.get_plan(plan_id, db)
        if plan is None:
            raise ApiError("NOT_FOUND", "找不到这个计划", 404)
        if plan["is_current"]:
            refresh_derived(None, calculation_date=today(), connection=db)
        entries = [_entry(e) for e in repo.entries_of_plan(plan_id)]
        return {"plan_id": plan["plan_id"], "start_date": plan["start_date"], "end_date": plan["end_date"],
                "daily_capacity": plan["daily_capacity"], "is_current": bool(plan["is_current"]),
                "entries": entries, "progress": _progress(entries)}


# ---------------------------------------------------------------- 3 处理计划项
def process_entry(entry_id, payload):
    action = validate_enum(payload.get("action"), ACTIONS, "action")
    day = today()
    with transaction() as db:
        entry = repo.get_entry(entry_id, db)
        if entry is None:
            raise ApiError("NOT_FOUND", "找不到这个计划项", 404)
        if not entry["is_current"]:
            raise ApiError("STATE_CONFLICT", "历史计划只读，不能处理其中的计划项", 409)
        was_completed = entry["entry_status"] == "COMPLETED"
        if action == "COMPLETE":
            _complete(db, entry, day)
        elif action == "SKIP":
            _skip(db, entry, payload)
        else:
            _adjust(db, entry, payload, day)
        refresh_plan_reminders(day, db)
        saved = repo.get_entry(entry_id, db)
    result = {"entry": _entry(saved), "event_id": saved["event_id"],
              "already_completed": was_completed, "refresh_completed": True}
    if action == "COMPLETE":
        remaining = saved["completed_stock_quantity"]
        result["item_quantity_after"] = saved["stock_quantity"] if remaining is None else remaining
        view = result["entry"]
        view.update(level=None, score=None)
        result["refresh_completed"] = stock.refresh_status([entry["item_id"]], day,
                                                          saved_item=view, event_id=saved["event_id"])
    return result


def _complete(db, entry, day):
    if entry["entry_status"] == "COMPLETED":
        return
    if entry["entry_status"] == "SKIPPED":
        raise ApiError("STATE_CONFLICT", "已跳过的计划项不能再标记为完成", 409)
    if entry["quantity"] > entry["stock_quantity"]:
        raise ApiError("QUANTITY_EXCEEDED", f"当前仅余 {entry['stock_quantity']} 份", 409, "quantity")
    event_id = consume_for_plan(db, entry["item_id"], entry["quantity"], day)
    repo.set_status(db, entry["entry_id"], "COMPLETED", event_id=event_id)


def _skip(db, entry, payload):
    if entry["entry_status"] != "PENDING":
        raise ApiError("STATE_CONFLICT", f"计划项已是 {entry['entry_status']}，不能再跳过", 409)
    reason = validate_text(payload.get("reason", ""), "reason", 0, 120)
    repo.set_status(db, entry["entry_id"], "SKIPPED", reason=reason)


def _adjust(db, entry, payload, day):
    if entry["entry_status"] != "PENDING":
        raise ApiError("STATE_CONFLICT", f"计划项已是 {entry['entry_status']}，不能再调整", 409)
    validate_required(payload, ["new_date", "new_quantity"])
    new_date = validate_date(payload["new_date"], "new_date").isoformat()
    quantity = validate_nonneg_int(payload["new_quantity"], "new_quantity", MAX_CAPACITY, 1)
    expiry = _expiry(entry)
    if expiry is None:
        raise ApiError("STATE_CONFLICT", "这个批次没有有效截止日，无法排入计划", 409)
    if new_date < day or new_date < entry["start_date"] or new_date > entry["end_date"] or new_date > expiry:
        invalid("new_date", f"新日期必须在 {max(day, entry['start_date'])} 至 {min(entry['end_date'], expiry)} 之间",
                "DATE_ORDER_ERROR")
    plan_id, entry_id = entry["plan_id"], entry["entry_id"]
    if repo.row_exists(plan_id, entry["item_id"], new_date, entry_id):
        raise ApiError("STATE_CONFLICT", "目标日期已有同一批次的计划项，请改为合并数量或换一天", 409)
    used = repo.day_load(plan_id, new_date, entry_id)
    if used + quantity > entry["daily_capacity"]:
        raise ApiError("STATE_CONFLICT",
                       f"目标日期容量不足：已安排 {used}，每日容量 {entry['daily_capacity']}", 409, "new_quantity")
    others = repo.pending_quantity(plan_id, entry["item_id"], entry_id)
    if others + quantity > entry["stock_quantity"]:
        raise ApiError("QUANTITY_EXCEEDED",
                       f"同一批次未完成量加本次调整超过当前余量 {entry['stock_quantity']}",
                       409, "new_quantity")
    repo.move_entry(db, entry_id, new_date, quantity)


# ---------------------------------------------------------------- 4 按余量重排
def reschedule_plan(plan_id):
    day = today()
    with transaction() as db:
        return _reschedule(db, plan_id, day)


def _reschedule(db, plan_id, day):
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise ApiError("NOT_FOUND", "找不到这个计划", 404)
    if not plan["is_current"]:
        raise ApiError("STATE_CONFLICT", "历史计划只读，不能重排", 409)

    refresh_derived(None, calculation_date=day, connection=db)
    entries = repo.entries_of_plan(plan_id)
    kept = [e for e in entries if e["entry_status"] == "COMPLETED"]
    candidates = repo.candidates_by_ids(sorted(
        set(plan["selection_scope"].get("candidate_item_ids") or []) | {e["item_id"] for e in entries}))

    capacities = {plan_date: (0 if plan_date < day else plan["daily_capacity"])
                  for plan_date in _days(plan["start_date"], plan["end_date"])}
    for entry in kept:
        if entry["plan_date"] in capacities:
            capacities[entry["plan_date"]] = max(0, capacities[entry["plan_date"]] - entry["quantity"])

    eligible, excluded = [], []
    for batch in candidates:
        expiry = _expiry(batch)
        if not batch["quantity"]:
            excluded.append({"item_id": batch["item_id"], "quantity": 0, "kind": EXCLUDED_KIND,
                             "reason": "批次当前余量为 0"})
        elif batch["stock_status"] == "ARCHIVED":
            excluded.append({"item_id": batch["item_id"], "quantity": 0, "kind": EXCLUDED_KIND,
                             "reason": "批次已归档"})
        elif batch["stock_status"] != "ACTIVE":
            excluded.append({"item_id": batch["item_id"], "quantity": batch["quantity"],
                             "kind": EXCLUDED_KIND, "reason": "批次已停用"})
        elif expiry is None:
            excluded.append({"item_id": batch["item_id"], "quantity": batch["quantity"],
                             "kind": EXCLUDED_KIND, "reason": "缺少有效截止日"})
        elif expiry < day:
            excluded.append({"item_id": batch["item_id"], "quantity": batch["quantity"],
                             "kind": EXCLUDED_KIND, "reason": f"有效截止日 {expiry} 已过期"})
        else:
            batch["effective_expiry"] = expiry
            eligible.append(batch)

    completed_slots = {(entry["item_id"], entry["plan_date"]) for entry in kept}
    assignments, unassigned = _allocate(sorted(eligible, key=_sort_key), capacities, completed_slots)
    details = unassigned + excluded
    removed = repo.delete_unfinished(db, plan_id)
    created = repo.insert_entries(db, plan_id, assignments)
    repo.update_plan_totals(db, plan_id, details, sum(i["quantity"] for i in unassigned))
    refresh_plan_reminders(day, db)
    return {"plan": _plan_detail(plan_id), "replaced_entries": removed,
            "assigned_entries": created, "excluded_entries": excluded,
            "message": f"重排后安排 {len(created)} 项，替换 {len(removed)} 项，排除 {len(excluded)} 个批次。"}


# ---------------------------------------------------------------- 5 首页摘要
def _type_summary(item_type, day, lead):
    batches = repo.batches_of_type(item_type)
    counts = {"in_stock": 0, "near_expiry": 0, "expired": 0}
    for batch in batches:
        batch["lead_days"] = lead
        state = stock.date_fields(batch, day)
        if state["date_state"] == "EXPIRED" and batch["quantity"]:
            counts["expired"] += 1
        if batch["stock_status"] == "ACTIVE":
            counts["in_stock"] += 1
            if state["date_state"] == "NEAR":
                counts["near_expiry"] += 1
    return {"in_stock_count": counts["in_stock"], "near_expiry_count": counts["near_expiry"],
            "expired_count": counts["expired"], "lead_days": lead,
            "detail_query": {"in_stock": {"item_type": item_type, "stock_status": "ACTIVE"},
                             "near_expiry": {"item_type": item_type, "stock_status": "ACTIVE", "date_state": "NEAR"},
                             "expired": {"item_type": item_type, "date_state": "EXPIRED"}}}


def _today_plan(day):
    current = repo.current_plan()
    if current is None:
        return {"has_plan": False}
    totals = repo.today_entries(current["plan_id"], day)
    completed = totals.get("COMPLETED", {}).get("quantity", 0)
    planned = sum(item["quantity"] for item in totals.values())
    return {"has_plan": True, "plan_id": current["plan_id"], "plan_date": day,
            "planned_quantity": planned, "completed_quantity": completed,
            "pending_quantity": totals.get("PENDING", {}).get("quantity", 0),
            "entry_count": sum(item["count"] for item in totals.values()),
            "completion_rate": _percent(completed, planned)}


def get_summary():
    day = today()
    with transaction() as db:
        refresh_derived(None, calculation_date=day, connection=db)
        preferences = reminder_repo.preferences(db)
        return {"calculation_date": day, "food": _type_summary("FOOD", day, preferences["food_lead_days"]),
                "medicine": _type_summary("MEDICINE", day, preferences["medicine_lead_days"]),
                "unread_reminder_count": reminder_repo.unread_count(db), "today_plan": _today_plan(day)}


# ---------------------------------------------------------------- 6 处理统计
def _range(filters):
    day = today()
    start = filters.get("from") or date.fromordinal(max(1, date.fromisoformat(day).toordinal() - 6)).isoformat()
    end = filters.get("to") or day
    validate_date(start, "from")
    validate_date_order(start, end, "from", "to")
    return start, end


def _stats_filters(filters):
    values = {k: v for k, v in (filters or {}).items() if v not in (None, "")}
    if "item_type" in values:
        validate_enum(values["item_type"], ItemType, "item_type")
    if "level" in values:
        validate_enum(values["level"], tuple(LEVEL_ORDER), "level")
    if "reminder_status" in values:
        validate_enum(values["reminder_status"], ReminderStatus, "reminder_status")
    if "category_id" in values:
        raw = str(values["category_id"])
        if not raw.isascii() or not raw.isdigit() or len(raw) > 19:
            invalid("category_id", "分类编号必须为正整数")
        values["category_id"] = validate_nonneg_int(int(raw), "category_id", 2**63 - 1, 1)
    return values


def _quantities(rows):
    food = {"consumed_quantity": 0, "discarded_quantity": 0, "unit": "份"}
    by_unit = {}
    for row in rows:
        if row["item_type"] == "FOOD":
            key = "consumed_quantity" if row["event_type"] == "CONSUME" else "discarded_quantity"
            food[key] += row["total"]
        else:
            unit = row["display_unit"]
            group = by_unit.setdefault(unit, {"unit": unit, "taken_quantity": 0, "discarded_quantity": 0})
            key = "taken_quantity" if row["event_type"] == "TAKE" else "discarded_quantity"
            group[key] += row["total"]
    groups = [by_unit[unit] for unit in sorted(by_unit)]
    medicine = {"groups": groups}
    for key in ("taken_quantity", "discarded_quantity"):
        medicine[key] = None if len(groups) > 1 else sum(group[key] for group in groups)
    return {"food": food, "medicine": medicine}


def get_stats(filters):
    values = _stats_filters(filters)
    start, end = _range(values)
    with transaction():
        rows = repo.daily_event_totals(start, end, values)
        stopped = repo.stopped_batches(start, end, values)
        reminders = repo.reminder_totals(start, end, values)
        current = repo.current_plan()
        totals = repo.plan_totals(current["plan_id"]) if current else {}

    completed = totals.get("COMPLETED", {}).get("quantity", 0)
    total = sum(item["quantity"] for item in totals.values())
    reminder_total = sum(reminders.values())
    daily = []
    for day, day_rows in groupby(rows, key=itemgetter("day")):
        amounts = _quantities(day_rows)
        food, medicine = amounts["food"], amounts["medicine"]
        # 旧版数字字段仅在相应数量可以使用同一单位表达时有值。
        discarded = medicine["discarded_quantity"]
        if discarded == 0 or not medicine["groups"]:
            discarded = food["discarded_quantity"]
        elif food["discarded_quantity"]:
            discarded = None
        daily.append({"date": day, **amounts, "consumed": food["consumed_quantity"],
                      "taken": medicine["taken_quantity"], "discarded": discarded})
    return {
        "range": {"from": start, "to": end}, **_quantities(rows), "daily": daily,
        "stopped_batch_count": stopped,
        "potential_waste": current["potential_waste"] if current else 0,
        "completion": {"plan_id": current["plan_id"] if current else None,
                       "generated_date": current["generated_date"] if current else None,
                       "completed_quantity": completed, "total_quantity": total,
                       "skipped_quantity": totals.get("SKIPPED", {}).get("quantity", 0),
                       "completion_rate": _percent(completed, total)},
        "reminder": {"total_count": reminder_total, "resolved_count": reminders.get("RESOLVED", 0),
                     "by_status": reminders, "resolution_rate": _percent(reminders.get("RESOLVED", 0),
                                                                         reminder_total)},
    }
