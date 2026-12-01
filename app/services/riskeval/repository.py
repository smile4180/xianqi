"""综合风险评估的数据访问层。"""
import json

from app.commonbase.db import get_db


def current_config(item_type, connection=None):
    db = connection or get_db()
    row = db.execute(
        "SELECT * FROM risk_config WHERE item_type=? AND is_current=1", (item_type,)
    ).fetchone()
    return _config(row) if row else None


def config_versions(item_type, connection=None):
    db = connection or get_db()
    return [_config(row) for row in db.execute(
        "SELECT * FROM risk_config WHERE item_type=? ORDER BY config_id DESC", (item_type,)
    )]


def config_version(item_type, model_version):
    row = get_db().execute("SELECT * FROM risk_config WHERE item_type=? AND model_version=?",
                           (item_type, model_version)).fetchone()
    return _config(row) if row else None


def _config(row):
    value = dict(row)
    value["risk_weights"] = json.loads(value["risk_weights"])
    value["level_thresholds"] = json.loads(value["level_thresholds"])
    value["is_current"] = bool(value["is_current"])
    return value


def next_version(item_type, connection):
    prefix = f"{item_type}-v"
    rows = connection.execute("SELECT model_version FROM risk_config WHERE item_type=?", (item_type,))
    versions = (row[0][len(prefix):] for row in rows if row[0].startswith(prefix))
    latest = max((int(number) for number in versions if number.isascii() and number.isdecimal()), default=0)
    return f"{prefix}{latest + 1}"


def insert_config(connection, config):
    connection.execute("UPDATE risk_config SET is_current=0 WHERE item_type=?", (config["item_type"],))
    cursor = connection.execute("""INSERT INTO risk_config
        (item_type,risk_weights,time_window,food_quantity_base,level_thresholds,model_version,is_current)
        VALUES (?,?,?,?,?,?,1)""", (
        config["item_type"], json.dumps(config["risk_weights"]), config["time_window"],
        config["food_quantity_base"], json.dumps(config["level_thresholds"]), config["model_version"],
    ))
    return cursor.lastrowid


def batches(item_ids=None, connection=None):
    db = connection or get_db()
    where = ""
    params = []
    if item_ids is not None:
        item_ids = [item_id for item_id in item_ids if 1 <= item_id <= 2**63 - 1]
        if not item_ids:
            return []
        marks = ",".join("?" for _ in item_ids)
        where = f"WHERE b.item_id IN ({marks})"
        params.extend(item_ids)
    return [dict(row) for row in db.execute("""SELECT b.*, c.category_name
        FROM item_batch b JOIN category_rule c USING(category_id)
        """ + where + " ORDER BY b.item_id", params)]


def oldest_reminder_dates(item_ids=None, connection=None):
    """冻结本轮评分前的有效物品提醒，不在每个批次循环中逐笔读库。"""
    db = connection or get_db()
    sql = """SELECT source_id, min(triggered_date) AS oldest FROM reminder
             WHERE source_kind='ITEM' AND status!='RESOLVED'"""
    params = []
    if item_ids is not None:
        params = [item_id for item_id in item_ids if 1 <= item_id <= 2**63 - 1]
        if not params:
            return {}
        sql += " AND source_id IN (" + ",".join("?" for _ in params) + ")"
    return {row["source_id"]: row["oldest"] for row in db.execute(sql + " GROUP BY source_id", params)}


def upsert_snapshot(connection, snapshot):
    connection.execute("""INSERT INTO risk_snapshot
        (item_id,model_version,calculation_date,calculated_at,days_left,input_snapshot,
         factors,contributions,score,level,data_state,confidence)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(item_id) DO UPDATE SET
          model_version=excluded.model_version, calculation_date=excluded.calculation_date,
          calculated_at=excluded.calculated_at, days_left=excluded.days_left,
          input_snapshot=excluded.input_snapshot, factors=excluded.factors,
          contributions=excluded.contributions, score=excluded.score, level=excluded.level,
          data_state=excluded.data_state, confidence=excluded.confidence""", (
        snapshot["item_id"], snapshot["model_version"], snapshot["calculation_date"],
        snapshot["calculated_at"], snapshot["days_left"],
        json.dumps(snapshot["input_snapshot"] | {"config": snapshot["config"]}, ensure_ascii=False),
        json.dumps(snapshot["factors"], ensure_ascii=False) if snapshot["factors"] is not None else None,
        json.dumps(snapshot["contributions"], ensure_ascii=False) if snapshot["contributions"] is not None else None,
        snapshot["score"], snapshot["level"], snapshot["data_state"], snapshot["confidence"],
    ))


def delete_snapshots(connection, item_ids):
    if not item_ids:
        return
    marks = ",".join("?" for _ in item_ids)
    connection.execute(f"DELETE FROM risk_snapshot WHERE item_id IN ({marks})", tuple(item_ids))


def snapshot(item_id, connection=None):
    if not 1 <= item_id <= 2**63 - 1:
        return None
    db = connection or get_db()
    row = db.execute(_snapshot_sql() + " WHERE s.item_id=?", (item_id,)).fetchone()
    return _snapshot(row) if row else None


def snapshots(filters, connection=None):
    db = connection or get_db()
    where = []
    params = []
    for key in ("item_type", "level", "storage_location"):
        if filters.get(key):
            where.append(f"b.{key}=?" if key != "level" else "s.level=?")
            params.append(filters[key])
    if filters.get("name"):
        where.append("instr(lower(b.name), lower(?)) > 0")
        params.append(filters["name"])
    sql = _snapshot_sql()
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += """ ORDER BY CASE s.data_state WHEN 'EXPIRED' THEN 0 WHEN 'INFO_REQUIRED' THEN 1 ELSE 2 END,
        b.item_type, CASE s.level WHEN '紧急' THEN 0 WHEN '预警' THEN 1 WHEN '关注' THEN 2 ELSE 3 END,
        s.score DESC, coalesce(b.effective_expiry,b.package_expiry), b.item_id"""
    return [_snapshot(row) for row in db.execute(sql, params)]


def _snapshot_sql():
    return """SELECT s.*, b.item_type,b.name,b.category_id,b.quantity,b.display_unit,
        b.storage_location,b.storage_condition,b.package_expiry,b.opened_date,b.opened_days,
        b.opened_rule,b.effective_expiry,b.min_stock,b.stock_status,c.category_name
        FROM risk_snapshot s JOIN item_batch b USING(item_id)
        JOIN category_rule c USING(category_id)"""


def _snapshot(row):
    value = dict(row)
    for key in ("input_snapshot", "factors", "contributions"):
        value[key] = json.loads(value[key]) if value[key] is not None else None
    value["config"] = value["input_snapshot"].pop("config", None)
    # 只读协作接口可在库存已变更、尚未刷新时调用，返回的资料必须对应本次评分。
    for field, original in value["input_snapshot"].items():
        if field in value:
            value[field] = original
    return present_snapshot(value)


def present_snapshot(value):
    inputs = value["input_snapshot"]
    config = value.get("config") or {}
    value["status_score"] = 100 if value["data_state"] == "EXPIRED" else None
    value["explanation"] = explanation(value["contributions"], inputs, config, value["days_left"])
    if value["factors"] is not None:
        value["factors"] = {name: round(factor, 4) for name, factor in value["factors"].items()}
    if value["contributions"] is not None:
        value["contributions"] = {name: round(part, 2) for name, part in value["contributions"].items()}
    return value


def explanation(contributions, inputs, config, days_left):
    if not contributions:
        return []
    labels = {"T": "期限接近", "O": "已经开封", "Q": "数量风险", "S": "储存信息缺失", "H": "历史提醒持续"}
    order = {name: index for index, name in enumerate(("T", "O", "Q", "S", "H"))}
    ranked = sorted(((key, value) for key, value in contributions.items() if value > 0),
                    key=lambda pair: (-pair[1], order[pair[0]]))[:2]
    evidence = {
        "T": f"剩余 {days_left} 天，时间窗口 {config.get('time_window', '未知')} 天",
        "O": f"开封日期 {inputs.get('opened_date')}",
        "S": "储存说明未填写",
    }
    if inputs.get("item_type") == "FOOD":
        evidence["Q"] = f"余量 {inputs.get('quantity')} 份，数量基准 {config.get('food_quantity_base', '未知')} 份"
    else:
        unit = inputs.get("display_unit", "")
        evidence["Q"] = f"余量 {inputs.get('quantity')} {unit}，最低库存 {inputs.get('min_stock')} {unit}"
    if inputs.get("history_days") is not None:
        evidence["H"] = f"最早有效提醒触发于 {inputs.get('oldest_triggered_date')}，已持续 {inputs['history_days']} 天"
    return [{"factor": key, "label": labels[key], "contribution": round(value, 2), "evidence": evidence.get(key)}
            for key, value in ranked]
