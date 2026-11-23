"""药品库存与生命周期。"""
from app.services import stock
from app.services import stock_repository as repository


def list_items(filters):
    return stock.list_items("MEDICINE", filters)


def get_item(item_id):
    return stock.get_item("MEDICINE", item_id)


def create_item(payload):
    return stock.save_item("MEDICINE", payload)


def update_item(item_id, payload):
    return stock.save_item("MEDICINE", payload, item_id)


def open_item(item_id, payload):
    return stock.open_item("MEDICINE", item_id, payload)


def process_item(item_id, payload):
    return stock.process_item("MEDICINE", item_id, payload)
