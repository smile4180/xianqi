"""七日计划与统计的接口用例（pytest + Flask 测试客户端）。

覆盖三条主路径与三类异常：生成与容量约束、处理项幂等与库存扣减、重排保留已完成、
摘要与统计口径（分母含跳过、药品单位不相加）。
"""
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.commonbase.db import execute, get_db, transaction

# 与 conftest 的 DEMO_DATE 一致：用例不依赖真实系统日期，任意一天运行结果相同。
TODAY = "2026-11-04"


def today():
    return TODAY


def make_category(db, item_type="FOOD", name="乳制品"):
    # schema 约束：药品分类不允许预设开封天数（item_type='FOOD' OR default_opened_days IS NULL）
    opened_days = 3 if item_type == "FOOD" else None
    return execute("""INSERT INTO category_rule (item_type, category_name, default_opened_days)
        VALUES (?, ?, ?)""", (item_type, name, opened_days), connection=db).lastrowid


def make_batch(db, category_id, name="牛奶", quantity=5, expiry_offset=2, item_type="FOOD",
               level="预警", score=70, unit="份"):
    """直接写批次与风险快照：本用例只验证计划与统计，不重复库存模块的建档校验。"""
    day = date.fromisoformat(today())
    origin = (day - timedelta(days=5)).isoformat()
    expiry = (day + timedelta(days=expiry_offset)).isoformat()
    item_id = execute("""INSERT INTO item_batch (item_type, name, category_id, quantity, display_unit,
          date_kind, production_or_purchase_date, package_expiry, effective_expiry, storage_location)
        VALUES (?, ?, ?, ?, ?, 'PURCHASE', ?, ?, ?, '冷藏')""",
        (item_type, name, category_id, quantity, unit, origin, expiry, expiry), connection=db).lastrowid
    execute("""INSERT INTO risk_snapshot (item_id, model_version, calculation_date, calculated_at,
          days_left, input_snapshot, score, level, data_state, confidence)
        VALUES (?, 'v1', ?, ?, ?, '{}', ?, ?, 'READY', 80)""",
        (item_id, today(), today() + " 00:00:00", expiry_offset, score, level), connection=db)
    return item_id


@pytest.fixture
def seeded(app):
    """两批食品（今天到期 3 份、5 天后到期 3 份）与一批药品；DEMO_DATE 由 conftest 固定。"""
    with app.app_context(), transaction() as db:
        food = make_category(db)
        medicine = make_category(db, "MEDICINE", "常备药品")
        ids = {"A": make_batch(db, food, "牛奶", 3, 0, level="紧急", score=90),
               "B": make_batch(db, food, "酸奶", 3, 5, level="关注", score=50),
               "M": make_batch(db, medicine, "感冒药", 4, 30, "MEDICINE", "正常", 20, "盒")}
        ids["food_category"] = food
        ids["medicine_category"] = medicine
        return ids


def scalar(sql, params=()):
    return get_db().execute(sql, params).fetchone()[0]


def add_event(db, item_id, event_type, quantity):
    execute("""INSERT INTO inventory_event (item_id, event_type, quantity, occurred_date,
        created_at, change_detail) VALUES (?, ?, ?, ?, ?, '{}')""",
        (item_id, event_type, quantity, today(), today() + " 00:00:00"), connection=db)


def generate(client, **overrides):
    payload = {"start_date": today(), "daily_capacity": 2}
    payload.update(overrides)
    return client.post("/api/plans/generate", json=payload)


def plan_of(client, **overrides):
    return generate(client, **overrides).get_json()["data"]["plan"]


def action(client, entry_id, body):
    return client.post(f"/api/plans/entries/{entry_id}/action", json=body)


def test_generate_assigns_earliest_day_and_respects_capacity(client, app, seeded):
    plan = plan_of(client)
    assert plan["is_current"] and plan["daily_capacity"] == 2
    assert len(plan["days"]) == 7
    first = plan["days"][0]
    assert 0 < first["planned_quantity"] <= 2
    # 今天到期（紧急）的批次先排进第一天，截止日更晚的批次排后面
    assert {entry["item_id"] for entry in first["entries"]} == {seeded["A"]}


def test_generate_reports_potential_waste_for_capacity_shortage(client, seeded):
    data = generate(client, daily_capacity=1).get_json()["data"]
    plan = data["plan"]
    assert plan["potential_waste"] == 2
    assert {item["kind"] for item in plan["unassigned_details"]} == {"CAPACITY"}
    planned = sum(entry["quantity"] for entry in plan["entries"])
    # 不变式：安排量 + 未安排量 = 候选总量；候选批次数单独返回（这里 A、B 两批共 6 份）
    assert data["candidate_count"] == 2
    assert planned + plan["potential_waste"] == 6


def test_generate_rejects_start_before_calculation_date(client, seeded):
    yesterday = (date.fromisoformat(today()) - timedelta(days=1)).isoformat()
    response = generate(client, start_date=yesterday)
    assert response.status_code == 400
    assert response.get_json()["error"]["error_code"] == "DATE_ORDER_ERROR"


def test_generate_rejects_capacity_out_of_range(client, seeded):
    response = generate(client, daily_capacity=0)
    assert response.status_code == 400
    assert response.get_json()["error"]["field"] == "daily_capacity"


def test_second_generate_requires_replace_and_keeps_history(client, seeded):
    first = plan_of(client)
    conflict = generate(client)
    assert conflict.status_code == 409
    assert conflict.get_json()["error"]["field"] == "replace_current"
    second = plan_of(client, replace_current=True)
    assert second["plan_id"] != first["plan_id"]
    history = client.get(f"/api/plans/{first['plan_id']}/entries").get_json()["data"]
    assert history["is_current"] is False and len(history["entries"]) > 0


def test_generate_without_candidate_keeps_current_plan(client, app):
    with app.app_context(), transaction() as db:
        make_category(db)
    body = generate(client).get_json()["data"]
    assert body["plan"] is None and body["candidate_count"] == 0
    assert client.get("/api/plans/current").get_json()["data"] is None


def test_plan_reminder_created_for_due_entry(client, seeded):
    plan_of(client)
    stats = client.get(f"/api/stats?from={today()}&to={today()}").get_json()["data"]
    assert stats["reminder"]["total_count"] >= 1


def test_complete_deducts_stock_once(client, app, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    first = action(client, entry["entry_id"], {"action": "COMPLETE"})
    body = first.get_json()["data"]
    assert first.status_code == 200 and body["already_completed"] is False
    second = action(client, entry["entry_id"], {"action": "COMPLETE"})
    again = second.get_json()["data"]
    assert second.status_code == 200 and again["already_completed"] is True
    assert again["event_id"] == body["event_id"]
    with app.app_context():
        assert scalar("SELECT quantity FROM item_batch WHERE item_id=?", (entry["item_id"],)) == 3 - entry["quantity"]
        assert scalar("SELECT COUNT(*) FROM inventory_event WHERE item_id=? AND event_type='CONSUME'",
                      (entry["item_id"],)) == 1


def test_complete_insufficient_stock_is_rejected(client, app, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    with app.app_context(), transaction() as db:
        # 余量少于计划份数：完成时必须拒绝，不能把库存扣成负数
        execute("UPDATE item_batch SET quantity=1 WHERE item_id=?", (entry["item_id"],), connection=db)
    response = action(client, entry["entry_id"], {"action": "COMPLETE"})
    assert response.status_code == 409
    assert response.get_json()["error"]["error_code"] == "QUANTITY_EXCEEDED"


def test_skip_keeps_stock_and_blocks_complete(client, app, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    skipped = action(client, entry["entry_id"], {"action": "SKIP", "reason": "当天不在家"})
    assert skipped.get_json()["data"]["entry"]["entry_status"] == "SKIPPED"
    blocked = action(client, entry["entry_id"], {"action": "COMPLETE"})
    assert blocked.status_code == 409
    with app.app_context():
        assert scalar("SELECT quantity FROM item_batch WHERE item_id=?", (entry["item_id"],)) == 3


def test_adjust_moves_date_and_quantity(client, seeded):
    plan = plan_of(client)
    # 选截止日更晚的那一批，才能把它往后挪（今天到期的批次不允许排到明天）
    entry = next(e for e in plan["entries"] if e["item_id"] == seeded["B"])
    target = (date.fromisoformat(today()) + timedelta(days=3)).isoformat()
    response = action(client, entry["entry_id"],
                      {"action": "ADJUST", "new_date": target, "new_quantity": 1})
    body = response.get_json()["data"]
    assert response.status_code == 200
    assert body["entry"]["plan_date"] == target and body["entry"]["quantity"] == 1


def test_adjust_rejects_date_after_expiry(client, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    late = (date.fromisoformat(entry["effective_expiry"]) + timedelta(days=1)).isoformat()
    response = action(client, entry["entry_id"],
                      {"action": "ADJUST", "new_date": late, "new_quantity": 1})
    assert response.status_code == 400
    assert response.get_json()["error"]["error_code"] == "DATE_ORDER_ERROR"


def test_adjust_rejects_capacity_overflow(client, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    response = action(client, entry["entry_id"],
                      {"action": "ADJUST", "new_date": today(), "new_quantity": 9})
    assert response.status_code == 409


def test_adjust_rejects_same_batch_same_day(client, seeded):
    plan = plan_of(client)
    first, second = plan["entries"][0], plan["entries"][1]
    response = action(client, second["entry_id"],
                      {"action": "ADJUST", "new_date": first["plan_date"], "new_quantity": 1})
    assert response.status_code == 409
    assert response.get_json()["error"]["error_code"] == "STATE_CONFLICT"


def test_reschedule_keeps_completed_and_reassigns_rest(client, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    action(client, entry["entry_id"], {"action": "COMPLETE"})
    response = client.post(f"/api/plans/{plan['plan_id']}/reschedule")
    body = response.get_json()["data"]
    assert response.status_code == 200
    kept = [e for e in body["plan"]["entries"] if e["entry_status"] == "COMPLETED"]
    assert [e["entry_id"] for e in kept] == [entry["entry_id"]]
    assert body["plan"]["potential_waste"] >= 0


def test_reschedule_rejects_historical_plan(client, seeded):
    first = plan_of(client)
    plan_of(client, replace_current=True)
    response = client.post(f"/api/plans/{first['plan_id']}/reschedule")
    assert response.status_code == 409


def test_summary_counts_and_today_plan(client, seeded):
    plan_of(client)
    body = client.get("/api/summary").get_json()["data"]
    assert body["food"]["in_stock_count"] == 2
    assert body["food"]["near_expiry_count"] == 1
    assert body["food"]["expired_count"] == 0
    assert body["medicine"]["in_stock_count"] == 1
    assert body["today_plan"]["has_plan"] is True
    assert body["food"]["detail_query"]["near_expiry"]["date_state"] == "NEAR"


def test_summary_without_plan(client, seeded):
    body = client.get("/api/summary").get_json()["data"]
    assert body["today_plan"] == {"has_plan": False}
    assert body["unread_reminder_count"] == 5
    assert body["unread_reminder_count"] == client.get("/api/reminders").json["data"]["unread_count"]


def test_completion_rate_includes_skipped(client, seeded):
    plan = plan_of(client)
    first = plan["days"][0]["entries"][0]
    action(client, first["entry_id"], {"action": "COMPLETE"})
    second = next(e for e in plan["entries"] if e["entry_id"] != first["entry_id"])
    action(client, second["entry_id"], {"action": "SKIP", "reason": "不需要"})
    completion = client.get(f"/api/stats?from={today()}&to={today()}").get_json()["data"]["completion"]
    total = sum(e["quantity"] for e in plan["entries"])
    assert completion["completed_quantity"] == first["quantity"]
    assert completion["skipped_quantity"] == second["quantity"]
    assert completion["total_quantity"] == total
    assert completion["completion_rate"] == round(first["quantity"] * 100.0 / total, 1)


def test_completion_rate_is_null_without_entries(client, seeded):
    stats = client.get(f"/api/stats?from={today()}&to={today()}").get_json()["data"]
    assert stats["completion"]["completion_rate"] is None


def test_food_consumption_and_discard(client, app, seeded):
    plan = plan_of(client)
    entry = plan["days"][0]["entries"][0]
    action(client, entry["entry_id"], {"action": "COMPLETE"})
    with app.app_context(), transaction() as db:
        add_event(db, entry["item_id"], "DISCARD", 1)
    stats = client.get(f"/api/stats?from={today()}&to={today()}&item_type=FOOD").get_json()["data"]
    assert stats["food"]["consumed_quantity"] == entry["quantity"]
    assert stats["food"]["discarded_quantity"] == 1
    assert stats["food"]["unit"] == "份"


def test_medicine_units_are_not_summed_together(client, app, seeded):
    with app.app_context(), transaction() as db:
        add_event(db, seeded["M"], "TAKE", 2)
        tablet = make_batch(db, seeded["medicine_category"], "维生素", 6, 20, "MEDICINE", "正常", 10, "片")
        add_event(db, tablet, "TAKE", 3)
    stats = client.get(f"/api/stats?from={today()}&to={today()}&item_type=MEDICINE").get_json()["data"]
    units = {group["unit"]: group["taken_quantity"] for group in stats["medicine"]["groups"]}
    assert units == {"盒": 2, "片": 3}


def test_stopped_batches_counted_separately(client, app, seeded):
    with app.app_context(), transaction() as db:
        add_event(db, seeded["M"], "STOP", 0)
    stats = client.get(f"/api/stats?from={today()}&to={today()}").get_json()["data"]
    assert stats["stopped_batch_count"] == 1
    assert stats["medicine"]["taken_quantity"] == 0


def test_invalid_range_is_rejected(client, seeded):
    response = client.get("/api/stats?from=2026-11-10&to=2026-11-01")
    assert response.status_code == 400
    assert response.get_json()["error"]["error_code"] == "DATE_ORDER_ERROR"


def test_missing_plan_returns_404(client):
    response = client.get("/api/plans/999/entries")
    assert response.status_code == 404
    assert response.get_json()["error"]["error_code"] == "NOT_FOUND"


def test_invalid_action_is_rejected(client, seeded):
    plan = plan_of(client)
    response = action(client, plan["entries"][0]["entry_id"], {"action": "DROP"})
    assert response.status_code == 400
    assert response.get_json()["error"]["field"] == "action"


def test_simultaneous_generate_and_complete(app, seeded):
    def submit_together(post):
        barrier = Barrier(2)
        def request(_):
            with app.test_client() as client:
                barrier.wait(timeout=5)
                return post(client)
        with ThreadPoolExecutor(max_workers=2) as workers:
            return list(workers.map(request, range(2)))

    first, second = submit_together(generate)
    assert sorted([first.status_code, second.status_code]) == [201, 409]
    current = app.test_client().get("/api/plans/current").json["data"]
    entry = current["entries"][0]
    completed = submit_together(lambda c: action(c, entry["entry_id"], {"action": "COMPLETE"}))
    assert [response.status_code for response in completed] == [200, 200]
    receipts = [response.json["data"] for response in completed]
    assert {receipt["already_completed"] for receipt in receipts} == {True, False}
    assert len({receipt["event_id"] for receipt in receipts}) == 1
    with app.app_context():
        assert scalar("SELECT COUNT(*) FROM daily_plan") == 1
        assert scalar("SELECT COUNT(*) FROM inventory_event WHERE event_type='CONSUME'") == 1
        assert scalar("SELECT quantity FROM item_batch WHERE item_id=?", (entry["item_id"],)) == 1


def test_adjust_preserves_other_due_entries_read_status(client, seeded):
    plan = plan_of(client, daily_capacity=6)
    first, second = plan["entries"]
    alerts = client.get("/api/reminders?reminder_type=PLAN").json["data"]["items"]
    alert = next(row for row in alerts if row["source_id"] == first["entry_id"])
    assert client.post(f"/api/reminders/{alert['reminder_id']}/action", json={"action": "READ"}).status_code == 200
    assert action(client, second["entry_id"], {"action": "ADJUST", "new_date": today(),
                                              "new_quantity": 2}).status_code == 200
    visible = client.get("/api/reminders?reminder_type=PLAN").json["data"]["items"]
    assert next(row for row in visible if row["reminder_id"] == alert["reminder_id"])["status"] == "READ"


def test_reschedule_after_smaller_completed_entry_preserves_unique_batch_day(client, seeded):
    plan = plan_of(client)
    first = plan["entries"][0]
    assert action(client, first["entry_id"], {"action": "ADJUST", "new_date": today(),
                                             "new_quantity": 1}).status_code == 200
    receipt = action(client, first["entry_id"], {"action": "COMPLETE"}).json["data"]
    response = client.post(f"/api/plans/{plan['plan_id']}/reschedule")
    assert response.status_code == 200
    updated = response.json["data"]["plan"]
    assert updated["potential_waste"] == 2
    slots = [(e["item_id"], e["plan_date"]) for e in updated["entries"]]
    assert len(slots) == len(set(slots))
    assert next(e for e in updated["entries"] if e["entry_id"] == first["entry_id"])["event_id"] == receipt["event_id"]


def test_plan_uses_current_risk_when_a_snapshot_is_stale(app, client, seeded):
    with app.app_context(), transaction() as db:
        db.execute("UPDATE item_batch SET package_expiry=?, quantity=3 WHERE item_id IN (?,?)",
                   (today(), seeded["A"], seeded["B"]))
        db.execute("UPDATE item_batch SET opened_date=?,opened_days=5 WHERE item_id=?", (today(), seeded["B"]))
        db.execute("UPDATE risk_snapshot SET calculation_date='2026-11-03'")
    plan = plan_of(client, daily_capacity=1)
    assert [e["item_id"] for e in plan["entries"]] == [seeded["B"]]
    with app.app_context():
        assert scalar("SELECT COUNT(*) FROM risk_snapshot WHERE calculation_date!=?", (today(),)) == 0


def test_plan_date_overflow_and_huge_ids_return_client_errors(client):
    assert generate(client, start_date="9999-12-31").status_code == 400
    assert client.get(f"/api/plans/{2**63}/entries").status_code == 404
    assert action(client, 2**63, {"action": "COMPLETE"}).status_code == 404


def test_completed_receipt_keeps_original_balance_and_clears_archived_risk(client, seeded):
    plan = plan_of(client, daily_capacity=2)
    entry = plan["entries"][0]
    first = action(client, entry["entry_id"], {"action": "COMPLETE"}).json["data"]
    assert first["item_quantity_after"] == 1
    stock = client.post(f"/api/food/items/{entry['item_id']}/process",
                        json={"action": "CONSUME", "occurred_date": today(), "quantity": 1})
    assert stock.status_code == 200
    replay = action(client, entry["entry_id"], {"action": "COMPLETE"}).json["data"]
    assert replay["event_id"] == first["event_id"]
    assert replay["item_quantity_after"] == 1
    assert replay["entry"]["stock_quantity"] == 0
    assert replay["entry"]["level"] is None
    assert replay["entry"]["score"] is None

    other = plan_of(client, daily_capacity=3, replace_current=True)["entries"][0]
    consumed = action(client, other["entry_id"], {"action": "COMPLETE"}).json["data"]
    assert consumed["item_quantity_after"] == 0 and consumed["refresh_completed"]
    assert consumed["entry"]["level"] is None and consumed["entry"]["score"] is None
