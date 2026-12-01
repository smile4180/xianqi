# 接口约定

所有接口以 `/api` 开头，字段采用 snake_case。食品、药品、风险和提醒共 25 个接口已实现，计划统计的 7 个接口保留占位。

## 响应

成功使用 HTTP 200/201：

```json
{"ok": true, "data": {"status": "ok"}}
```

计划统计业务占位使用 HTTP 501：

```json
{"ok": false, "error": {"error_code": "NOT_IMPLEMENTED", "message": "当前计划尚未实现", "field": null}}
```

请求体需要 JSON 对象；数组、null、非法 JSON 会返回 400，非 JSON 内容类型返回 415。未定义的路径返回 404，不支持的方法返回 405。未预期异常返回 500 / `SERVER_ERROR`，详细异常只进入日志。

业务接口使用 `VALIDATION_ERROR`、`DATE_ORDER_ERROR`（400）、`NOT_FOUND`（404）、`QUANTITY_EXCEEDED`、`STATE_CONFLICT`（409）。重复完成计划应返回 200 和原 event_id，而不是重复扣减；该计划规则尚未实现。

日期使用 `YYYY-MM-DD`，时间使用 `YYYY-MM-DD HH:mm:ss`。库存列表多项条件取交集，计算日来自服务端统一时钟。

## 接口列表

| 方法 | 路径 | 说明 | 业务包 |
| --- | --- | --- | --- |
| GET | `/api/food/items` | 食品批次列表 | `foodstock` |
| POST | `/api/food/items` | 食品建档 | `foodstock` |
| GET | `/api/food/items/{item_id}` | 食品详情 | `foodstock` |
| PUT | `/api/food/items/{item_id}` | 编辑食品 | `foodstock` |
| POST | `/api/food/items/{item_id}/open` | 食品开封 | `foodstock` |
| POST | `/api/food/items/{item_id}/process` | 食品处理 | `foodstock` |
| GET | `/api/medicine/items` | 药品批次列表 | `medicinestock` |
| POST | `/api/medicine/items` | 药品建档 | `medicinestock` |
| GET | `/api/medicine/items/{item_id}` | 药品详情 | `medicinestock` |
| PUT | `/api/medicine/items/{item_id}` | 编辑药品 | `medicinestock` |
| POST | `/api/medicine/items/{item_id}/open` | 药品开封 | `medicinestock` |
| POST | `/api/medicine/items/{item_id}/action` | 药品处理 | `medicinestock` |
| POST | `/api/risk/refresh` | 风险全量刷新 | `riskeval` |
| POST | `/api/risk/refresh/{item_id}` | 单批次风险刷新 | `riskeval` |
| GET | `/api/risk/snapshots` | 风险列表 | `riskeval` |
| GET | `/api/risk/snapshots/{item_id}` | 风险详情 | `riskeval` |
| GET | `/api/risk/config` | 风险参数查询 | `riskeval` |
| POST | `/api/risk/config` | 保存风险参数 | `riskeval` |
| POST | `/api/risk/config/preview` | 风险参数预览 | `riskeval` |
| GET | `/api/reminders` | 提醒列表 | `remindercenter` |
| POST | `/api/reminders/{reminder_id}/action` | 处理提醒 | `remindercenter` |
| GET | `/api/reminder/preferences` | 提醒偏好查询 | `remindercenter` |
| PUT | `/api/reminder/preferences` | 保存提醒偏好 | `remindercenter` |
| POST | `/api/plans/generate` | 生成计划 | `planstats` |
| GET | `/api/plans/current` | 当前计划 | `planstats` |
| GET | `/api/plans/{plan_id}/entries` | 计划项查询 | `planstats` |
| POST | `/api/plans/entries/{entry_id}/action` | 处理计划项 | `planstats` |
| POST | `/api/plans/{plan_id}/reschedule` | 重新安排计划 | `planstats` |
| GET | `/api/summary` | 首页摘要 | `planstats` |
| GET | `/api/stats` | 处理统计 | `planstats` |
| GET | `/api/categories` | 食品药品类别查询 | `foodstock` |
| GET | `/api/items/{item_id}/events` | 库存事件查询 | `foodstock` |

库存列表、类别和事件的 `data` 为数组；详情为单个批次。库存写接口的 `data` 包含 `item`、`save_result`（批次编号、事件编号、操作后余量和库存状态）和 `refresh_completed`。当刷新未完成时，可重新查询详情；不要重复提交已经成功保存的操作。

库存查询支持 `stock_status`、`date_state`（NORMAL / NEAR / EXPIRED / INFO_REQUIRED），食品支持 `opened=true|false`。按 `level` 查询需要风险模块已刷新当日数据，暂不可用时返回 HTTP 503 / REFRESH_UNAVAILABLE。

风险列表的 `data` 为快照数组。详情包含本次计算的输入、参数版本、T/O/Q/S/H 因子、分项贡献、完整率和前两项解释依据。常规风险分写入 `score`。过期批次的 `status_score` 为 100，`score` 和 `level` 均为 null。风险配置查询返回 `default`、`current` 和已保存的 `versions`。参数预览对同一批次输入返回 `current` 与 `proposed` 两组结果。

提醒列表返回 `items`、全局未读数 `unread_count`、六类可见提醒的数量 `counts_by_type` 和 `calculation_date`。筛选仅作用于 `items`。`ALL` 展示当前可见的提醒，可用 `SNOOZED` 和 `RESOLVED` 查询稍后和已解决记录。每条记录的 `target` 提供批次或计划项的跳转参数，目标已失效时可为 null。单批次风险刷新同步更新该批次的物品提醒，全量刷新还会核对食品计划提醒。

## 业务字段

- 食品建档/修改：name、category_id、quantity、date_kind、production_or_purchase_date、package_expiry；可选 storage_location、storage_condition。开封接口为 opened_date、opened_days；处理接口为 action、quantity、occurred_date 及按操作需要的 reason。
- 药品建档/修改：在基础库存字段上增加固定 display_unit，可选 dosage_form、batch_no、min_stock。开封使用 opened_rule 和按规则需要的 opened_days；领用/停用/处置由 action 决定所需字段。
- 风险配置：item_type、risk_weights、time_window、food_quantity_base、level_thresholds；预览另外传 item_id。
- 提醒查询：filter、item_type、reminder_type；处理为 action、snooze_until；偏好为 food_lead_days、medicine_lead_days、low_stock_enabled、plan_enabled。
- 计划生成：start_date、daily_capacity、scope、replace_current；计划项操作为 action 及需要的 new_date、new_quantity、reason。
- 统计查询：from、to、item_type、category_id、level、reminder_status。

上述仅列协作所需字段，不替代原设计中的范围、条件必填项与业务规则。实现时由各服务校验，不能仅凭数据库字段或本表推定用例已经完成。

`api-routes.json` 是可供测试读取的路由清单。修改接口时同步更新路由、对应小程序服务、清单和测试。计划与统计占位页不会主动请求未实现接口。
