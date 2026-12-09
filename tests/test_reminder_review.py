import pytest

from app.commonbase.db import get_db, transaction
from app.routes import refresh
from test_risk_reminder import create, setup_categories


@pytest.fixture
def groups(app):
    return setup_categories(app)


def cards(client, query=""):
    response = client.get("/api/reminders", query_string=query)
    assert response.status_code == 200, response.json
    return response.json["data"]


def act(client, card, action, **extra):
    return client.post(f"/api/reminders/{card['reminder_id']}/action", json={"action": action} | extra)


def test_item_conditions_are_independent_and_threshold_is_strict(client, groups):
    food = create(client, groups, storage_condition="", package_expiry="2026-11-05")
    at_min = create(client, groups, "MEDICINE", min_stock=2, package_expiry="2027-01-10")
    stopped = create(client, groups, "MEDICINE", min_stock=4, package_expiry="2026-11-03")
    result = client.post(f"/api/medicine/items/{stopped['item_id']}/action",
                         json={"action": "STOP", "reason": "停止领用", "occurred_date": "2026-11-04"})
    assert result.status_code == 200
    unknown = create(client, groups, "MEDICINE", min_stock=4, package_expiry="2027-01-10")
    result = client.post(f"/api/medicine/items/{unknown['item_id']}/open",
                         json={"opened_rule": "UNKNOWN", "opened_date": "2026-11-01"})
    assert result.status_code == 200
    data = cards(client)
    def kinds(item):
        return {r["reminder_type"] for r in data["items"] if r["source_id"] == item["item_id"]}
    assert kinds(food) == {"INFO", "NEAR"}
    assert kinds(at_min) == set()
    assert kinds(stopped) == {"EXPIRED", "STOPPED"}
    assert kinds(unknown) == {"INFO"}
    assert data["counts_by_type"] == {"INFO": 2, "NEAR": 1, "EXPIRED": 1, "STOPPED": 1, "LOW_STOCK": 0, "PLAN": 0}
    info = next(r for r in data["items"] if r["source_id"] == food["item_id"] and r["reminder_type"] == "INFO")
    assert "储存说明" in info["message"]
    assert info["target"]["mode"] == "edit"
    assert next(r for r in data["items"] if r["source_id"] == unknown["item_id"])["target"]["mode"] == "OPEN"


def test_snooze_validates_real_expiry_and_preserves_read_history(app, client, groups):
    create(client, groups, "MEDICINE", package_expiry="2026-11-07")
    low = cards(client, {"reminder_type": "LOW_STOCK"})["items"][0]
    read = act(client, low, "READ").json["data"]
    assert act(client, low, "SNOOZE", snooze_until="2026-11-08").status_code == 400
    snoozed = act(client, low, "SNOOZE", snooze_until="2026-11-07").json["data"]
    assert snoozed["read_at"] == read["read_at"]
    assert snoozed["triggered_date"] == "2026-11-04"
    assert cards(client, {"reminder_type": "LOW_STOCK"})["items"] == []
    app.config["DEMO_DATE"] = "2026-11-07"
    same = cards(client, {"reminder_type": "LOW_STOCK"})["items"][0]
    assert (same["reminder_id"], same["status"]) == (low["reminder_id"], "UNREAD")
    assert same["triggered_date"] == low["triggered_date"]
    assert same["read_at"] == read["read_at"]
    app.config["DEMO_DATE"] = "2026-11-08"
    assert act(client, same, "READ").status_code == 409
    with app.app_context():
        assert get_db().execute("SELECT status FROM reminder WHERE reminder_id=?", (low["reminder_id"],)).fetchone()[0] == "RESOLVED"


def test_expired_stopped_source_cannot_be_snoozed(client, groups):
    item = create(client, groups, "MEDICINE", package_expiry="2026-11-03")
    response = client.post(f"/api/medicine/items/{item['item_id']}/action",
                           json={"action": "STOP", "reason": "过期", "occurred_date": "2026-11-04"})
    assert response.status_code == 200
    stopped = cards(client, {"reminder_type": "STOPPED"})["items"][0]
    assert act(client, stopped, "SNOOZE", snooze_until="2026-11-05").status_code == 409


def test_unknown_open_period_has_no_explicit_snooze_deadline(client, groups):
    item = create(client, groups, "MEDICINE", package_expiry="2026-11-07")
    response = client.post(f"/api/medicine/items/{item['item_id']}/open",
                           json={"opened_rule": "UNKNOWN", "opened_date": "2026-11-01"})
    assert response.status_code == 200
    info = cards(client, {"reminder_type": "INFO"})["items"][0]
    assert info["due_date"] is None
    assert act(client, info, "SNOOZE", snooze_until="2026-11-09").status_code == 200


def test_plan_due_only_and_navigation_tracks_the_plan_entry(app, client, groups):
    item = create(client, groups, package_expiry="2026-11-10")
    with app.app_context(), transaction() as conn:
        plan_id = conn.execute("""INSERT INTO daily_plan(start_date,end_date,daily_capacity,selection_scope,generated_date)
            VALUES ('2026-11-02','2026-11-08',2,'{}','2026-11-02')""").lastrowid
        entries = []
        for day in ("2026-11-03", "2026-11-04", "2026-11-05"):
            entries.append(conn.execute("INSERT INTO plan_entry(plan_id,item_id,plan_date,quantity) VALUES (?,?,?,1)",
                                        (plan_id, item["item_id"], day)).lastrowid)
    listing = cards(client, {"reminder_type": "PLAN"})["items"]
    assert [r["source_id"] for r in listing] == entries[:2]
    current = listing[1]
    assert current["target"] == {"page": "plan", "entry_id": entries[1], "plan_id": plan_id,
                                 "item_id": item["item_id"], "item_type": "FOOD"}
    assert act(client, current, "SNOOZE", snooze_until="2026-11-05").status_code == 200
    with app.app_context(), transaction() as conn:
        conn.execute("UPDATE daily_plan SET is_current=0 WHERE plan_id=?", (plan_id,))
    assert cards(client, {"reminder_type": "PLAN"})["items"] == []
    historical = cards(client, {"filter": "RESOLVED", "reminder_type": "PLAN"})["items"]
    assert {r["source_id"] for r in historical} == set(entries[:2])
    assert all(r["target"] is None for r in historical)
    with app.app_context(), transaction() as conn:
        conn.execute("DELETE FROM plan_entry WHERE plan_id=?", (plan_id,))
    historical = cards(client, {"filter": "RESOLVED", "reminder_type": "PLAN", "item_type": "FOOD"})["items"]
    assert {r["source_id"] for r in historical} == set(entries[:2])
    assert all(r["target"] is None for r in historical)


def test_preference_reactivation_reuses_id_and_resets_cycle(app, client, groups):
    create(client, groups, "MEDICINE", package_expiry="2027-01-01")
    card = cards(client, {"reminder_type": "LOW_STOCK"})["items"][0]
    assert act(client, card, "READ").status_code == 200
    defaults = client.get("/api/reminder/preferences").json["data"]["defaults"]
    assert client.put("/api/reminder/preferences", json=defaults | {"low_stock_enabled": False}).status_code == 200
    app.config["DEMO_DATE"] = "2026-11-05"
    assert client.put("/api/reminder/preferences", json=defaults).status_code == 200
    renewed = cards(client, {"reminder_type": "LOW_STOCK"})["items"][0]
    assert (renewed["reminder_id"], renewed["status"], renewed["triggered_date"]) == (card["reminder_id"], "UNREAD", "2026-11-05")
    assert renewed["resolved_at"] is None and renewed["read_at"] is None and renewed["snooze_until"] is None


def test_preference_refresh_failure_rolls_back_settings(app, client, monkeypatch):
    defaults = client.get("/api/reminder/preferences").json["data"]["defaults"]
    def fail(*args, **kwargs):
        raise RuntimeError("无法刷新提醒")
    monkeypatch.setattr(refresh, "refresh_derived", fail)
    response = client.put("/api/reminder/preferences", json=defaults | {"plan_enabled": False})
    assert response.status_code == 500
    assert client.get("/api/reminder/preferences").json["data"]["plan_enabled"] is True


@pytest.mark.parametrize(("field", "invalid"), [
    ("food_lead_days", True), ("food_lead_days", -1), ("medicine_lead_days", 366),
    ("medicine_lead_days", "5"), ("low_stock_enabled", 1), ("plan_enabled", "false"),
])
def test_preference_boundaries_and_invalid_input_preserve_saved_values(client, field, invalid):
    valid = {"food_lead_days": 0, "medicine_lead_days": 365, "low_stock_enabled": True, "plan_enabled": False}
    assert client.put("/api/reminder/preferences", json=valid).status_code == 200
    error = client.put("/api/reminder/preferences", json=valid | {field: invalid})
    assert error.status_code == 400 and error.json["error"]["field"] == field
    result = client.get("/api/reminder/preferences").json["data"]
    assert {key: result[key] for key in valid} == valid
