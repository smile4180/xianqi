"""库存分类及可选的课程联调样例。"""
from datetime import date, timedelta

import click
from flask.cli import with_appcontext

from app.commonbase.clock import today
from app.commonbase.db import transaction
from app.services import stock_repository as repo
from app.services.stock import effective_expiry, fields, record_action

CATEGORIES = (
    ("FOOD", "演示食品", 3), ("FOOD", "乳制品", None), ("FOOD", "粮食", None),
    ("FOOD", "果蔬", None), ("FOOD", "其他食品", None), ("MEDICINE", "常备药品", None),
    ("MEDICINE", "外用药品", None), ("MEDICINE", "其他药品", None),
)


def seed_categories(db):
    db.executemany("""INSERT INTO category_rule(item_type,category_name,default_opened_days)
        VALUES (?,?,?) ON CONFLICT(item_type,category_name) DO NOTHING""", CATEGORIES)


@click.command("seed-inventory-demo")
@with_appcontext
def seed_demo():
    """向空库存一次性写入食品、药品各 20 批联调数据。"""
    day = date.fromisoformat(today())
    with transaction() as db:
        if db.execute("SELECT 1 FROM item_batch LIMIT 1").fetchone():
            raise click.ClickException("已有库存，未导入样例。请选择独立的空演示数据库。")
        seed_categories(db)
        for kind in ("FOOD", "MEDICINE"):
            categories = repo.get_categories(kind)
            for i in range(20):
                origin = (day - timedelta(days=10)).isoformat()
                data = {"name": ("样例食品" if kind == "FOOD" else "样例药品") + str(i // 2 + 1),
                        "category_id": categories[i % len(categories)]["category_id"],
                        "display_unit": "片", "quantity": i % 8 + 1, "date_kind": "PURCHASE",
                        "production_or_purchase_date": origin,
                        "package_expiry": (day + timedelta(days=i - 2)).isoformat()}
                values = fields(kind, data, {}, db)
                item_id = repo.save_batch(db, values)
                repo.add_event(db, item_id, "IN", values["quantity"], origin)
                if i % 3 == 0:
                    rule = "UNKNOWN" if kind == "MEDICINE" else "LIMITED"
                    opened = {"opened_rule": rule, "opened_days": 3 if rule == "LIMITED" else None,
                              "opened_date": day.isoformat()}
                    opened["effective_expiry"] = effective_expiry(values | opened)
                    repo.save_batch(db, opened, item_id)
                    repo.add_event(db, item_id, "OPEN", 0, day.isoformat())
                if kind == "MEDICINE" and i == 1:
                    record_action(db, kind, item_id, {"action": "STOP", "reason": "演示停用",
                                  "occurred_date": day.isoformat()}, day.isoformat())
    click.echo("已导入 20 个食品批次和 20 个药品批次。")
