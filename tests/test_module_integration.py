"""从实际库存建档到计划完成，核对五个业务模块共同使用的数据。"""


def test_inventory_plan_reminder_and_statistics_share_one_event(app, client):
    assert app.test_cli_runner().invoke(args=["init-db"]).exit_code == 0
    day = client.get("/api/health").json["data"]["calculation_date"]
    categories = client.get("/api/categories").json["data"]
    category_ids = {row["item_type"]: row["category_id"] for row in categories}
    common = {"date_kind": "PURCHASE", "production_or_purchase_date": day, "package_expiry": day,
              "storage_location": "上层", "storage_condition": "依标签存放"}
    food = client.post("/api/food/items", json=common | {
        "name": "牛奶", "category_id": category_ids["FOOD"], "quantity": 2,
    })
    medicine = client.post("/api/medicine/items", json=common | {
        "name": "药品样本", "category_id": category_ids["MEDICINE"], "quantity": 4, "display_unit": "片",
    })
    assert (food.status_code, medicine.status_code) == (201, 201)
    food_id = food.json["data"]["item"]["item_id"]
    medicine_id = medicine.json["data"]["item"]["item_id"]
    snapshots = client.get("/api/risk/snapshots").json["data"]
    assert {row["item_id"] for row in snapshots} == {food_id, medicine_id}

    generated = client.post("/api/plans/generate", json={"start_date": day, "daily_capacity": 2})
    assert generated.status_code == 201
    plan = generated.json["data"]["plan"]
    entry, = plan["entries"]
    assert (entry["item_id"], entry["quantity"]) == (food_id, 2)
    reminders = client.get("/api/reminders?reminder_type=PLAN").json["data"]["items"]
    reminder, = reminders
    target = reminder["target"]
    assert (target["plan_id"], target["entry_id"], target["item_id"]) == (plan["plan_id"], entry["entry_id"], food_id)

    action_url = f"/api/plans/entries/{entry['entry_id']}/action"
    completed = client.post(action_url, json={"action": "COMPLETE"}).json["data"]
    repeated = client.post(action_url, json={"action": "COMPLETE"}).json["data"]
    assert repeated["already_completed"] and repeated["event_id"] == completed["event_id"]
    events = client.get(f"/api/items/{food_id}/events").json["data"]
    assert [event["event_id"] for event in events if event["event_type"] == "CONSUME"] == [completed["event_id"]]
    assert client.get(f"/api/food/items/{food_id}").json["data"]["quantity"] == 0
    assert client.get(f"/api/medicine/items/{medicine_id}").json["data"]["quantity"] == 4
    assert [row["item_id"] for row in client.get("/api/risk/snapshots").json["data"]] == [medicine_id]
    resolved = client.get("/api/reminders?filter=RESOLVED&reminder_type=PLAN").json["data"]["items"]
    assert [row["reminder_id"] for row in resolved] == [reminder["reminder_id"]]
    summary = client.get("/api/summary").json["data"]
    stats = client.get(f"/api/stats?from={day}&to={day}").json["data"]
    assert summary["today_plan"]["completed_quantity"] == stats["food"]["consumed_quantity"] == 2
    assert stats["completion"]["completion_rate"] == 100
