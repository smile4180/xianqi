"""风险与提醒派生数据的唯一刷新编排入口。

顺序契约：固定 calculation_date → 读取已有未处理提醒 → 更新有效期与风险
→ 刷新提醒。风险与提醒不互相回调。本轮只评分一次。
库存保存与该刷新分开提交；保存成功但刷新失败时，必须保留 save_result，
并返回 refresh_completed=false。不得让客户端重复提交已保存的操作。
"""
from contextlib import nullcontext

from app.commonbase.db import transaction


def refresh_derived(item_ids=None, *, calculation_date, connection=None):
    # 延迟导入避免库存服务、路由和派生模块之间形成模块级循环依赖。
    from app.services.remindercenter.service import refresh_reminders
    from app.services.riskeval.service import refresh_risk

    if connection is not None and not connection.in_transaction:
        raise RuntimeError("派生刷新需要使用调用方已开启的写事务")
    with (transaction() if connection is None else nullcontext(connection)) as db:
        risks = refresh_risk(item_ids, calculation_date, db)
        reminders = refresh_reminders(calculation_date, db, item_ids=item_ids)
    return {"calculation_date": calculation_date, "risk_count": len(risks),
            "reminder_count": reminders}

