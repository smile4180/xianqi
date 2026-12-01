# 框架与开发约定

客户端仅负责交互与展示，HTTP 路由解析参数、调用服务并组装响应；业务规则归属各 `services` 包，SQL 放在对应 `repository.py`。公共能力集中于 `app/commonbase/`。框架采用 Flask 应用工厂及 Blueprint，参见 [Flask 官方应用工厂说明](https://flask.palletsprojects.com/en/stable/patterns/appfactories/)。

## 模块边界

| 模块 | 后端目录 | 小程序入口 | 后续责任 |
| --- | --- | --- | --- |
| CSCI-1 | `services/foodstock` | 库存食品页、批次表单和详情、记录 | 成员 A；食品生命周期与共享类别/事件查询 |
| CSCI-2 | `services/medicinestock` | 库存药品页、批次表单和详情、记录 | 成员 A；药品生命周期 |
| CSCI-3 | `services/riskeval` | 风险列表、详情、参数 | 成员 B；评分、分级和版本 |
| CSCI-4 | `services/remindercenter` | 提醒、我的设置 | 成员 B；提醒、去重与偏好 |
| CSCI-5 | `services/planstats` | 首页、计划、统计 | 成员 C；食品计划与统计 |
| CSCI-6 | `commonbase` | 公共请求、组件与导航 | 全组；框架基础能力 |

食品与药品各有 service 入口。共用的批次操作和参数化 SQL 分别位于 `app/services/stock.py` 和 `stock_repository.py`。两个库存包的 repository 提供批次、有效期和事件的内部读取接口。

公共校验通过抛出带字段信息的 `ApiError` 终止当前请求，外层统一转为文档要求的错误 JSON。这是对文档中“返回是否通过、错误字段和原因”的 Python 实现方式，避免调用方忘记检查校验结果。

## 数据和事务

九张表结构位于 `app/commonbase/schema.sql`。JSON 以 TEXT 保存，日期使用 `YYYY-MM-DD`，时间使用 `YYYY-MM-DD HH:mm:ss`。每个连接启用外键，`PRAGMA user_version=1` 标识当前结构。

数据库初始化是显式 CLI 操作。重复执行保留已有记录；遇到未知结构拒绝覆盖。普通启动以 `mode=rw` 打开现有文件，路径错误不会悄悄创建新数据库。后续表结构变更应增加版本及明确迁移脚本，不能修改原建表 SQL 后要求用户重建已有数据。

```python
from app.commonbase.db import execute, transaction

# 仅展示事务调用方式，不代表已实现的业务用例。
with transaction() as connection:
    execute("UPDATE item_batch SET quantity=? WHERE item_id=?",
            (new_quantity, item_id), connection=connection)
    # 调用其他模块写入事件或计划状态时传入同一个 connection。
```

事务由最外层发起方提交；内部函数不得自行 commit、另开事务或通过 HTTP 调用另一个业务模块。数据库异常会回滚整个短事务。SQL 值必须参数化。表名和列名只能来自代码白名单，不能拼接用户输入。

库存模块校验日期、分类、开封规则、单位和扣减上限。数据库外键及唯一索引约束批次事件关系、当前配置、计划和提醒的唯一性。

## 时钟与刷新

所有业务日期通过 `clock.today()` 获取；同一请求第一次读取后固定，避免跨午夜导致本轮计算不一致。`clock.now()` 始终返回指定时区的真实时间。演示日期仅来自部署配置，不允许客户端覆盖。

`routes/refresh.py` 先依据本轮开始时已有的未处理提醒更新风险快照，再更新提醒。两步使用同一计算日和写事务，失败时一起回滚。单批次刷新仅处理该批次的风险和物品提醒，全量刷新另外核对计划待办。提醒偏好与按新偏好生成的提醒共用一次提交。库存操作先独立提交，客户端可凭回执中的事件编号确认保存结果。

计划模块完成计划项时，在自己的写事务内调用 `foodstock.service.consume_for_plan(connection, item_id, quantity, calculation_date)`，将返回的事件编号写入计划项后统一提交。直接从库存页扣减时，详情提示用户核对当前计划中的待执行项。

## 小程序边界

页面通过 `services/*.js` 调用接口，不直接拼接服务地址或重复封装 `wx.request`。请求层保留错误码、字段名和 HTTP 状态，不自动重试写入。公共状态组件由页面决定何时展示，不在请求层强制弹窗。

库存列表按真实批次编号打开详情、编辑和历史；保存后重新读取服务端库存。

## 后续接入顺序

1. 库存、风险和提醒已经接入；计划统计模块继续从设计说明书确认字段，替换 `planstats` 包中的用例占位。
2. 计划生成读取已刷新的风险快照，计划完成在自己的写事务内复用库存扣减入口，提交后再走统一派生刷新。
3. 实现计划统计用例时新增业务测试，并将对应的 501 占位测试调整为真实成功、失败和重复提交用例。
4. 使用 `init-db` 补齐分类，`seed-inventory-demo` 可在独立空库生成联调批次。
5. 完成后用真实 AppID 和手机验收导航、网络、重复操作与布局。当前测试不能作为业务验收或性能承诺。

