"""食品库存与生命周期。"""
from app.services import stock
from app.services import stock_repository as repository


def list_items(filters):
    return stock.list_items("FOOD", filters)


def get_item(item_id):
    return stock.get_item("FOOD", item_id)


def create_item(payload):
    return stock.save_item("FOOD", payload)


def update_item(item_id, payload):
    return stock.save_item("FOOD", payload, item_id)


def open_item(item_id, payload):
    return stock.open_item("FOOD", item_id, payload)


def process_item(item_id, payload):
    return stock.process_item("FOOD", item_id, payload)


def list_categories(filters):
    return stock.list_categories(filters)


def list_events(item_id):
    return repository.get_events(item_id)


def consume_for_plan(connection, item_id, quantity, calculation_date):
    """在计划调用方事务内扣减并返回 event_id，计划完成与事件一起提交。"""
    return stock.record_action(connection, "FOOD", item_id, {
        "action": "CONSUME", "quantity": quantity, "occurred_date": calculation_date,
    }, calculation_date)
