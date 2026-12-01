from app.commonbase.db import get_db, transaction


def setup_categories(app):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["init-db"]).exit_code == 0
    with app.app_context():
        rows = get_db().execute("SELECT category_id,item_type FROM category_rule ORDER BY category_id").fetchall()
    return {kind: next(row["category_id"] for row in rows if row["item_type"] == kind)
            for kind in ("FOOD", "MEDICINE")}


def create(client, categories, kind="FOOD", **overrides):
    body = {"name": "牛奶" if kind == "FOOD" else "感冒药", "category_id": categories[kind],
            "quantity": 2, "date_kind": "PURCHASE", "production_or_purchase_date": "2026-10-01",
            "package_expiry": "2026-11-06", "storage_location": "冰箱",
            "storage_condition": "冷藏"}
    if kind == "MEDICINE":
        body |= {"display_unit": "片", "min_stock": 3, "batch_no": "M1", "dosage_form": "片剂"}
    response = client.post(f"/api/{kind.lower()}/items", json=body | overrides)
    assert response.status_code == 201, response.json
    return response.json["data"]["item"]


def test_risk_refresh_calculates_explainable_snapshot(app, client):
    groups = setup_categories(app)
    item = create(client, groups, quantity=5, storage_condition="")
    response = client.get(f"/api/risk/snapshots/{item['item_id']}")
    assert response.status_code == 200, response.json
    data = response.json["data"]
    assert data["data_state"] == "READY"
    assert data["factors"] == {"T": 0.7143, "O": 0.0, "Q": 1.0, "S": 1.0, "H": 0.0}
    assert data["contributions"] == {"T": 35.71, "O": 0.0, "Q": 20.0, "S": 10.0, "H": 0.0}
    assert data["score"] == 66 and data["level"] == "预警"
    assert [entry["factor"] for entry in data["explanation"]] == ["T", "Q"]
    listing = client.get("/api/risk/snapshots?item_type=FOOD&level=预警").json["data"]
    assert [entry["item_id"] for entry in listing] == [item["item_id"]]


def test_expired_and_unknown_opened_medicine_have_no_normal_score(app, client):
    groups = setup_categories(app)
    expired = create(client, groups, package_expiry="2026-11-03")
    medicine = create(client, groups, "MEDICINE", package_expiry="2026-12-30")
    response = client.post(f"/api/medicine/items/{medicine['item_id']}/open",
                           json={"opened_date": "2026-11-01", "opened_rule": "UNKNOWN"})
    assert response.status_code == 200
    expired_risk = client.get(f"/api/risk/snapshots/{expired['item_id']}").json["data"]
    info_risk = client.get(f"/api/risk/snapshots/{medicine['item_id']}").json["data"]
    assert (expired_risk["data_state"], expired_risk["score"]) == ("EXPIRED", None)
    assert (info_risk["data_state"], info_risk["score"]) == ("INFO_REQUIRED", None)


def test_risk_config_validation_version_and_preview(app, client):
    groups = setup_categories(app)
    item = create(client, groups)
    default = client.get("/api/risk/config?item_type=FOOD").json["data"]["current"]
    assert default["risk_weights"] == [50, 15, 20, 10, 5]
    invalid = client.post("/api/risk/config", json={"item_type": "FOOD", "risk_weights": [1, 2, 3, 4, 5],
                                                        "time_window": 7, "food_quantity_base": 5,
                                                        "level_thresholds": [25, 50, 75]})
    assert invalid.status_code == 400 and invalid.json["error"]["field"] == "risk_weights"
    config = {"item_type": "FOOD", "risk_weights": [60, 10, 15, 10, 5], "time_window": 10,
              "food_quantity_base": 4, "level_thresholds": [20, 45, 70]}
    saved = client.post("/api/risk/config", json=config)
    assert saved.status_code == 200 and saved.json["data"]["model_version"] == "FOOD-v1"
    preview = client.post("/api/risk/config/preview", json=config | {"item_id": item["item_id"]})
    assert preview.status_code == 200
    assert preview.json["data"]["current"]["score"] == preview.json["data"]["proposed"]["score"]


def test_reminders_deduplicate_read_snooze_resolve_and_retrigger(app, client):
    groups = setup_categories(app)
    item = create(client, groups, package_expiry="2026-11-03")
    first = client.get("/api/reminders").json["data"]
    assert first["unread_count"] == 1
    reminder = first["items"][0]
    assert reminder["reminder_type"] == "EXPIRED"
    assert client.get("/api/reminders").json["data"]["unread_count"] == 1
    read = client.post(f"/api/reminders/{reminder['reminder_id']}/action", json={"action": "READ"})
    assert read.json["data"]["status"] == "READ"
    assert client.post(f"/api/reminders/{reminder['reminder_id']}/action",
                       json={"action": "SNOOZE", "snooze_until": "2026-11-05"}).status_code == 409
    client.post(f"/api/food/items/{item['item_id']}/process",
                json={"action": "DISCARD", "occurred_date": "2026-11-04", "quantity": 2, "reason": "过期"})
    resolved = client.get("/api/reminders?filter=RESOLVED").json["data"]["items"]
    assert len(resolved) == 1 and resolved[0]["status"] == "RESOLVED"


def test_low_stock_snooze_and_preferences(app, client):
    groups = setup_categories(app)
    medicine = create(client, groups, "MEDICINE", package_expiry="2026-12-30", quantity=2, min_stock=3)
    data = client.get("/api/reminders?item_type=MEDICINE").json["data"]
    low = next(row for row in data["items"] if row["reminder_type"] == "LOW_STOCK")
    snoozed = client.post(f"/api/reminders/{low['reminder_id']}/action",
                          json={"action": "SNOOZE", "snooze_until": "2026-11-05"})
    assert snoozed.status_code == 200 and snoozed.json["data"]["status"] == "SNOOZED"
    assert client.get("/api/reminders").json["data"]["items"] == []
    assert client.get("/api/reminders?filter=SNOOZED").json["data"]["items"][0]["source_id"] == medicine["item_id"]
    payload = {"food_lead_days": 1, "medicine_lead_days": 5,
               "low_stock_enabled": False, "plan_enabled": False}
    saved = client.put("/api/reminder/preferences", json=payload)
    assert saved.status_code == 200
    assert {key: saved.json["data"][key] for key in payload} == payload
    assert client.get("/api/reminders?filter=RESOLVED").json["data"]["items"]


def test_refresh_is_atomic_when_reminder_write_fails(app, client, monkeypatch):
    groups = setup_categories(app)
    create(client, groups)
    with app.app_context(), transaction() as connection:
        connection.execute("DELETE FROM risk_snapshot")
        connection.execute("DELETE FROM reminder")
    from app.services.remindercenter import service as reminders
    original = reminders.refresh_reminders

    def fail(calculation_date, connection, item_ids=None):
        original(calculation_date, connection, item_ids=item_ids)
        raise RuntimeError("failure after reminder writes")

    monkeypatch.setattr(reminders, "refresh_reminders", fail)
    response = client.post("/api/risk/refresh")
    assert response.status_code == 500
    with app.app_context():
        assert get_db().execute("SELECT count(*) FROM risk_snapshot").fetchone()[0] == 0
        assert get_db().execute("SELECT count(*) FROM reminder").fetchone()[0] == 0


def test_partial_refresh_does_not_wake_another_batch_with_yesterdays_snapshot(app, client):
    categories = setup_categories(app)
    near = create(client, categories, package_expiry="2026-11-06")
    other = create(client, categories, package_expiry="2026-12-30")
    reminder = client.get("/api/reminders").json["data"]["items"][0]
    assert reminder["source_id"] == near["item_id"]
    url = f"/api/reminders/{reminder['reminder_id']}/action"
    response = client.post(url, json={"action": "SNOOZE", "snooze_until": "2026-11-05"})
    assert response.status_code == 200

    app.config["DEMO_DATE"] = "2026-11-05"
    assert client.post(f"/api/risk/refresh/{other['item_id']}").status_code == 200
    with app.app_context():
        row = get_db().execute("""SELECT s.calculation_date, r.status FROM reminder r
            JOIN risk_snapshot s ON s.item_id=r.source_id WHERE r.reminder_id=?""",
            (reminder["reminder_id"],)).fetchone()
        assert tuple(row) == ("2026-11-04", "SNOOZED")
    reloaded = client.get("/api/reminders").json["data"]["items"][0]
    assert reloaded["reminder_id"] == reminder["reminder_id"]
    assert reloaded["status"] == "UNREAD"
