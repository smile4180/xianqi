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


def batches(connection, calculation_date, item_ids=None):
    sql = """SELECT b.*, s.data_state,s.days_left,s.score FROM item_batch b
        LEFT JOIN risk_snapshot s ON s.item_id=b.item_id AND s.calculation_date=?"""
    params = [calculation_date]
    if item_ids is not None:
        sql += " WHERE b.item_id IN (" + ",".join("?" for _ in item_ids) + ")"
        params.extend(item_ids)
    return [dict(row) for row in connection.execute(sql, params)]


def pending_entries(connection, calculation_date):
    return [dict(row) for row in connection.execute("""SELECT e.*,b.name,b.item_type
        FROM plan_entry e JOIN daily_plan p USING(plan_id) JOIN item_batch b USING(item_id)
        WHERE p.is_current=1 AND b.item_type='FOOD' AND e.entry_status='PENDING'
          AND e.plan_date<=? ORDER BY e.entry_id""", (calculation_date,))]


def source_records(connection, source_kind, ids=None):
    sql = "SELECT * FROM reminder WHERE source_kind=?"
    params = [source_kind]
    if ids is not None:
        sql += " AND source_id IN (" + ",".join("?" for _ in ids) + ")"
        params.extend(ids)
    return [dict(row) for row in connection.execute(sql, params)]


def get(reminder_id, connection=None):
    db = connection or get_db()
    if not 1 <= reminder_id <= 2**63-1:
        return None
    row = db.execute("SELECT * FROM reminder WHERE reminder_id=?", (reminder_id,)).fetchone()
    return dict(row) if row else None


def source_batch(connection, reminder):
    if reminder["source_kind"] == "ENTRY":
        sql = "SELECT b.* FROM item_batch b JOIN plan_entry e USING(item_id) WHERE e.entry_id=?"
    else:
        sql = "SELECT * FROM item_batch WHERE item_id=?"
    row = connection.execute(sql, (reminder["source_id"],)).fetchone()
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
    item_type = "CASE r.source_kind WHEN 'ENTRY' THEN 'FOOD' ELSE b.item_type END"
    if filters.get("item_type"):
        where.append(item_type + "=?")
        params.append(filters["item_type"])
    if filters.get("reminder_type"):
        where.append("r.reminder_type=?")
        params.append(filters["reminder_type"])
    sql = f"""SELECT r.*, {item_type} item_type,
        coalesce(b.name,pb.name) item_name, pe.plan_id, b.package_expiry,
        coalesce(b.item_id,pe.item_id) item_id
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
        target = {"item_id": row.pop("item_id"), "item_type": row["item_type"]}
        plan_id = row.pop("plan_id")
        package_expiry = row.pop("package_expiry")
        if row["source_kind"] == "ENTRY":
            row["target"] = (target | {"page": "plan", "entry_id": row["source_id"], "plan_id": plan_id}
                             if plan_id is not None and row["status"] != "RESOLVED" else None)
        elif row["reminder_type"] == "INFO" and row["status"] != "RESOLVED" and target["item_id"] is not None:
            missing_open_period = (row["item_type"] == "MEDICINE" and row["due_date"] is None
                                   and package_expiry >= calculation_date)
            row["target"] = target | {"page": "itemForm", "mode": "OPEN" if missing_open_period else "edit"}
        else:
            row["target"] = target | {"page": "itemDetail"} if target["item_id"] is not None else None
    return rows


def visible_counts(connection=None):
    db = connection or get_db()
    return dict(db.execute("""SELECT reminder_type, count(*) FROM reminder
        WHERE status IN ('UNREAD','READ') GROUP BY reminder_type"""))


def unread_count(connection=None):
    db = connection or get_db()
    return db.execute("SELECT count(*) FROM reminder WHERE status='UNREAD'").fetchone()[0]
