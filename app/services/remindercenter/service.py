"""提醒中心用例、去重与状态转换。"""
from datetime import date

from app.commonbase.clock import now, today
from app.commonbase.constants import ItemType, ReminderStatus, ReminderType
from app.commonbase.db import transaction
from app.commonbase.errors import ApiError
from app.commonbase.validation import (invalid, validate_date, validate_enum, validate_nonneg_int,
                                       validate_required)
from app.services.remindercenter import repository as repo
from app.services.stock import effective_expiry


def refresh_reminders(calculation_date, connection, item_ids=None):
    if item_ids is not None and not item_ids:
        return 0
    preferences = repo.preferences(connection)
    conditions = []
    for batch in repo.batches(connection, calculation_date, item_ids):
        conditions.extend(item_conditions(batch, preferences, calculation_date))
    count = _sync(connection, calculation_date, conditions, repo.source_records(connection, "ITEM", item_ids))
    if item_ids is None:
        count += refresh_plan_reminders(calculation_date, connection)
    return count


def refresh_plan_reminders(calculation_date, connection):
    entries = (repo.pending_entries(connection, calculation_date)
               if repo.preferences(connection)["plan_enabled"] else [])
    conditions = [{"source_kind": "ENTRY", "source_id": entry["entry_id"],
                   "reminder_type": "PLAN", "due_date": entry["plan_date"],
                   "message": f"{entry['name']}有待完成的食品计划"} for entry in entries]
    return _sync(connection, calculation_date, conditions, repo.source_records(connection, "ENTRY"))


def _sync(connection, calculation_date, conditions, previous):
    existing_by_key = {(row["source_kind"], row["source_id"], row["reminder_type"]): row
                       for row in previous}
    stamp = now()
    for value in conditions:
        value |= {"triggered_at": stamp, "triggered_date": calculation_date}
        existing = existing_by_key.pop((value["source_kind"], value["source_id"], value["reminder_type"]), None)
        if not existing:
            repo.insert(connection, value)
            continue
        changes = {"message": value["message"], "due_date": value.get("due_date")}
        if existing["status"] == "RESOLVED":
            changes |= {"status": "UNREAD", "triggered_at": stamp, "triggered_date": calculation_date,
                        "read_at": None, "resolved_at": None, "snooze_until": None}
        elif existing["status"] == "SNOOZED" and existing["snooze_until"] <= calculation_date:
            changes |= {"status": "UNREAD", "snooze_until": None}
        if any(existing[key] != val for key, val in changes.items()):
            repo.update(connection, existing["reminder_id"], changes)
    for existing in existing_by_key.values():
        if existing["status"] != "RESOLVED":
            repo.update(connection, existing["reminder_id"],
                        {"status": "RESOLVED", "resolved_at": stamp, "snooze_until": None})
    return len(conditions)


def item_conditions(batch, preferences, day):
    if batch["stock_status"] == "ARCHIVED" or batch["quantity"] <= 0:
        return []
    base = {"source_kind": "ITEM", "source_id": batch["item_id"]}
    values = []
    expiry = effective_expiry(batch)
    expired = batch["package_expiry"] < day or (expiry is not None and expiry < day)
    if expired:
        values.append(base | {"reminder_type": "EXPIRED", "due_date": expiry or batch["package_expiry"],
                              "message": f"{batch['name']}已经过期，请及时处理"})
    missing = []
    if not expired and batch["item_type"] == "MEDICINE" and expiry is None:
        missing.append("开封期限")
    if not batch["storage_condition"].strip():
        missing.append("储存说明")
    if missing:
        values.append(base | {"reminder_type": "INFO", "due_date": expiry,
                              "message": f"{batch['name']}需要补充{'、'.join(missing)}"})
    if batch["stock_status"] == "STOPPED":
        values.append(base | {"reminder_type": "STOPPED", "due_date": None,
                              "message": f"{batch['name']}已停用，仍有库存待处置"})
    if batch["stock_status"] == "ACTIVE" and not expired and batch["data_state"] == "READY":
        lead = preferences["food_lead_days"] if batch["item_type"] == "FOOD" else preferences["medicine_lead_days"]
        if (batch["days_left"] is not None and batch["days_left"] <= lead) or (batch["score"] or 0) >= 50:
            values.append(base | {"reminder_type": "NEAR", "due_date": expiry,
                                  "message": f"{batch['name']}临期或风险较高，请优先处理"})
        if (batch["item_type"] == "MEDICINE" and preferences["low_stock_enabled"]
                and batch["quantity"] < batch["min_stock"]):
            values.append(base | {"reminder_type": "LOW_STOCK", "due_date": None,
                                  "message": f"{batch['name']}库存低于最低库存线"})
    return values


def list_reminders(filters):
    filters = {key: value for key, value in filters.items() if value != ""}
    validate_enum(filters.get("filter", "ALL"), ("ALL", *ReminderStatus), "filter")
    if filters.get("item_type"):
        validate_enum(filters["item_type"], ItemType, "item_type")
    if filters.get("reminder_type"):
        validate_enum(filters["reminder_type"], ReminderType, "reminder_type")
    from app.routes.refresh import refresh_derived
    day = today()
    with transaction() as connection:
        refresh_derived(None, calculation_date=day, connection=connection)
        counts = dict.fromkeys(ReminderType, 0) | repo.visible_counts(connection)
        return {"items": repo.list_records(filters, day, connection), "unread_count": repo.unread_count(connection),
                "counts_by_type": counts, "calculation_date": day}


def process_reminder(reminder_id, payload):
    from app.routes.refresh import refresh_derived

    validate_required(payload, ["action"])
    action = validate_enum(payload["action"], ("READ", "SNOOZE"), "action")
    day = today()
    with transaction() as connection:
        reminder = repo.get(reminder_id, connection)
        if not reminder:
            raise ApiError("NOT_FOUND", "找不到这条提醒", 404)
        if reminder["status"] == "RESOLVED":
            raise ApiError("STATE_CONFLICT", "提醒对应的问题已经解决", 409)
        source = repo.source_batch(connection, reminder)
        item_ids = [reminder["source_id"]] if reminder["source_kind"] == "ITEM" and source else None
        refresh_derived(item_ids, calculation_date=day, connection=connection)
        reminder = repo.get(reminder_id, connection)
        if reminder["status"] != "RESOLVED":
            if action == "READ":
                if reminder["status"] != "READ":
                    repo.update(connection, reminder_id, {"status": "READ", "read_at": now(), "snooze_until": None})
            else:
                snooze = payload.get("snooze_until")
                validate_snooze(reminder, source, snooze, day)
                repo.update(connection, reminder_id, {"status": "SNOOZED", "snooze_until": snooze})
            return repo.get(reminder_id, connection) | {"unread_count": repo.unread_count(connection)}
    # 即使提交的操作已经失效，本次刷新产生的关闭状态仍须保留。
    raise ApiError("STATE_CONFLICT", "提醒对应的问题已经解决", 409)


def validate_snooze(reminder, batch, snooze, day):
    expiry = effective_expiry(batch)
    if (reminder["reminder_type"] == "EXPIRED" or batch["package_expiry"] < day
            or (expiry is not None and expiry < day)):
        raise ApiError("STATE_CONFLICT", "来源物品已过期，不能设置稍后提醒", 409)
    if validate_date(snooze, "snooze_until") <= date.fromisoformat(day):
        invalid("snooze_until", "再次显示日期必须晚于今天", "DATE_ORDER_ERROR")
    if expiry is not None and snooze > expiry:
        invalid("snooze_until", "再次显示日期不能晚于有效截止日", "DATE_ORDER_ERROR")


def get_preferences():
    return repo.preferences() | {"defaults": dict(repo.DEFAULT_PREFERENCES)}


def save_preferences(payload):
    from app.routes.refresh import refresh_derived

    validate_required(payload, ["food_lead_days", "medicine_lead_days", "low_stock_enabled", "plan_enabled"])
    values = {
        "food_lead_days": validate_nonneg_int(payload["food_lead_days"], "food_lead_days", 365),
        "medicine_lead_days": validate_nonneg_int(payload["medicine_lead_days"], "medicine_lead_days", 365),
    }
    for key in ("low_stock_enabled", "plan_enabled"):
        if type(payload[key]) is not bool:
            invalid(key, "此项必须为布尔值")
        values[key] = payload[key]
    with transaction() as connection:
        repo.save_preferences(connection, values)
        refresh_derived(None, calculation_date=today(), connection=connection)
        return repo.preferences(connection) | {"defaults": dict(repo.DEFAULT_PREFERENCES)}
