# 鲜期管家

面向家庭与宿舍的食品、药品库存与期限管理微信小程序。当前可从库存页建档、登记开封、处理库存和查看每批记录，并在计划页生成七日食品处理计划、在统计页回顾处理情况。

依据《系统概要设计说明书》V1.3（2026-10-28）搭建：原生微信小程序（WXML / WXSS / JavaScript）+ Python 3.11 及以上 + Flask 3.1 + SQLite。按单使用者、单份库存设计，不设账号或微信登录。

## 当前范围

- 服务端：应用工厂、配置加载、统一 JSON 响应与异常处理、健康检查、统一时钟、公共校验、数据库连接与事务。
- 数据库：九张表，首次运行或更新本地旧库时执行 `init-db` 补齐分类并保留原有记录。
- 业务接口：食品、药品、分类与事件共 14 个接口；七日计划、首页摘要与处理统计 7 个接口（`planstats`）已实现。风险与提醒接口仍返回 HTTP 501。
- 小程序：库存列表支持组合筛选，详情页可进入建档、编辑、开封、食用、领用、停用、丢弃和历史记录；首页展示今日概览并可跳转统计；计划页支持生成、完成、跳过、调整与按余量重排；统计页按区间与物品类型汇总。
- 工程支持：启动脚本、测试、前端静态检查、依赖清单与协作说明。

库存与事件同事务保存。计划项完成同样在自己的写事务内扣减库存并写入一条消费事件，重复提交返回原 `event_id` 而不重复扣减。风险和提醒模块接入前，保存回执包含 `refresh_completed=false`，详情页显示相应提示。

## 模块与分工

| CSCI | 模块 | 后端目录 | 小程序页面 | 负责人 |
| --- | --- | --- | --- | --- |
| CSCI-1 / CSCI-2 | 食品、药品库存 | `app/services/foodstock`、`app/services/medicinestock` | 库存、建档、详情、记录 | 黄俞富（成员 A） |
| CSCI-3 / CSCI-4 | 风险评估、提醒中心 | `app/services/riskeval`、`app/services/remindercenter` | 风险列表/详情/参数、提醒、我的设置 | 沈玉婷（成员 B） |
| CSCI-5 | 七日计划与统计 | `app/services/planstats` | 首页、计划、统计 | 黄祎珺（成员 C） |
| CSCI-6 | 公共基础 | `app/commonbase` | 公共请求、组件与导航 | 全组 |

各模块边界、事务约定与派生刷新顺序见 [架构与分工](docs/architecture.md)。

## 启动服务

在项目根目录运行。Windows 推荐 PowerShell；下列命令不要求激活虚拟环境。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m flask --app app init-db
.\bin\start.bat
```

已有旧数据库也请先执行一次上述 `init-db` 命令补齐类别。之后可直接运行 `bin\start.bat`，默认服务地址为 `http://127.0.0.1:5000`。

如需课堂联调样例，在空的演示数据库中执行 `.\.venv\Scripts\python.exe -m flask --app app seed-inventory-demo`。该命令按服务端计算日创建食品、药品各 20 批，并拒绝向已有批次的库存重复导入。

```powershell
Invoke-RestMethod http://127.0.0.1:5000/api/health
Invoke-RestMethod http://127.0.0.1:5000/api/summary
```

健康检查的 `implemented_modules` 列出已实现的模块，以及本次运行的计算日期和数据库版本。

Linux / macOS：使用 `python3 -m venv .venv`，后续 Python 路径改为 `.venv/bin/python`，启动使用 `sh bin/start.sh`。

## 打开小程序

1. 在微信开发者工具中导入**仓库根目录**；`project.config.json` 已将小程序目录设为 `miniprogram/`。
2. `touristappid` 只用于本机框架查看。真机预览使用自己有权限的 AppID，通过工具本地项目设置配置，不在仓库写入凭据。
3. 本地 HTTP 调试在开发者工具“本地设置”中按需关闭合法域名校验。仓库默认保持域名校验开启，该调试方式不作为发布配置。
4. 确认服务已启动，打开“首页 → 我的设置 → 检查连接”。
5. 真机访问时按 [部署说明](docs/deployment.md) 配置电脑局域网 IP 与监听地址；手机上的 `127.0.0.1` 不是电脑。

小程序无 npm 依赖，不需要“构建 npm”。当前仅进行了代码和引用的静态检查；微信开发者工具编译、真实 AppID 预览和真机验收仍需在对应环境完成。

## 检查代码

需 Python 开发依赖及 Node.js 18 或以上。

```powershell
.\.venv\Scripts\python.exe -m pytest
node --test tests/client.test.cjs
node bin/check-miniprogram.cjs
.\.venv\Scripts\python.exe bin/smoke.py
```

也可在允许运行 PowerShell 脚本的环境使用 `bin/check.ps1` 执行前三项检查。Python 单元测试使用独立临时数据库。最后一项需要已初始化的运行数据库，只读取数据，在随机本地端口启动临时服务并自动停止。

## 目录

```text
app_server.py             本地服务启动入口
app/
  routes/                 HTTP 接口、统一刷新编排预留入口
  services/
    foodstock/            食品库存与生命周期
    medicinestock/        药品库存与生命周期
    riskeval/             风险评估
    remindercenter/       提醒中心
    planstats/            七日计划与统计（service.py 业务 + repository.py 数据访问）
  commonbase/             连接、事务、时钟、校验、常量、响应及建表 SQL
config/                   默认配置与本机配置示例
db/                       运行数据库及备份位置，不提交数据文件
logs/                     日志预留目录；当前输出至控制台
miniprogram/
  pages/                  四个底部入口及业务页面
  components/             页头、模块占位、加载/错误状态
  services/               与后端对应的接口函数
  utils/                  请求与页面导航
  config/                 服务地址及超时
bin/                      启动、检查脚本
tests/                    公共框架、库存与计划统计测试
docs/                     接口、架构、部署、测试记录与设计文档
```

## 文档

- [详细设计说明书 CSCI-5 七日计划与统计](docs/CSCI-5_七日计划与统计_详细设计.docx)：计划生成算法、执行与重排流程、统计口径、类设计与可追踪性。
- [架构与分工](docs/architecture.md)：模块职责、事务和派生刷新约定。
- [接口说明](docs/api.md)：统一协议、全部接口及占位语义。
- [部署说明](docs/deployment.md)：配置、局域网联调及手工备份恢复。
- [测试记录](docs/verification.md)：设计依据、检查结果和待验证项目。
