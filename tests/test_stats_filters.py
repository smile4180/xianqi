from app.commonbase.db import transaction
from test_planstats import add_event, make_batch, seeded, today


def test_units_and_filters_apply_to_totals_trends_and_reminders(app, client, seeded):
    with app.app_context(), transaction() as db:
        tablet = make_batch(db, seeded["medicine_category"], "片剂", 8, 20, "MEDICINE", "关注", 30, "片")
        add_event(db, tablet, "TAKE", 2)
        add_event(db, seeded["M"], "TAKE", 1)
        add_event(db, seeded["M"], "STOP", 0)
        add_event(db, seeded["A"], "DISCARD", 3)
        reminder_sql = """INSERT INTO reminder
            (source_kind,source_id,reminder_type,status,triggered_at,triggered_date,message)
            VALUES ('ITEM',?,'NEAR',?,?,?,'测试提醒')"""
        db.executemany(reminder_sql, [(tablet, "READ", today() + " 10:00:00", today()),
                                     (seeded["A"], "UNREAD", today() + " 10:00:00", today())])

    full = client.get("/api/stats").json["data"]
    assert full["medicine"]["taken_quantity"] is None
    assert {r["unit"]: r["taken_quantity"] for r in full["medicine"]["groups"]} == {"盒": 1, "片": 2}
    assert full["daily"][0]["medicine"] == full["medicine"]
    query = {"category_id": seeded["medicine_category"], "item_type": "MEDICINE", "level": "关注",
             "from": today(), "to": today(), "reminder_status": "READ"}
    response = client.get("/api/stats", query_string=query)
    assert response.status_code == 200
    selected = response.json["data"]
    assert selected["medicine"]["groups"] == [{"unit": "片", "taken_quantity": 2, "discarded_quantity": 0}]
    assert selected["daily"][0]["medicine"] == selected["medicine"]
    assert selected["daily"][0]["food"]["discarded_quantity"] == 0
    assert selected["stopped_batch_count"] == 0
    assert selected["reminder"]["by_status"] == {"READ": 1}
    assert client.get("/api/stats", query_string=query | {"category_id": -1}).status_code == 400
