"""提醒中心的数据访问层。"""
from app.commonbase.db import get_db


DEFAULT_PREFERENCES = {
    "food_lead_days": 3,
    "medicine_lead_days": 30,
    "low_stock_enabled": True,
    "plan_enabled": True,
}


def preferences(connection=None):
    db = connection or get_db()
    row = db.execute("SELECT * FROM reminder_preference WHERE preference_id=1").fetchone()
    if not row:
        return dict(DEFAULT_PREFERENCES)
    value = dict(row)
    value.pop("preference_id", None)
    value["low_stock_enabled"] = bool(value["low_stock_enabled"])
    value["plan_enabled"] = bool(value["plan_enabled"])
    return value


def save_preferences(connection, values):
    connection.execute("""INSERT INTO reminder_preference
        (preference_id,food_lead_days,medicine_lead_days,low_stock_enabled,plan_enabled)
        VALUES (1,?,?,?,?) ON CONFLICT(preference_id) DO UPDATE SET
        food_lead_days=excluded.food_lead_days, medicine_lead_days=excluded.medicine_lead_days,
        low_stock_enabled=excluded.low_stock_enabled, plan_enabled=excluded.plan_enabled""",
        (values["food_lead_days"], values["medicine_lead_days"],
         int(values["low_stock_enabled"]), int(values["plan_enabled"])))


def batches(connection=None):
    db = connection or get_db()
    return [dict(row) for row in db.execute("""SELECT b.*, s.data_state,s.days_left,s.score,s.level
        FROM item_batch b LEFT JOIN risk_snapshot s USING(item_id) ORDER BY b.item_id""")]


def pending_entries(connection=None):
    db = connection or get_db()
    return [dict(row) for row in db.execute("""SELECT e.*,b.name,b.item_type
        FROM plan_entry e JOIN daily_plan p USING(plan_id) JOIN item_batch b USING(item_id)
        WHERE p.is_current=1 AND e.entry_status='PENDING' ORDER BY e.entry_id""")]


def all_records(connection=None):
    db = connection or get_db()
    return [dict(row) for row in db.execute("SELECT * FROM reminder ORDER BY reminder_id")]


def record(source_kind, source_id, reminder_type, connection=None):
    db = connection or get_db()
    row = db.execute("""SELECT * FROM reminder
        WHERE source_kind=? AND source_id=? AND reminder_type=?""",
        (source_kind, source_id, reminder_type)).fetchone()
    return dict(row) if row else None


def get(reminder_id, connection=None):
    db = connection or get_db()
    row = db.execute("SELECT * FROM reminder WHERE reminder_id=?", (reminder_id,)).fetchone()
    return dict(row) if row else None


def insert(connection, value):
    cursor = connection.execute("""INSERT INTO reminder
        (source_kind,source_id,reminder_type,status,triggered_at,due_date,message,triggered_date)
        VALUES (?,?,?,'UNREAD',?,?,?,?)""", (
        value["source_kind"], value["source_id"], value["reminder_type"], value["triggered_at"],
        value.get("due_date"), value["message"], value["triggered_date"],
    ))
    return cursor.lastrowid


def update(connection, reminder_id, values):
    assignments = ",".join(f"{key}=?" for key in values)
    connection.execute(f"UPDATE reminder SET {assignments} WHERE reminder_id=?",
                       (*values.values(), reminder_id))


def list_records(filters, calculation_date, connection=None):
    db = connection or get_db()
    where = []
    params = []
    selected = filters.get("filter", "ALL")
    if selected == "ALL":
        where.append("r.status!='RESOLVED'")
        where.append("(r.status!='SNOOZED' OR r.snooze_until<=?)")
        params.append(calculation_date)
    else:
        where.append("r.status=?")
        params.append(selected)
    if filters.get("item_type"):
        where.append("coalesce(b.item_type,pb.item_type)=?")
        params.append(filters["item_type"])
    if filters.get("reminder_type"):
        where.append("r.reminder_type=?")
        params.append(filters["reminder_type"])
    sql = """SELECT r.*, coalesce(b.item_type,pb.item_type) item_type,
        coalesce(b.name,pb.name) item_name,
        CASE r.source_kind WHEN 'ITEM' THEN 'itemDetail' ELSE 'plan' END target_page,
        CASE r.source_kind WHEN 'ITEM' THEN r.source_id ELSE pe.item_id END target_id
        FROM reminder r
        LEFT JOIN item_batch b ON r.source_kind='ITEM' AND b.item_id=r.source_id
        LEFT JOIN plan_entry pe ON r.source_kind='ENTRY' AND pe.entry_id=r.source_id
        LEFT JOIN item_batch pb ON pb.item_id=pe.item_id"""
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += """ ORDER BY CASE r.reminder_type WHEN 'EXPIRED' THEN 0 WHEN 'INFO' THEN 1 ELSE 2 END,
        r.due_date IS NULL,r.due_date,r.triggered_at,r.reminder_id"""
    rows = [dict(row) for row in db.execute(sql, params)]
    for row in rows:
        row["target"] = {"page": row.pop("target_page"), "item_id": row.pop("target_id"),
                         "item_type": row.get("item_type")}
    return rows


def unread_count(connection=None):
    db = connection or get_db()
    return db.execute("SELECT count(*) FROM reminder WHERE status='UNREAD'").fetchone()[0]
