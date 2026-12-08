"""七日计划与统计的数据访问。

读写约定与 CSCI-1/2 相同：查询直接使用请求级连接；写函数必须传入调用方
`transaction()` 持有的连接，内部不提交、不另开事务。列名只来自服务层显式构造的字典。
"""
import json

from app.commonbase.db import execute, get_db

PLAN_COLUMNS = ("start_date", "end_date", "daily_capacity", "potential_waste", "is_current",
                "selection_scope", "unassigned_details", "generated_date")

# 候选批次：食品、在库、有余量。有效截止日是派生值（包装期与开封期取小），SQL 无法可靠复算，
# 因此窗口与排序在服务层用 stock.effective_expiry 判定，与库存页保持同一口径。
CANDIDATE_SQL = """SELECT b.item_id, b.name, b.quantity, b.display_unit, b.category_id,
      b.storage_location, b.package_expiry, b.opened_date, b.opened_days, b.opened_rule,
      b.stock_status, c.category_name, s.level, s.score
    FROM item_batch b JOIN category_rule c USING(category_id)
    LEFT JOIN risk_snapshot s ON s.item_id = b.item_id
    WHERE b.item_type = 'FOOD'"""

ENTRY_SQL = """SELECT e.entry_id, e.plan_id, e.item_id, e.plan_date, e.quantity, e.entry_status,
      e.event_id, e.reason, d.start_date, d.end_date, d.daily_capacity, d.is_current,
      b.name, b.display_unit, b.quantity AS stock_quantity, b.stock_status, b.package_expiry,
      b.opened_date, b.opened_days, b.opened_rule, b.storage_location, s.level, s.score
    FROM plan_entry e JOIN daily_plan d USING(plan_id) JOIN item_batch b USING(item_id)
    LEFT JOIN risk_snapshot s ON s.item_id = b.item_id"""


def plan_row(row):
    """把 daily_plan 行转成字典，并解析两个 JSON 列。"""
    if row is None:
        return None
    plan = dict(row)
    plan["selection_scope"] = json.loads(plan["selection_scope"] or "{}")
    plan["unassigned_details"] = json.loads(plan["unassigned_details"] or "[]")
    return plan


def current_plan(connection=None):
    db = connection if connection is not None else get_db()
    return plan_row(db.execute("SELECT * FROM daily_plan WHERE is_current = 1").fetchone())


def get_plan(plan_id, connection=None):
    db = connection if connection is not None else get_db()
    return plan_row(db.execute("SELECT * FROM daily_plan WHERE plan_id = ?", (plan_id,)).fetchone())


def get_entry(entry_id, connection=None):
    db = connection if connection is not None else get_db()
    row = db.execute(ENTRY_SQL + " WHERE e.entry_id = ?", (entry_id,)).fetchone()
    return dict(row) if row else None


def entries_of_plan(plan_id):
    rows = get_db().execute(ENTRY_SQL + " WHERE e.plan_id = ? ORDER BY e.plan_date, e.item_id",
                            (plan_id,)).fetchall()
    return [dict(row) for row in rows]


def candidates(scope=None):
    """食品候选批次；scope 只做便宜的 SQL 过滤，日期窗口在服务层判定。"""
    scope = scope or {}
    where, params = [], []
    if scope.get("category_id"):
        where.append("b.category_id = ?")
        params.append(scope["category_id"])
    if scope.get("storage_location"):
        where.append("b.storage_location = ?")
        params.append(scope["storage_location"])
    if scope.get("item_ids"):
        marks = ", ".join("?" for _ in scope["item_ids"])
        where.append(f"b.item_id IN ({marks})")
        params.extend(scope["item_ids"])
    sql = CANDIDATE_SQL + (" AND " + " AND ".join(where) if where else "") + " ORDER BY b.item_id"
    return [dict(row) for row in get_db().execute(sql, params)]


def candidates_by_ids(item_ids):
    """按批次编号取当前状态（重排用：余量与有效期都取现值，不用计划生成时的快照）。"""
    if not item_ids:
        return []
    marks = ", ".join("?" for _ in item_ids)
    rows = get_db().execute(f"{CANDIDATE_SQL} AND b.item_id IN ({marks}) ORDER BY b.item_id",
                            tuple(item_ids)).fetchall()
    return [dict(row) for row in rows]


def batches_of_type(item_type):
    """首页摘要按类型统计用：一次取全量，日期状态在服务层用 stock.date_fields 判定。"""
    rows = get_db().execute("""SELECT b.item_id, b.item_type, b.name, b.quantity, b.display_unit,
          b.stock_status, b.package_expiry, b.opened_date, b.opened_days, b.opened_rule
        FROM item_batch b WHERE b.item_type = ? ORDER BY b.item_id""", (item_type,)).fetchall()
    return [dict(row) for row in rows]


def day_load(plan_id, plan_date, exclude_entry_id=None):
    row = get_db().execute("""SELECT coalesce(SUM(quantity), 0) AS total FROM plan_entry
        WHERE plan_id = ? AND plan_date = ? AND (? IS NULL OR entry_id != ?)""",
        (plan_id, plan_date, exclude_entry_id, exclude_entry_id)).fetchone()
    return row["total"]


def pending_quantity(plan_id, item_id, exclude_entry_id=None):
    row = get_db().execute("""SELECT coalesce(SUM(quantity), 0) AS total FROM plan_entry
        WHERE plan_id = ? AND item_id = ? AND entry_status = 'PENDING'
          AND (? IS NULL OR entry_id != ?)""",
        (plan_id, item_id, exclude_entry_id, exclude_entry_id)).fetchone()
    return row["total"]


def row_exists(plan_id, item_id, plan_date, exclude_entry_id=None):
    """同批次同日只能有一行（表上是全表唯一约束，不限状态）。"""
    row = get_db().execute("""SELECT 1 FROM plan_entry WHERE plan_id = ? AND item_id = ?
        AND plan_date = ? AND (? IS NULL OR entry_id != ?) LIMIT 1""",
        (plan_id, item_id, plan_date, exclude_entry_id, exclude_entry_id)).fetchone()
    return row is not None


def plan_totals(plan_id):
    rows = get_db().execute("""SELECT entry_status, coalesce(SUM(quantity), 0) AS total,
          COUNT(*) AS rows_count FROM plan_entry WHERE plan_id = ? GROUP BY entry_status""",
        (plan_id,)).fetchall()
    return {row["entry_status"]: {"quantity": row["total"], "count": row["rows_count"]} for row in rows}


def insert_plan(connection, values):
    marks = ", ".join("?" for _ in PLAN_COLUMNS)
    return execute(f"INSERT INTO daily_plan ({', '.join(PLAN_COLUMNS)}) VALUES ({marks})",
                   tuple(values[name] for name in PLAN_COLUMNS), connection=connection).lastrowid


def insert_entries(connection, plan_id, assignments):
    created = []
    for assignment in assignments:
        created.append(execute("""INSERT INTO plan_entry (plan_id, item_id, plan_date, quantity)
            VALUES (?, ?, ?, ?)""",
            (plan_id, assignment["item_id"], assignment["plan_date"], assignment["quantity"]),
            connection=connection).lastrowid)
    return created


def update_plan_totals(connection, plan_id, unassigned_details, potential_waste):
    execute("UPDATE daily_plan SET unassigned_details = ?, potential_waste = ? WHERE plan_id = ?",
            (json.dumps(unassigned_details, ensure_ascii=False), potential_waste, plan_id),
            connection=connection)


def demote_plans(connection, keep_plan_id=None):
    """把除 keep 之外的当前计划降为历史；旧计划项保留，便于回溯“上周安排了什么”。"""
    if keep_plan_id is None:
        execute("UPDATE daily_plan SET is_current = 0 WHERE is_current = 1", connection=connection)
        return
    execute("UPDATE daily_plan SET is_current = 0 WHERE is_current = 1 AND plan_id != ?",
            (keep_plan_id,), connection=connection)


def delete_unfinished(connection, plan_id):
    """删除未完成项并返回编号；已完成为历史事实，重排不改动它。"""
    rows = execute("""SELECT entry_id FROM plan_entry WHERE plan_id = ?
        AND entry_status IN ('PENDING', 'SKIPPED')""", (plan_id,), connection=connection).fetchall()
    entry_ids = [row["entry_id"] for row in rows]
    if entry_ids:
        execute("DELETE FROM plan_entry WHERE plan_id = ? AND entry_status IN ('PENDING', 'SKIPPED')",
                (plan_id,), connection=connection)
    return entry_ids


def set_status(connection, entry_id, status, reason=None, event_id=None):
    if reason is None:
        execute("UPDATE plan_entry SET entry_status = ?, event_id = coalesce(?, event_id) WHERE entry_id = ?",
                (status, event_id, entry_id), connection=connection)
        return
    execute("UPDATE plan_entry SET entry_status = ?, reason = ? WHERE entry_id = ?",
            (status, reason, entry_id), connection=connection)


def move_entry(connection, entry_id, plan_date, quantity):
    execute("UPDATE plan_entry SET plan_date = ?, quantity = ? WHERE entry_id = ?",
            (plan_date, quantity, entry_id), connection=connection)


def due_pending(connection, plan_id, day):
    rows = connection.execute("""SELECT entry_id, item_id, plan_date, quantity FROM plan_entry
        WHERE plan_id = ? AND entry_status = 'PENDING' AND plan_date <= ?
        ORDER BY plan_date, item_id""", (plan_id, day)).fetchall()
    return [dict(row) for row in rows]


def plan_enabled(connection=None):
    db = connection if connection is not None else get_db()
    row = db.execute("SELECT plan_enabled FROM reminder_preference WHERE preference_id = 1").fetchone()
    return True if row is None else bool(row["plan_enabled"])


def lead_days(item_type):
    row = get_db().execute("""SELECT food_lead_days, medicine_lead_days
        FROM reminder_preference WHERE preference_id = 1""").fetchone()
    if row is None:
        return 3 if item_type == "FOOD" else 30
    return row["food_lead_days"] if item_type == "FOOD" else row["medicine_lead_days"]


def sync_plan_reminders(connection, plan_id, day):
    """为到期未完成项建 PLAN 提醒。数据所有权属 CSCI-4，这里只写 reminder_type='PLAN' 的行。"""
    if not plan_enabled(connection):
        return False
    rows = connection.execute("""SELECT e.entry_id, e.plan_date, e.quantity, b.name, b.display_unit
        FROM plan_entry e JOIN item_batch b USING(item_id)
        WHERE e.plan_id = ? AND e.entry_status = 'PENDING' AND e.plan_date <= ?
        ORDER BY e.plan_date, e.item_id""", (plan_id, day)).fetchall()
    for row in rows:
        message = f"{row['name']} 应处理 {row['plan_date']}（{row['quantity']} {row['display_unit']}）"
        execute("""INSERT INTO reminder (source_kind, source_id, reminder_type, status, triggered_at,
              due_date, message, triggered_date)
            VALUES ('ENTRY', ?, 'PLAN', 'UNREAD', ?, ?, ?, ?)
            ON CONFLICT(source_kind, source_id, reminder_type) DO UPDATE SET
              status = 'UNREAD', due_date = excluded.due_date, message = excluded.message,
              triggered_date = excluded.triggered_date, triggered_at = excluded.triggered_at,
              resolved_at = NULL, read_at = NULL""",
            (row["entry_id"], day + " 00:00:00", row["plan_date"], message, day),
            connection=connection)
    return True


def resolve_plan_reminders(connection, entry_ids, day):
    if not entry_ids:
        return
    marks = ", ".join("?" for _ in entry_ids)
    execute(f"""UPDATE reminder SET status = 'RESOLVED', resolved_at = ?
        WHERE source_kind = 'ENTRY' AND reminder_type = 'PLAN'
          AND status != 'RESOLVED' AND source_id IN ({marks})""",
        (day + " 00:00:00", *entry_ids), connection=connection)


def unread_reminders():
    row = get_db().execute("SELECT COUNT(*) AS total FROM reminder WHERE status = 'UNREAD'").fetchone()
    return row["total"]


def today_entries(plan_id, day):
    rows = get_db().execute("""SELECT entry_status, coalesce(SUM(quantity), 0) AS total, COUNT(*) AS rows_count
        FROM plan_entry WHERE plan_id = ? AND plan_date = ? GROUP BY entry_status""",
        (plan_id, day)).fetchall()
    return {row["entry_status"]: {"quantity": row["total"], "count": row["rows_count"]} for row in rows}


def event_totals(start, end, item_type=None, category_id=None, level=None):
    """区间内食用/领用/丢弃，按类型与单位分组；药品不同单位不相加。"""
    where = ["e.event_type IN ('CONSUME', 'TAKE', 'DISCARD')", "e.occurred_date BETWEEN ? AND ?"]
    params = [start, end]
    if item_type:
        where.append("b.item_type = ?")
        params.append(item_type)
    if category_id:
        where.append("b.category_id = ?")
        params.append(category_id)
    if level:
        where.append("s.level = ?")
        params.append(level)
    sql = """SELECT b.item_type, b.display_unit, e.event_type, coalesce(SUM(e.quantity), 0) AS total
        FROM inventory_event e JOIN item_batch b USING(item_id)
        LEFT JOIN risk_snapshot s ON s.item_id = b.item_id
        WHERE """ + " AND ".join(where) + " GROUP BY b.item_type, b.display_unit, e.event_type"
    return [dict(row) for row in get_db().execute(sql, params)]


def stopped_batches(start, end):
    row = get_db().execute("""SELECT COUNT(DISTINCT item_id) AS total FROM inventory_event
        WHERE event_type = 'STOP' AND occurred_date BETWEEN ? AND ?""", (start, end)).fetchone()
    return row["total"]


def reminder_totals(start, end, status=None):
    where = ["triggered_date BETWEEN ? AND ?"]
    params = [start, end]
    if status:
        where.append("status = ?")
        params.append(status)
    rows = get_db().execute("SELECT status, COUNT(*) AS total FROM reminder WHERE "
                            + " AND ".join(where) + " GROUP BY status", params).fetchall()
    return {row["status"]: row["total"] for row in rows}


def daily_totals(start, end):
    rows = get_db().execute("""SELECT occurred_date AS day, b.item_type, e.event_type,
          coalesce(SUM(e.quantity), 0) AS total
        FROM inventory_event e JOIN item_batch b USING(item_id)
        WHERE e.event_type IN ('CONSUME', 'TAKE', 'DISCARD') AND e.occurred_date BETWEEN ? AND ?
        GROUP BY occurred_date, b.item_type, e.event_type ORDER BY occurred_date""",
        (start, end)).fetchall()
    return [dict(row) for row in rows]
