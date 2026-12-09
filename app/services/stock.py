"""批次建档、盘点、开封及处理的共享事务。"""
from datetime import date

from flask import current_app

from app.commonbase.clock import today
from app.commonbase.constants import DateKind, ItemType, OpenedRule, RiskLevel, StockStatus
from app.commonbase.db import transaction
from app.commonbase.errors import ApiError, FeatureNotImplemented
from app.commonbase.validation import (invalid, validate_date, validate_date_order, validate_enum,
                                       validate_nonneg_int, validate_required, validate_text)
from app.routes import refresh
from app.services import stock_repository as repo


def effective_expiry(batch):
    package = date.fromisoformat(batch["package_expiry"])
    medicine = batch.get("item_type") == "MEDICINE"
    if not batch.get("opened_date") or (medicine and batch.get("opened_rule") == "NONE"):
        return package.isoformat()
    if (medicine and batch.get("opened_rule") == "UNKNOWN") or batch.get("opened_days") is None:
        return None
    opened = date.fromisoformat(batch["opened_date"])
    return date.fromordinal(min(package.toordinal(), opened.toordinal() + batch["opened_days"])).isoformat()


def date_fields(batch, day):
    expiry = effective_expiry(batch)
    days = (date.fromisoformat(expiry) - date.fromisoformat(day)).days if expiry else None
    if batch["package_expiry"] < day or (days is not None and days < 0):
        state = "EXPIRED"
    elif days is None:
        state = "INFO_REQUIRED"
    elif days <= batch["lead_days"]:
        state = "NEAR"
    else:
        state = "NORMAL"
    return {"effective_expiry": expiry, "days_left": days, "date_state": state, "calculation_date": day}


def refresh_status(item_ids, day, *, saved_item=None, event_id=None):
    try:
        refresh.refresh_derived(item_ids, calculation_date=day)
        if saved_item is not None:
            # 只把本次保存对应的风险等级放进回执，另一笔写入可能已更新同一批次。
            snapshot = repo.level_for_saved_event(saved_item["item_id"], event_id, day)
            if snapshot is None:
                return False
            saved_item["level"] = snapshot["level"]
            if "score" in saved_item:
                saved_item["score"] = snapshot["score"]
        return True
    except FeatureNotImplemented:
        return False
    except Exception:
        current_app.logger.exception("库存风险或提醒刷新失败")
        return False


def rows(item_type, filters, day, refreshed):
    result = []
    for batch in repo.select_batches(item_type, day, filters):
        batch.update(date_fields(batch, day))
        batch["refresh_completed"] = refreshed
        if not refreshed:
            batch["level"] = None
        if filters.get("level") and batch["level"] != filters["level"]:
            continue
        if filters.get("date_state") and batch["date_state"] != filters["date_state"]:
            continue
        if filters.get("date_state") == "EXPIRED" and not batch["quantity"]:
            continue
        result.append(batch)
    return result


def list_items(item_type, filters):
    filters = {k: v for k, v in filters.items() if v != ""}
    if "opened" in filters:
        raw = str(filters["opened"]).lower()
        validate_enum(raw, ("0", "false", "1", "true"), "opened")
        filters["opened"] = raw in ("1", "true")
    for key, choices in (("stock_status", StockStatus), ("date_state", ("EXPIRED", "INFO_REQUIRED", "NEAR", "NORMAL")), ("level", RiskLevel)):
        if key in filters:
            validate_enum(filters[key], choices, key)
    day = today()
    refreshed = refresh_status(None, day)
    if filters.get("level") and not refreshed:
        raise ApiError("REFRESH_UNAVAILABLE", "风险等级尚未更新，请清除等级条件后查询库存", 503, "level")
    return rows(item_type, filters, day, refreshed)


def detail(item_type, item_id, day, refreshed):
    batches = rows(item_type, {"item_id": item_id}, day, refreshed)
    if not batches:
        raise ApiError("NOT_FOUND", "找不到这个批次", 404)
    return batches[0]


def get_item(item_type, item_id):
    repo.get_batch(item_id, item_type)
    day = today()
    return detail(item_type, item_id, day, refresh_status([item_id], day))


def saved(batch, event_id, day):
    # 库存快照在本次事务内读取，刷新失败或并发写入都不改变本次保存回执。
    item_id = batch["item_id"]
    refreshed = refresh_status([item_id], day, saved_item=batch, event_id=event_id)
    batch["refresh_completed"] = refreshed
    return {"save_result": {"item_id": item_id, "event_id": event_id, "quantity": batch["quantity"],
                            "stock_status": batch["stock_status"]},
            "item": batch, "refresh_completed": refreshed}


def fields(item_type, payload, old, db):
    required = ["name", "category_id", "quantity", "date_kind", "production_or_purchase_date", "package_expiry"]
    if item_type == "MEDICINE":
        required.append("display_unit")
    validate_required(payload, required)
    values = {k: payload[k] for k in required}
    values["name"] = validate_text(values["name"], "name", 1, 60)
    category = validate_nonneg_int(values["category_id"], "category_id", 2**63-1, 1)
    if not db.execute("SELECT 1 FROM category_rule WHERE category_id=? AND item_type=?", (category, item_type)).fetchone():
        invalid("category_id", "请选择当前物品类型的分类")
    validate_nonneg_int(values["quantity"], "quantity")
    validate_enum(values["date_kind"], DateKind, "date_kind")
    validate_date_order(values["production_or_purchase_date"], values["package_expiry"], "production_or_purchase_date", "package_expiry")
    if old.get("opened_date"):
        validate_date_order(values["production_or_purchase_date"], old["opened_date"], "production_or_purchase_date", "opened_date")
    texts = {"storage_location": 30, "storage_condition": 120}
    if item_type == "MEDICINE":
        texts.update(batch_no=40, dosage_form=30)
        values["display_unit"] = validate_text(values["display_unit"], "display_unit", 1, 10)
        if old and values["display_unit"] != old["display_unit"]:
            invalid("display_unit", "批次建档后不能更改单位")
        values["min_stock"] = validate_nonneg_int(payload.get("min_stock", old.get("min_stock", 0)), "min_stock")
    else:
        values["display_unit"] = "份"
    for key, maximum in texts.items():
        values[key] = validate_text(payload.get(key, old.get(key, "")), key, maximum=maximum)
    values["item_type"] = item_type
    values["stock_status"] = "ARCHIVED" if not values["quantity"] else (
        "STOPPED" if old.get("stock_status") == "STOPPED" else "ACTIVE")
    values["effective_expiry"] = effective_expiry(old | values)
    return values


def changes(old, new):
    return {k: {"before": old.get(k), "after": v} for k, v in new.items() if old.get(k) != v}


def save_item(item_type, payload, item_id=None):
    day = today()
    with transaction() as db:
        old = repo.get_batch(item_id, item_type, db) if item_id is not None else {}
        values = fields(item_type, payload, old, db)
        item_id = repo.save_batch(db, values, item_id)
        event_id = repo.add_event(db, item_id, "EDIT" if old else "IN",
                                  0 if old else values["quantity"], day,
                                  changes=changes(old, values) if old else None)
        batch = detail(item_type, item_id, day, False)
    return saved(batch, event_id, day)


def open_item(item_type, item_id, payload):
    day = today()
    with transaction() as db:
        batch = repo.get_batch(item_id, item_type, db)
        if not batch["quantity"]:
            raise ApiError("STATE_CONFLICT", "批次已归档", 409)
        opened = payload.get("opened_date")
        validate_date_order(batch["production_or_purchase_date"], opened, "production_or_purchase_date", "opened_date")
        if opened > day:
            invalid("opened_date", "开封日期不能晚于计算日期", "DATE_ORDER_ERROR")
        rule = "LIMITED" if item_type == "FOOD" else validate_enum(payload.get("opened_rule"), OpenedRule, "opened_rule")
        days = validate_nonneg_int(payload.get("opened_days"), "opened_days", 3650, 1) if rule == "LIMITED" else None
        if rule != "LIMITED" and payload.get("opened_days") is not None:
            invalid("opened_days", "仅在有明确期限时填写天数")
        values = {"opened_date": opened, "opened_days": days, "opened_rule": rule}
        values["effective_expiry"] = effective_expiry(batch | values)
        repo.save_batch(db, values, item_id)
        event_id = repo.add_event(db, item_id, "OPEN", 0, opened, changes=changes(batch, values))
        batch = detail(item_type, item_id, day, False)
    return saved(batch, event_id, day)


def record_action(db, item_type, item_id, payload, day):
    """调用方持有写事务，返回事件编号，供计划项原子关联。"""
    if not db.in_transaction:
        raise RuntimeError("库存处理需要已开启的事务")
    batch = repo.get_batch(item_id, item_type, db)
    allowed = ("CONSUME", "DISCARD") if item_type == "FOOD" else ("TAKE", "STOP", "DISCARD")
    action = validate_enum(payload.get("action"), allowed, "action")
    occurred = payload.get("occurred_date")
    validate_date(occurred, "occurred_date")
    if occurred > day:
        invalid("occurred_date", "发生日期不能晚于计算日期", "DATE_ORDER_ERROR")
    if not batch["quantity"]:
        raise ApiError("STATE_CONFLICT", "批次已归档", 409)
    status = batch["stock_status"]
    reason = validate_text(payload.get("reason", ""), "reason", int(action in ("DISCARD", "STOP")), 120)
    if action == "TAKE":
        expiry = effective_expiry(batch)
        if status != "ACTIVE" or expiry is None or expiry < day:
            raise ApiError("STATE_CONFLICT", "当前状态、有效期或开封规则不允许领用", 409)
    if action == "STOP":
        if status == "STOPPED":
            raise ApiError("STATE_CONFLICT", "该药品已经停用", 409)
        if "quantity" in payload:
            invalid("quantity", "停用无需填写数量")
        quantity, status = 0, "STOPPED"
    else:
        quantity = validate_nonneg_int(payload.get("quantity"), "quantity", minimum=1)
        if quantity > batch["quantity"]:
            raise ApiError("QUANTITY_EXCEEDED", f"当前仅余 {batch['quantity']} {batch['display_unit']}", 409, "quantity")
    remaining = batch["quantity"] - quantity
    values = {"quantity": remaining, "stock_status": status if remaining else "ARCHIVED"}
    repo.save_batch(db, values, item_id)
    return repo.add_event(db, item_id, action, quantity, occurred, reason, changes(batch, values))


def process_item(item_type, item_id, payload):
    day = today()
    with transaction() as db:
        event_id = record_action(db, item_type, item_id, payload, day)
        batch = detail(item_type, item_id, day, False)
    return saved(batch, event_id, day)


def list_categories(filters):
    kind = filters.get("item_type") or None
    if kind:
        validate_enum(kind, ItemType, "item_type")
    return repo.get_categories(kind)
