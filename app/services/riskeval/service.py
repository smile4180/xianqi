"""综合风险评估的用例与可复核评分规则。"""
import math
from datetime import date

from app.commonbase.clock import now, today
from app.commonbase.constants import ItemType, RiskLevel
from app.commonbase.db import transaction
from app.commonbase.errors import ApiError
from app.commonbase.validation import invalid, validate_enum, validate_nonneg_int, validate_required
from app.services.riskeval import repository as repo

FACTOR_NAMES = ("T", "O", "Q", "S", "H")
DEFAULTS = {
    "FOOD": {"risk_weights": [50, 15, 20, 10, 5], "time_window": 7,
             "food_quantity_base": 5, "level_thresholds": [25, 50, 75]},
    "MEDICINE": {"risk_weights": [55, 10, 15, 15, 5], "time_window": 30,
                 "food_quantity_base": None, "level_thresholds": [25, 50, 75]},
}


def default_config(item_type):
    return {"config_id": None, "item_type": item_type, **DEFAULTS[item_type],
            "model_version": f"{item_type}-default", "is_current": True}


def active_config(item_type, connection=None):
    return repo.current_config(item_type, connection) or default_config(item_type)


def refresh_all():
    day = today()
    from app.routes.refresh import refresh_derived
    return refresh_derived(None, calculation_date=day)


def refresh_item(item_id):
    day = today()
    if not repo.batches([item_id]):
        raise ApiError("NOT_FOUND", "找不到这个批次", 404)
    from app.routes.refresh import refresh_derived
    result = refresh_derived([item_id], calculation_date=day)
    return result | {"skipped": repo.snapshot(item_id) is None}


def refresh_risk(item_ids, calculation_date, connection):
    batches = repo.batches(item_ids, connection)
    if item_ids and not batches:
        raise ApiError("NOT_FOUND", "找不到这个批次", 404)
    configs = {kind: active_config(kind, connection) for kind in ItemType}
    refreshed = []
    skipped = []
    for batch in batches:
        if batch["stock_status"] != "ACTIVE" or batch["quantity"] <= 0:
            skipped.append(batch["item_id"])
            continue
        snapshot = calculate(batch, configs[batch["item_type"]], calculation_date,
                             repo.unresolved_item_reminders(batch["item_id"], connection))
        repo.upsert_snapshot(connection, snapshot)
        refreshed.append(_public_result(snapshot))
    repo.delete_snapshots(connection, skipped)
    return refreshed


def effective_expiry(batch):
    package = date.fromisoformat(batch["package_expiry"])
    if not batch.get("opened_date") or (batch["item_type"] == "MEDICINE" and batch["opened_rule"] == "NONE"):
        return package
    if batch["item_type"] == "MEDICINE" and batch["opened_rule"] == "UNKNOWN":
        return None
    if batch.get("opened_days") is None:
        return None
    opened = date.fromisoformat(batch["opened_date"])
    return date.fromordinal(min(package.toordinal(), opened.toordinal() + batch["opened_days"]))


def calculate(batch, config, calculation_date, reminders=()):
    day = date.fromisoformat(calculation_date)
    expiry = effective_expiry(batch)
    package_expired = date.fromisoformat(batch["package_expiry"]) < day
    days_left = (expiry - day).days if expiry else None
    if package_expired or (days_left is not None and days_left < 0):
        state = "EXPIRED"
    elif batch["item_type"] == "MEDICINE" and batch.get("opened_date") and batch.get("opened_rule") == "UNKNOWN":
        state = "INFO_REQUIRED"
    else:
        state = "READY"
    confidence = completeness(batch)
    factors = contributions = None
    score = level = None
    if state == "READY":
        window = config["time_window"]
        t_factor = max(0.0, min(1.0, (window - days_left) / window))
        o_factor = 1.0 if batch.get("opened_date") else 0.0
        if batch["item_type"] == "FOOD":
            q_factor = min(batch["quantity"] / config["food_quantity_base"], 1.0)
        elif batch["min_stock"] > 0:
            q_factor = max(0.0, (batch["min_stock"] - batch["quantity"]) / batch["min_stock"])
        else:
            q_factor = 0.0
        s_factor = 0.0 if batch.get("storage_condition", "").strip() else 1.0
        relevant = [r for r in reminders if r["source_kind"] == "ITEM"]
        history_days = max(0, (day - date.fromisoformat(relevant[0]["triggered_date"])).days) if relevant else 0
        h_factor = min(history_days / 7, 1.0)
        values = (t_factor, o_factor, q_factor, s_factor, h_factor)
        factors = {name: round(value, 4) for name, value in zip(FACTOR_NAMES, values)}
        exact = [value * weight for value, weight in zip(values, config["risk_weights"])]
        contributions = {name: round(value, 2) for name, value in zip(FACTOR_NAMES, exact)}
        score = math.floor(sum(exact) + 0.5)
        level = risk_level(score, config["level_thresholds"])
    inputs = {key: batch.get(key) for key in (
        "item_id", "item_type", "name", "category_id", "category_name", "quantity", "display_unit",
        "package_expiry", "opened_date", "opened_days", "opened_rule", "effective_expiry",
        "storage_location", "storage_condition", "min_stock", "stock_status",
    )}
    inputs["effective_expiry"] = expiry.isoformat() if expiry else None
    return {"item_id": batch["item_id"], "model_version": config["model_version"],
            "calculation_date": calculation_date, "calculated_at": now(), "days_left": days_left,
            "input_snapshot": inputs, "factors": factors, "contributions": contributions,
            "score": score, "level": level, "data_state": state, "confidence": confidence}


def completeness(batch):
    values = [batch.get("name"), batch.get("category_id"), batch.get("quantity"),
              batch.get("package_expiry"), batch.get("storage_location"), batch.get("storage_condition")]
    filled = sum(value is not None and (not isinstance(value, str) or bool(value.strip())) for value in values)
    total = len(values)
    if batch.get("opened_date"):
        total += 2
        filled += 1  # opened_date
        if batch["item_type"] == "FOOD":
            filled += int(batch.get("opened_days") is not None)
        else:
            known = batch.get("opened_rule") in ("LIMITED", "NONE")
            filled += int(known)
            if batch.get("opened_rule") == "LIMITED":
                total += 1
                filled += int(batch.get("opened_days") is not None)
    return round(filled * 100 / total, 2)


def risk_level(score, thresholds):
    if score >= thresholds[2]:
        return RiskLevel.URGENT
    if score >= thresholds[1]:
        return RiskLevel.WARNING
    if score >= thresholds[0]:
        return RiskLevel.ATTENTION
    return RiskLevel.NORMAL


def list_snapshots(filters):
    filters = {key: value for key, value in filters.items() if value != ""}
    if filters.get("item_type"):
        validate_enum(filters["item_type"], ItemType, "item_type")
    if filters.get("level"):
        validate_enum(filters["level"], RiskLevel, "level")
    refresh_all()
    return repo.snapshots(filters)


def get_snapshot(item_id):
    refresh_item(item_id)
    result = repo.snapshot(item_id)
    if result is None:
        raise ApiError("STATE_CONFLICT", "该批次当前状态不参与风险评分", 409)
    result["config"] = active_config(result["item_type"])
    return result


def get_config(filters):
    item_type = filters.get("item_type")
    validate_enum(item_type, ItemType, "item_type")
    current = active_config(item_type)
    return {"current": current, "versions": repo.config_versions(item_type)}


def validated_config(payload):
    validate_required(payload, ["item_type", "risk_weights", "time_window", "level_thresholds"])
    item_type = validate_enum(payload["item_type"], ItemType, "item_type")
    weights = payload["risk_weights"]
    if not isinstance(weights, list) or len(weights) != 5:
        invalid("risk_weights", "请按 T/O/Q/S/H 顺序填写五个权重")
    weights = [validate_nonneg_int(value, "risk_weights", 100) for value in weights]
    if sum(weights) != 100:
        invalid("risk_weights", "五个权重合计必须为 100")
    window = validate_nonneg_int(payload["time_window"], "time_window", 3650, 1)
    thresholds = payload["level_thresholds"]
    if (not isinstance(thresholds, list) or len(thresholds) != 3
            or any(type(value) is not int for value in thresholds)
            or not 1 <= thresholds[0] < thresholds[1] < thresholds[2] <= 99):
        invalid("level_thresholds", "请填写三个 1—99 且严格递增的整数")
    base = payload.get("food_quantity_base")
    if item_type == "FOOD":
        base = validate_nonneg_int(base, "food_quantity_base", 9999, 1)
    elif base is not None:
        invalid("food_quantity_base", "药品风险参数不使用食品数量基准")
    return {"item_type": item_type, "risk_weights": weights, "time_window": window,
            "food_quantity_base": base, "level_thresholds": thresholds}


def save_config(payload):
    config = validated_config(payload)
    with transaction() as connection:
        config["model_version"] = repo.next_version(config["item_type"], connection)
        config_id = repo.insert_config(connection, config)
    return active_config(config["item_type"]) | {"config_id": config_id}


def preview_config(payload):
    validate_required(payload, ["item_id"])
    item_id = validate_nonneg_int(payload["item_id"], "item_id", 2**63 - 1, 1)
    config = validated_config(payload)
    rows = repo.batches([item_id])
    if not rows:
        raise ApiError("NOT_FOUND", "找不到这个批次", 404)
    batch = rows[0]
    if batch["item_type"] != config["item_type"]:
        invalid("item_type", "参数类型与批次类型不一致")
    if batch["stock_status"] != "ACTIVE" or batch["quantity"] <= 0:
        raise ApiError("STATE_CONFLICT", "该批次当前状态不参与风险评分", 409)
    day = today()
    reminders = repo.unresolved_item_reminders(item_id)
    current = calculate(batch, active_config(batch["item_type"]), day, reminders)
    proposed = calculate(batch, config | {"model_version": "preview"}, day, reminders)
    return {"item_id": item_id, "calculation_date": day,
            "current": _public_result(current), "proposed": _public_result(proposed)}


def _public_result(snapshot):
    return {key: snapshot[key] for key in (
        "item_id", "model_version", "calculation_date", "days_left", "factors",
        "contributions", "score", "level", "data_state", "confidence",
    )}
