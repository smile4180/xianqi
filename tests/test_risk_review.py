from datetime import date, timedelta

from app.commonbase.db import get_db, transaction
from app.services.riskeval import service


DAY = "2026-11-04"


def batch(kind="FOOD", **changes):
    return {
        "item_id": 1, "item_type": kind, "name": "样例", "category_id": 1, "quantity": 3,
        "display_unit": "份" if kind == "FOOD" else "片", "package_expiry": "2026-11-06",
        "opened_date": "2026-11-01", "opened_days": 30, "opened_rule": "LIMITED",
        "storage_condition": "按包装储存", "storage_location": "橱柜", "min_stock": 0,
        "stock_status": "ACTIVE",
    } | changes


def test_srs_examples_and_precision(app):
    with app.app_context():
        food_cfg = service.default_config("FOOD")
        food = service.calculate(batch(), food_cfg, DAY)
        assert (food["score"], food["level"]) == (63, "预警")
        med = batch("MEDICINE", package_expiry="2026-11-10", quantity=2, min_stock=5, storage_condition="")
        risk = service.calculate(med, service.default_config("MEDICINE"), DAY)
        assert (risk["score"], risk["level"], risk["confidence"]) == (78, "紧急", 88.9)

        # T=7/20、wT=90，精确和 31.5；二进制浮点会把结果降到 31。
        unopened = batch(package_expiry="2026-11-17", opened_date=None)
        risk = service.calculate(unopened, food_cfg | {"time_window": 20, "risk_weights": [90, 10, 0, 0, 0]}, DAY)
        assert risk["score"] == 32


def test_history_and_explanations_use_original_evidence(app):
    with app.app_context():
        records = [
            {"source_kind": "ITEM", "source_id": 1, "status": "SNOOZED", "triggered_date": "2026-11-03"},
            {"source_kind": "ITEM", "source_id": 1, "status": "READ", "triggered_date": "2026-11-01"},
            {"source_kind": "ITEM", "source_id": 1, "status": "RESOLVED", "triggered_date": "2026-10-01"},
            {"source_kind": "ENTRY", "source_id": 1, "status": "UNREAD", "triggered_date": "2026-10-01"},
        ]
        cfg = service.default_config("FOOD") | {"risk_weights": [0, 0, 0, 0, 100]}
        result = service.calculate(batch(), cfg, DAY, records)
        assert result["score"] == 43
        assert result["input_snapshot"]["oldest_triggered_date"] == "2026-11-01"
        assert result["input_snapshot"]["history_days"] == 3

        # 均显示为 0.00 的两个正贡献仍按完整精度列出。
        end = (date.fromisoformat(DAY) + timedelta(days=3649)).isoformat()
        tiny = batch(package_expiry=end, opened_date=None, quantity=1)
        cfg = cfg | {"time_window": 3650, "food_quantity_base": 9999, "risk_weights": [1, 98, 1, 0, 0]}
        result = service._public_result(service.calculate(tiny, cfg, DAY))
        assert [row["factor"] for row in result["explanation"]] == ["T", "Q"]
        assert "3649" in result["explanation"][0]["evidence"]
        assert result["contributions"]["T"] == result["contributions"]["Q"] == 0.0


def test_snapshot_parameters_are_bound_to_calculation_and_preview_is_read_only(app, client):
    assert app.test_cli_runner().invoke(args=["init-db"]).exit_code == 0
    group = client.get("/api/categories?item_type=FOOD").json["data"][0]["category_id"]
    payload = {"name": "样品", "category_id": group, "quantity": 3, "date_kind": "PURCHASE",
               "production_or_purchase_date": "2026-10-01", "package_expiry": "2026-11-06"}
    item_id = client.post("/api/food/items", json=payload).json["data"]["save_result"]["item_id"]
    url = f"/api/risk/snapshots/{item_id}"
    initial = client.get(url).json["data"]
    saved = client.get("/api/risk/config?item_type=FOOD").json["data"]
    cfg = saved["default"] | {"risk_weights": [0, 0, 100, 0, 0]}
    preview = client.post("/api/risk/config/preview", json=cfg | {"item_id": item_id}).json["data"]
    assert preview["current"]["input_snapshot"] == preview["proposed"]["input_snapshot"]
    assert preview["current"]["config"]["risk_weights"] != preview["proposed"]["config"]["risk_weights"]
    assert preview["proposed"]["score"] == 60
    assert client.post("/api/risk/config", json=cfg).json["data"]["model_version"] == "FOOD-v1"
    with app.app_context():
        old = service.get_latest_snapshot(item_id)
        assert old["config"] == initial["config"]
        assert old["model_version"] == old["config"]["model_version"] == "FOOD-default"
        assert get_db().execute("SELECT COUNT(*) FROM risk_config").fetchone()[0] == 1
        with transaction() as conn:
            assert service.refresh_risk([], DAY, conn) == []
    updated = client.get(url).json["data"]
    assert updated["config"]["model_version"] == updated["model_version"] == "FOOD-v1"
    assert updated["score"] == 60
    app.config["DEMO_DATE"] = "2026-11-07"
    expired = client.get(url).json["data"]
    assert (expired["score"], expired["status_score"], expired["level"], expired["factors"]) == (None, 100, None, None)
    assert client.get("/api/risk/snapshots/999999999999999999999999").status_code == 404
