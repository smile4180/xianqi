"""提醒中心用例、去重与状态转换。"""
from datetime import date

from app.commonbase.clock import now, today
from app.commonbase.constants import ItemType, ReminderStatus, ReminderType
from app.commonbase.db import transaction
from app.commonbase.errors import ApiError
from app.commonbase.validation import (invalid, validate_date, validate_enum, validate_nonneg_int,
                                       validate_required)
from app.services.remindercenter import repository as repo


def refresh_reminders(calculation_date, connection):
    preferences = repo.preferences(connection)
    conditions = []
    for batch in repo.batches(connection):
        conditions.extend(item_conditions(batch, preferences))
    if preferences["plan_enabled"]:
        for entry in repo.pending_entries(connection):
            conditions.append({"source_kind": "ENTRY", "source_id": entry["entry_id"],
                               "reminder_type": "PLAN", "due_date": entry["plan_date"],
                               "message": f"{entry['name']}有待完成的食品计划"})
    active = {(value["source_kind"], value["source_id"], value["reminder_type"])
              for value in conditions}
    stamp = now()
    for value in conditions:
        value |= {"triggered_at": stamp, "triggered_date": calculation_date}
        existing = repo.record(value["source_kind"], value["source_id"], value["reminder_type"], connection)
        if not existing:
            repo.insert(connection, value)
            continue
        changes = {"message": value["message"], "due_date": value.get("due_date")}
        if existing["status"] == "RESOLVED":
            changes |= {"status": "UNREAD", "triggered_at": stamp, "triggered_date": calculation_date,
                        "read_at": None, "resolved_at": None, "snooze_until": None}
        elif existing["status"] == "SNOOZED" and existing["snooze_until"] <= calculation_date:
            changes |= {"status": "UNREAD", "read_at": None, "snooze_until": None}
        repo.update(connection, existing["reminder_id"], changes)
    for existing in repo.all_records(connection):
        key = (existing["source_kind"], existing["source_id"], existing["reminder_type"])
        if key not in active and existing["status"] != "RESOLVED":
            repo.update(connection, existing["reminder_id"],
                        {"status": "RESOLVED", "resolved_at": stamp, "snooze_until": None})
    return len(conditions)


def item_conditions(batch, preferences):
    if batch["stock_status"] == "ARCHIVED" or batch["quantity"] <= 0:
        return []
    base = {"source_kind": "ITEM", "source_id": batch["item_id"]}
    values = []
    if batch["stock_status"] == "STOPPED":
        values.append(base | {"reminder_type": "STOPPED", "due_date": None,
                              "message": f"{batch['name']}已停用，仍有库存待处置"})
        return values
    if batch["data_state"] == "EXPIRED":
        values.append(base | {"reminder_type": "EXPIRED", "due_date": batch["effective_expiry"] or batch["package_expiry"],
                              "message": f"{batch['name']}已经过期，请及时处理"})
    elif batch["data_state"] == "INFO_REQUIRED":
        values.append(base | {"reminder_type": "INFO", "due_date": batch["package_expiry"],
                              "message": f"{batch['name']}的开封期限信息需要补充"})
    else:
        lead = preferences["food_lead_days"] if batch["item_type"] == "FOOD" else preferences["medicine_lead_days"]
        if (batch["days_left"] is not None and batch["days_left"] <= lead) or (batch["score"] or 0) >= 50:
            values.append(base | {"reminder_type": "NEAR", "due_date": batch["effective_expiry"] or batch["package_expiry"],
                                  "message": f"{batch['name']}临期或风险较高，请优先处理"})
    if (batch["item_type"] == "MEDICINE" and preferences["low_stock_enabled"]
            and batch["min_stock"] > 0 and batch["quantity"] <= batch["min_stock"]):
        values.append(base | {"reminder_type": "LOW_STOCK", "due_date": None,
                              "message": f"{batch['name']}库存已降至最低库存线"})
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
    refresh_derived(None, calculation_date=day)
    return {"items": repo.list_records(filters, day), "unread_count": repo.unread_count(),
            "calculation_date": day}


def process_reminder(reminder_id, payload):
    validate_required(payload, ["action"])
    action = validate_enum(payload["action"], ("READ", "SNOOZE"), "action")
    day = today()
    with transaction() as connection:
        reminder = repo.get(reminder_id, connection)
        if not reminder:
            raise ApiError("NOT_FOUND", "找不到这条提醒", 404)
        if reminder["status"] == "RESOLVED":
            raise ApiError("STATE_CONFLICT", "提醒对应的问题已经解决", 409)
        if action == "READ":
            repo.update(connection, reminder_id, {"status": "READ", "read_at": now(), "snooze_until": None})
        else:
            if reminder["reminder_type"] == "EXPIRED":
                raise ApiError("STATE_CONFLICT", "过期提醒不能设置稍后提醒", 409)
            snooze = payload.get("snooze_until")
            snooze_date = validate_date(snooze, "snooze_until")
            if snooze_date <= date.fromisoformat(day):
                invalid("snooze_until", "再次显示日期必须晚于今天", "DATE_ORDER_ERROR")
            if reminder["due_date"] and snooze > reminder["due_date"]:
                invalid("snooze_until", "再次显示日期不能晚于有效截止日", "DATE_ORDER_ERROR")
            repo.update(connection, reminder_id, {"status": "SNOOZED", "snooze_until": snooze})
        result = repo.get(reminder_id, connection)
    return result


def get_preferences():
    return repo.preferences() | {"defaults": dict(repo.DEFAULT_PREFERENCES)}


def save_preferences(payload):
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
    from app.routes.refresh import refresh_derived
    refresh_derived(None, calculation_date=today())
    return get_preferences()
