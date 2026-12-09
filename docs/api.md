# 接口约定

所有接口以 `/api` 开头，字段采用 snake_case。32 个业务接口覆盖库存、风险、提醒、计划与统计。

## 响应

成功使用 HTTP 200/201：

```json
{"ok": true, "data": {"status": "ok"}}
```

计划已被替换时，对历史计划的写请求会返回 HTTP 409。

```json
{"ok": false, "error": {"error_code": "STATE_CONFLICT", "message": "历史计划只读", "field": null}}
```

请求体需要 JSON 对象；数组、null、非法 JSON 会返回 400，非 JSON 内容类型返回 415。未定义的路径返回 404，不支持的方法返回 405。未预期异常返回 500 / `SERVER_ERROR`，详细异常只进入日志。

常见业务错误包括 `VALIDATION_ERROR`、`DATE_ORDER_ERROR`（400）、`NOT_FOUND`（404）、`QUANTITY_EXCEEDED`、`STATE_CONFLICT`（409）。参数类错误的 `field` 指向具体字段，可直接用于定位输入项。重复完成同一个计划项返回 200 与原 `event_id`，`already_completed = true`，不会二次扣减库存。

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

## 计划与统计（planstats）

计划写操作要求目标为当前计划（`daily_plan.is_current = 1`）。对历史计划的写操作返回 409 `STATE_CONFLICT`。药品不参与七日计划。

### POST /api/plans/generate

请求体：`start_date`（必填，不早于计算日）、`daily_capacity`（必填，1—9999）、`scope`（可选，`category_id` / `storage_location` / `item_ids`）、`replace_current`（默认 false）。

- 成功返回 201，`data` 为 `{plan, candidate_count, message}`，`plan` 内含 `plan_id`、周期、每日安排、`unassigned_details` 与 `progress`。
- 没有可安排的批次时仍返回 200，`plan = null`，且不会替换或删除当前计划。
- 已有当前计划且未确认替换 → 409 `STATE_CONFLICT`，`field = "replace_current"`；确认后旧计划降级为历史（`is_current = 0`）但计划项保留，仍可查询。
- 起始日早于计算日 → 400 `DATE_ORDER_ERROR`；容量越界 → 400 `VALIDATION_ERROR`。

### GET /api/plans/current

`data` 为当前计划详情，含 `plan_id`、`start_date`、`end_date`、`daily_capacity`、`potential_waste`、`selection_scope`、`unassigned_details`、`generated_date`、`days[]`（每日 `planned_quantity` / `completed_quantity` / `capacity` / `entries[]`）与 `progress`。无当前计划时 `data = null`，不返回 404。

### GET /api/plans/{plan_id}/entries

计划项列表，每项含 `entry_id`、`item_id`、`name`、`plan_date`、`quantity`、`display_unit`、`entry_status`、`reason`、`event_id`，并附带批次当前余量 `stock_quantity` 与有效截止日 `effective_expiry`，前端不必二次请求。计划不存在 → 404 `NOT_FOUND`。

### POST /api/plans/entries/{entry_id}/action

请求体 `action` 只接受三种值，其他取值 → 400 `VALIDATION_ERROR`（`field = "action"`）。

| action | 附加字段 | 说明 |
| --- | --- | --- |
| `COMPLETE` | — | 同一事务内扣库存并写一条 `CONSUME` 事件；重复提交返回原 `event_id` 且 `already_completed = true`；库存不足 → 409 `QUANTITY_EXCEEDED`；余量为 0 时批次自动归档 |
| `SKIP` | `reason`（可选） | 置为 `SKIPPED`，不扣库存、不计完成份数，并关闭该项提醒 |
| `ADJUST` | `new_date`、`new_quantity` | 新日期须在周期内且不晚于有效截止日（否则 400 `DATE_ORDER_ERROR`）；份数为正整数；目标日容量不足或同批次同日已有计划项 → 409 `STATE_CONFLICT`；不扣库存 |

计划项已跳过或不是 `PENDING` → 409 `STATE_CONFLICT`；计划项不存在 → 404 `NOT_FOUND`。

### POST /api/plans/{plan_id}/reschedule

按各批次当前余量重新分配未完成部分：保留 `COMPLETED` 项并从当日容量中扣除其份数，过去日期容量置 0，未完成项删除后重建（`entry_id` 会变）。返回 `{plan, replaced_entries, assigned_entries}`。被排除的批次（已过期、已归档、无余量、无合法日期）不计入 `potential_waste`；只有“截止日前容量不足”才计入。

### GET /api/summary

`data` 含 `calculation_date`、`food` 与 `medicine`（各含 `in_stock_count`、`near_expiry_count`、`expired_count`、`lead_days`、`detail_query`）、`unread_reminder_count` 和 `today_plan`（`has_plan`、计划项份数、完成率）。库存摘要卡通过 `detail_query` 打开同一条件的明细。未读提醒卡以 `filter=UNREAD` 打开提醒列表。

### GET /api/stats

查询参数：`from`、`to`（缺省最近 7 天）、`item_type`、`category_id`、`level`、`reminder_status`。`data` 含 `range`、`food`（食用/丢弃份数）、`medicine`（按 `groups[].unit` 分组，不同单位不相加）、`stopped_batch_count`、`potential_waste`、`completion`（`completed_quantity` / `total_quantity` / `skipped_quantity` / `completion_rate`）、`reminder`（`total_count`、`resolved_count`、`by_status`、`resolution_rate`）与 `daily[]`（可选趋势图）。

事件汇总和每日趋势使用同一组日期、物品类型、分类与风险等级条件。每一天的 `food` 和 `medicine.groups` 分开记录食品份数和各药品单位的数量。有多种药品单位时，药品合计数字为 null。提醒按触发日期及所选条件统计，计划完成率和潜在浪费按整个当前计划计算。

比率为 0—100 的百分数；分母为 0 时返回 `null`，前端显示“—”，不显示 0%。`from` 晚于 `to` → 400 `DATE_ORDER_ERROR`；`item_type` 非法 → 400 `VALIDATION_ERROR`。


## 业务字段

- 食品建档/修改：name、category_id、quantity、date_kind、production_or_purchase_date、package_expiry；可选 storage_location、storage_condition。开封接口为 opened_date、opened_days；处理接口为 action、quantity、occurred_date 及按操作需要的 reason。
- 药品建档/修改：在基础库存字段上增加固定 display_unit，可选 dosage_form、batch_no、min_stock。开封使用 opened_rule 和按规则需要的 opened_days；领用/停用/处置由 action 决定所需字段。
- 风险配置：item_type、risk_weights、time_window、food_quantity_base、level_thresholds；预览另外传 item_id。
- 提醒查询：filter、item_type、reminder_type；处理为 action、snooze_until；偏好为 food_lead_days、medicine_lead_days、low_stock_enabled、plan_enabled。
- 计划生成：start_date、daily_capacity、scope、replace_current；计划项操作为 action 及需要的 new_date、new_quantity、reason。
- 统计查询：from、to、item_type、category_id、level、reminder_status。

上述仅列协作所需字段，不替代原设计中的范围、条件必填项与业务规则。实现时由各服务校验，不能仅凭数据库字段或本表推定用例已经完成。

`api-routes.json` 是可供测试读取的路由清单。修改接口时同步更新路由、对应小程序服务、清单和测试。
