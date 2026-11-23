"""供风险、提醒及计划模块读取库存，不触发派生刷新。"""
from app.commonbase.clock import today
from app.services import stock, stock_repository


def get_batches(item_type="MEDICINE"):
    return stock_repository.select_batches(item_type, today(), {})


def get_events(item_id):
    stock_repository.get_batch(item_id, "MEDICINE")
    return stock_repository.get_events(item_id)


def get_effective_expiry(item_id):
    return stock.effective_expiry(stock_repository.get_batch(item_id, "MEDICINE"))
