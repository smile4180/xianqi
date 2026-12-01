import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.commonbase.db import get_db, transaction
from app.routes import refresh
from app.services import stock
from app.services.foodstock.service import consume_for_plan


@pytest.fixture
def groups(app, client):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["init-db"]).exit_code == 0
    result = client.get("/api/categories").json["data"]
    assert runner.invoke(args=["init-db"]).exit_code == 0
    assert client.get("/api/categories").json["data"] == result
    return {k: next(r["category_id"] for r in result if r["item_type"] == k) for k in ["FOOD", "MEDICINE"]}


def payload(groups, kind="FOOD", **overrides):
    item = dict(name="样品", category_id=groups[kind], quantity=5, date_kind="PURCHASE",
                production_or_purchase_date="2026-10-01", package_expiry="2026-11-16", storage_location="上层")
    if kind == "MEDICINE":
        item.update(display_unit="片", min_stock=2, dosage_form="片剂", batch_no="B23")
    return item | overrides


def create(client, groups, kind="FOOD", **fields):
    resp = client.post("/api/" + kind.lower() + "/items", json=payload(groups, kind, **fields))
    assert resp.status_code == 201, resp.json
    data = resp.json["data"]
    assert isinstance(data["refresh_completed"], bool)
    return data["item"]


def url(item):
    return "/api/" + item["item_type"].lower() + "/items/" + str(item["item_id"])


def history(client, item):
    return client.get(f"/api/items/{item['item_id']}/events").json["data"]


def process(client, item, action, **fields):
    suffix = "/process" if item["item_type"] == "FOOD" else "/action"
    return client.post(url(item) + suffix, json={"action": action, "occurred_date": "2026-11-04"} | fields)


def test_food_edit_open_correct_filter_and_history(client, groups):
    a = create(client, groups)
    b = create(client, groups)
    assert a["item_id"] != b["item_id"]
    detail = client.post(url(a) + "/open", json={"opened_date": "2026-11-01", "opened_days": 3}).json["data"]["item"]
    assert (detail["effective_expiry"], detail["days_left"], detail["date_state"]) == ("2026-11-04", 0, "NEAR")
    filters = dict(name="样", category_id=a["category_id"], storage_location="上层", opened="true", date_state="NEAR")
    listing = client.get("/api/food/items", query_string=filters).json["data"]
    assert [r["item_id"] for r in listing] == [a["item_id"]]
    assert client.get("/api/food/items", query_string=filters | {"name": "%"}).json["data"] == []
    res = client.post(url(a) + "/open", json={"opened_date": "2026-11-02", "opened_days": 30})
    assert res.json["data"]["item"]["effective_expiry"] == "2026-11-16"
    edited = client.put(url(a), json=payload(groups, name="改名", quantity=2, package_expiry="2026-11-08"))
    assert edited.json["data"]["item"]["effective_expiry"] == "2026-11-08"
    rows = history(client, a)
    assert [r["event_type"] for r in rows] == ["EDIT", "OPEN", "OPEN", "IN"]
    assert rows[0]["quantity"] == 0 and rows[0]["change_detail"]["quantity"] == {"before": 5, "after": 2}
    assert rows[1]["change_detail"]["opened_days"] == {"before": 3, "after": 30}


@pytest.mark.parametrize("fields,bad_field", [
    ({"name": " "}, "name"), ({"quantity": -1}, "quantity"), ({"quantity": True}, "quantity"),
    ({"quantity": 1.2}, "quantity"), ({"package_expiry": "2026-02-30"}, "package_expiry"),
    ({"package_expiry": "2025-10-01"}, "package_expiry"), ({"storage_location": "x"*31}, "storage_location"),
])
def test_bad_fields_do_not_create_batch_or_event(app, client, groups, fields, bad_field):
    resp = client.post("/api/food/items", json=payload(groups, **fields))
    assert resp.status_code == 400 and resp.json["error"]["field"] == bad_field
    with app.app_context():
        assert not get_db().execute("SELECT * FROM inventory_event").fetchall()
        assert not get_db().execute("SELECT * FROM item_batch").fetchall()


def test_type_boundaries_and_nonexistent_objects(client, groups):
    a = create(client, groups)
    assert client.get(f"/api/medicine/items/{a['item_id']}").status_code == 404
    assert client.get("/api/items/999/events").status_code == 404
    assert client.get("/api/food/items/99999999999999999999999").status_code == 404
    resp = client.post("/api/food/items", json=payload(groups, category_id=groups["MEDICINE"]))
    assert resp.status_code == 400
    assert all(r["item_type"] == "MEDICINE" for r in client.get("/api/categories?item_type=MEDICINE").json["data"])


def test_opening_dates_and_failed_discards_preserve_record(client, groups):
    item = create(client, groups)
    for patch in (dict(opened_date="2026-11-05", opened_days=3),
                  dict(opened_date="2026-09-30", opened_days=3),
                  dict(opened_date="2026-11-01", opened_days=0)):
        assert client.post(url(item) + "/open", json=patch).status_code == 400
    assert process(client, item, "DISCARD", quantity=1, reason=" ").status_code == 400
    assert process(client, item, "CONSUME", quantity=1, occurred_date="2026-11-05").status_code == 400
    assert process(client, item, "CONSUME", quantity=6).status_code == 409
    assert len(history(client, item)) == 1
    assert process(client, item, "DISCARD", quantity=4, reason="包装破损").json["data"]["item"]["quantity"] == 1
    assert process(client, item, "CONSUME", quantity=1).json["data"]["item"]["stock_status"] == "ARCHIVED"
    assert process(client, item, "CONSUME", quantity=1).status_code == 409
    assert len(history(client, item)) == 3
    assert create(client, groups, quantity=0)["stock_status"] == "ARCHIVED"


def test_medicine_rule_transitions_and_expired_precedence(client, groups, app):
    item = create(client, groups, "MEDICINE")
    assert process(client, item, "TAKE", quantity=1).status_code == 200
    def opened(rule, **extra):
        return client.post(url(item) + "/open", json=dict(opened_rule=rule, opened_date="2026-11-02", **extra)).json["data"]["item"]
    assert opened("LIMITED", opened_days=2)["days_left"] == 0
    app.config["DEMO_DATE"] = "2026-11-05"
    assert process(client, item, "TAKE", quantity=1).status_code == 409
    assert opened("UNKNOWN")["effective_expiry"] is None
    assert client.get(url(item)).json["data"]["date_state"] == "INFO_REQUIRED"
    assert process(client, item, "TAKE", quantity=1).status_code == 409
    known = opened("NONE")
    assert known["effective_expiry"] == item["package_expiry"] and known["opened_days"] is None
    assert process(client, item, "TAKE", quantity=1).json["data"]["item"]["quantity"] == 3
    opened("UNKNOWN")
    app.config["DEMO_DATE"] = "2026-11-17"
    result = client.get(url(item)).json["data"]
    assert result["date_state"] == "EXPIRED" and result["days_left"] is None
    assert process(client, item, "TAKE", quantity=1).status_code == 409


def test_stop_and_dispose_keeps_unit_and_reason(client, groups):
    item = create(client, groups, "MEDICINE")
    assert client.put(url(item), json=payload(groups, "MEDICINE", display_unit="盒")).status_code == 400
    assert process(client, item, "STOP", reason=" ", quantity=0).status_code == 400
    assert process(client, item, "STOP", reason="停止领用", quantity=0).status_code == 400
    result = process(client, item, "STOP", reason="停止领用").json["data"]["item"]
    assert result["stock_status"] == "STOPPED" and result["quantity"] == 5
    assert process(client, item, "TAKE", quantity=1).status_code == 409
    assert client.put(url(item), json=payload(groups, "MEDICINE", name="新名称")).json["data"]["item"]["stock_status"] == "STOPPED"
    assert process(client, item, "DISCARD", reason="处置", quantity=2).json["data"]["item"]["stock_status"] == "STOPPED"
    assert process(client, item, "DISCARD", reason="处置", quantity=3).json["data"]["item"]["stock_status"] == "ARCHIVED"
    assert [(r["quantity"], r["reason"]) for r in history(client, item) if r["event_type"] == "STOP"] == [(0, "停止领用")]


def test_save_survives_failed_refresh_and_risk_filter_reports_unavailable(client, groups, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("offline")
    monkeypatch.setattr(refresh, "refresh_derived", unavailable)
    item = create(client, groups)
    assert item["refresh_completed"] is False
    assert item["level"] is None
    assert len(history(client, item)) == 1
    assert client.get("/api/food/items?level=正常").status_code == 503


def test_saved_item_includes_the_risk_level_for_its_event(client, groups):
    response = client.post("/api/food/items", json=payload(groups))
    receipt = response.json["data"]
    assert receipt["refresh_completed"] is True
    snapshot = client.get(f"/api/risk/snapshots/{receipt['save_result']['item_id']}").json["data"]
    assert receipt["item"]["level"] == snapshot["level"]
    assert receipt["item"]["level"] is not None


def test_later_write_does_not_change_earlier_receipt(client, groups, monkeypatch):
    refresh_derived = refresh.refresh_derived

    def consume_before_refresh(item_ids, *, calculation_date):
        with transaction() as db:
            stock.record_action(db, "FOOD", item_ids[0],
                                {"action": "CONSUME", "quantity": 1, "occurred_date": calculation_date},
                                calculation_date)
        return refresh_derived(item_ids, calculation_date=calculation_date)

    with monkeypatch.context() as patch:
        patch.setattr(refresh, "refresh_derived", consume_before_refresh)
        response = client.post("/api/food/items", json=payload(groups, quantity=3))
    assert response.status_code == 201
    receipt = response.json["data"]
    assert receipt["item"]["quantity"] == receipt["save_result"]["quantity"] == 3
    assert receipt["refresh_completed"] is False
    assert receipt["item"]["level"] is None
    latest = client.get(url(receipt["item"])).json["data"]
    assert latest["quantity"] == 2
    assert latest["level"] is not None


def test_shared_transaction_rolls_back_food_and_plan_together(app, client, groups):
    item = create(client, groups)
    with app.app_context():
        with pytest.raises(sqlite3.IntegrityError):
            with transaction() as db:
                consume_for_plan(db, item["item_id"], 2, "2026-11-04")
                db.execute("INSERT INTO plan_entry(plan_id) VALUES(-1)")
    assert client.get(url(item)).json["data"]["quantity"] == 5
    assert len(history(client, item)) == 1


def test_manual_processing_flags_current_plan_but_only_plan_can_finish_it(app, client, groups):
    item = create(client, groups, quantity=3)
    with app.app_context(), transaction() as db:
        plan = db.execute("""INSERT INTO daily_plan
            (start_date,end_date,daily_capacity,selection_scope,generated_date)
            VALUES ('2026-11-04','2026-11-10',3,'{}','2026-11-04')""").lastrowid
        entry = db.execute("""INSERT INTO plan_entry(plan_id,item_id,plan_date,quantity)
            VALUES (?,?,'2026-11-04',2)""", (plan, item["item_id"])).lastrowid
    manual = process(client, item, "CONSUME", quantity=1)
    assert manual.json["data"]["item"]["has_pending_plan"]
    with app.app_context(), transaction() as db:
        assert db.execute("SELECT entry_status FROM plan_entry WHERE entry_id=?", (entry,)).fetchone()[0] == "PENDING"
        event = consume_for_plan(db, item["item_id"], 2, "2026-11-04")
        db.execute("UPDATE plan_entry SET entry_status='COMPLETED',event_id=? WHERE entry_id=?", (event, entry))
    assert not client.get(url(item)).json["data"]["has_pending_plan"]
    assert history(client, item)[0]["event_id"] == event


def test_risk_filter_only_exposes_refreshed_current_snapshot(app, client, groups, monkeypatch):
    item = create(client, groups)
    with app.app_context(), transaction() as db:
        db.execute("DELETE FROM risk_snapshot WHERE item_id=?", (item["item_id"],))
        db.execute("""INSERT INTO risk_snapshot
            (item_id,model_version,calculation_date,calculated_at,input_snapshot,level,data_state,confidence)
            VALUES (?,'v1','2026-11-04','2026-11-04 00:00:00','{}','关注','READY',100)""", (item["item_id"],))
    monkeypatch.setattr(refresh, "refresh_derived", lambda item_ids, calculation_date: None)
    assert client.get("/api/food/items?level=关注").json["data"][0]["item_id"] == item["item_id"]
    app.config["DEMO_DATE"] = "2026-11-05"
    assert client.get("/api/food/items?level=关注").json["data"] == []


def test_concurrent_deductions_cannot_spend_same_unit_twice(app, client, groups):
    item = create(client, groups, quantity=1)
    barrier = Barrier(2)
    def submit(_):
        with app.test_client() as worker:
            barrier.wait(timeout=5)
            return process(worker, item, "CONSUME", quantity=1).status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, range(2))) == [200, 409]
    assert [r["event_type"] for r in history(client, item)] == ["CONSUME", "IN"]


def test_demo_and_classification_on_existing_db(app, client):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["seed-inventory-demo"]).exit_code == 0
    assert runner.invoke(args=["seed-inventory-demo"]).exit_code != 0
    for kind in ["food", "medicine"]:
        assert len(client.get(f"/api/{kind}/items").json["data"]) == 20
    assert client.get("/api/medicine/items?stock_status=STOPPED&date_state=EXPIRED").json["data"]
    assert client.get("/api/medicine/items?date_state=INFO_REQUIRED").json["data"]
