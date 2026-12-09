"""食品、药品共享的批次与库存事件表。写调用使用业务层持有的事务。"""
import json

from app.commonbase.clock import now
from app.commonbase.db import execute, get_db
from app.commonbase.errors import ApiError


def get_batch(item_id, item_type=None, connection=None):
    db = connection or get_db()
    if not 1 <= item_id <= 2**63 - 1:
        raise ApiError("NOT_FOUND", "找不到这个批次", 404)
    row = db.execute("SELECT * FROM item_batch WHERE item_id=?", (item_id,)).fetchone()
    if row is None or (item_type and row["item_type"] != item_type):
        raise ApiError("NOT_FOUND", "找不到这个批次", 404)
    return dict(row)


def save_batch(connection, values, item_id=None):
    # 列名仅来自服务层显式构造的字段字典。
    if item_id is None:
        marks = ", ".join("?" for _ in values)
        sql = f"INSERT INTO item_batch ({', '.join(values)}) VALUES ({marks})"
        return execute(sql, tuple(values.values()), connection=connection).lastrowid
    assignments = ", ".join(f"{key}=?" for key in values)
    execute(f"UPDATE item_batch SET {assignments} WHERE item_id=?",
            (*values.values(), item_id), connection=connection)
    return item_id


def add_event(connection, item_id, kind, quantity, day, reason="", changes=None):
    return execute("""INSERT INTO inventory_event
        (item_id,event_type,quantity,occurred_date,created_at,reason,change_detail)
        VALUES (?,?,?,?,?,?,?)""",
        (item_id, kind, quantity, day, now(), reason, json.dumps(changes or {}, ensure_ascii=False)),
        connection=connection).lastrowid


def get_events(item_id):
    get_batch(item_id)
    rows = get_db().execute("""SELECT * FROM inventory_event WHERE item_id=?
        ORDER BY created_at DESC, event_id DESC""", (item_id,))
    return [dict(row) | {"change_detail": json.loads(row["change_detail"])} for row in rows]


def level_for_saved_event(item_id, event_id, day):
    return get_db().execute("""SELECT s.level, s.score FROM item_batch b
        LEFT JOIN risk_snapshot s ON s.item_id=b.item_id AND s.calculation_date=?
        WHERE b.item_id=? AND
        (SELECT MAX(event_id) FROM inventory_event WHERE item_id=b.item_id)=?""",
        (day, item_id, event_id)).fetchone()


def select_batches(item_type, calculation_date, filters):
    where = ["b.item_type=?"]
    params = [calculation_date, item_type]
    for key in ("category_id", "storage_location", "dosage_form", "stock_status"):
        if filters.get(key):
            where.append(f"b.{key}=?")
            params.append(filters[key])
    if filters.get("name"):
        where.append("instr(lower(b.name), lower(?)) > 0")
        params.append(filters["name"])
    if "opened" in filters:
        where.append("(b.opened_date IS NOT NULL)=?")
        params.append(filters["opened"])
    if "item_id" in filters:
        where.append("b.item_id=?")
        params.append(filters["item_id"])
    sql = """SELECT b.*, c.category_name, c.default_opened_days, c.storage_hint, s.level,
      CASE WHEN b.item_type='FOOD' THEN coalesce(p.food_lead_days,3)
           ELSE coalesce(p.medicine_lead_days,30) END AS lead_days,
      EXISTS(SELECT 1 FROM plan_entry e JOIN daily_plan d USING(plan_id)
             WHERE d.is_current=1 AND e.entry_status='PENDING' AND e.item_id=b.item_id) AS has_pending_plan
      FROM item_batch b JOIN category_rule c USING(category_id)
      LEFT JOIN risk_snapshot s ON s.item_id=b.item_id AND s.calculation_date=?
      LEFT JOIN reminder_preference p ON p.preference_id=1
      WHERE """ + " AND ".join(where) + " ORDER BY b.item_id DESC"
    return [dict(row) for row in get_db().execute(sql, params)]


def get_categories(item_type=None):
    sql = "SELECT * FROM category_rule"
    rows = get_db().execute(sql + (" WHERE item_type=?" if item_type else "")
                            + " ORDER BY category_id", (item_type,) if item_type else ())
    return [dict(row) for row in rows]
