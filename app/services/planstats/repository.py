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
      e.event_id, e.reason, json_extract(ev.change_detail, '$.quantity.after') AS completed_stock_quantity,
      d.start_date, d.end_date, d.daily_capacity, d.is_current,
      b.name, b.display_unit, b.quantity AS stock_quantity, b.stock_status, b.package_expiry,
      b.opened_date, b.opened_days, b.opened_rule, b.storage_location, s.level, s.score
    FROM plan_entry e JOIN daily_plan d USING(plan_id) JOIN item_batch b USING(item_id)
    LEFT JOIN inventory_event ev ON ev.event_id=e.event_id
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
    if not 1 <= plan_id <= 2**63-1:
        return None
    db = connection if connection is not None else get_db()
    return plan_row(db.execute("SELECT * FROM daily_plan WHERE plan_id = ?", (plan_id,)).fetchone())


def get_entry(entry_id, connection=None):
    if not 1 <= entry_id <= 2**63-1:
        return None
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


def today_entries(plan_id, day):
    rows = get_db().execute("""SELECT entry_status, coalesce(SUM(quantity), 0) AS total, COUNT(*) AS rows_count
        FROM plan_entry WHERE plan_id = ? AND plan_date = ? GROUP BY entry_status""",
        (plan_id, day)).fetchall()
    return {row["entry_status"]: {"quantity": row["total"], "count": row["rows_count"]} for row in rows}


def _batch_conditions(filters, type_column="b.item_type"):
    columns = {"item_type": type_column, "category_id": "b.category_id", "level": "s.level"}
    clauses, params = [], []
    for field, column in columns.items():
        if field in filters:
            clauses.append(f" AND {column} = ?")
            params.append(filters[field])
    return "".join(clauses), params


def daily_event_totals(start, end, filters):
    conditions, params = _batch_conditions(filters)
    sql = """SELECT e.occurred_date AS day, b.item_type, b.display_unit, e.event_type, SUM(e.quantity) AS total
        FROM inventory_event e JOIN item_batch b ON b.item_id=e.item_id
        LEFT JOIN risk_snapshot s ON s.item_id=b.item_id
        WHERE e.occurred_date BETWEEN ? AND ? AND e.event_type IN ('CONSUME','TAKE','DISCARD')"""
    sql += conditions + " GROUP BY day, b.item_type, b.display_unit, e.event_type ORDER BY day"
    return [dict(row) for row in get_db().execute(sql, (start, end, *params))]


def stopped_batches(start, end, filters):
    conditions, params = _batch_conditions(filters)
    sql = """SELECT COUNT(DISTINCT e.item_id) FROM inventory_event e
        JOIN item_batch b ON b.item_id=e.item_id LEFT JOIN risk_snapshot s ON s.item_id=b.item_id
        WHERE e.event_type='STOP' AND e.occurred_date BETWEEN ? AND ?"""
    return get_db().execute(sql + conditions, (start, end, *params)).fetchone()[0]


def reminder_totals(start, end, filters):
    # 重排可能删除历史计划项，其提醒仍可按食品类型筛选。
    item_type = "CASE WHEN r.source_kind='ENTRY' THEN 'FOOD' ELSE b.item_type END"
    conditions, params = _batch_conditions(filters, item_type)
    if "reminder_status" in filters:
        conditions += " AND r.status=?"
        params.append(filters["reminder_status"])
    sql = """SELECT r.status, COUNT(*) FROM reminder r
        LEFT JOIN plan_entry p ON r.source_kind='ENTRY' AND p.entry_id=r.source_id
        LEFT JOIN item_batch b ON b.item_id=CASE WHEN r.source_kind='ITEM' THEN r.source_id ELSE p.item_id END
        LEFT JOIN risk_snapshot s ON s.item_id=b.item_id
        WHERE r.triggered_date BETWEEN ? AND ?"""
    return dict(get_db().execute(sql + conditions + " GROUP BY r.status", (start, end, *params)))
