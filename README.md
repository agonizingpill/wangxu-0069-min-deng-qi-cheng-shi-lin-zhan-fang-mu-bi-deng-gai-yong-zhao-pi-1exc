# 民灯期 · 城市临展仿木壁灯改用罩片复测

珠河临展有两个独立物业签域，灯具台账由一名主管和三名展务技师维护。旧 `珠河壁灯罩片换批表.csv` 汇总颜色、试照和验收号。相似颜色的批料容易混领，照度均值掩盖边部，另一签域的实测信号不能用作本户验收。民灯期保存签域灯座、罩料版本及分位预估，与真实同位、同批查验后形成批准记录。所有运行数据为合成演示。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://localhost:18648/health
```

网关 18648、FastAPI 19648、PostgreSQL 18148。同 Python worker、Redis 共五服务。OpenAPI 在 `/openapi.json`，业务在 `backend/domain/`，表在 `backend/migrations/`。本机装依赖并配置 `PROJECT_ID`、`DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后运行 API 与 `python -m core.queue_worker`。seed 有两户灯位、同色和异色罩料、128 组联合参考。MIT License。

通过 `/auth/login` 获取 JWT Bearer。主管 `admin / admin-wangxu-demo` 维护批次及签收。技师 `operator / operator-wangxu-demo` 申请投影区间和实际试装。观察员 `viewer / viewer-wangxu-demo` 核看签台账。

## 展务流程

1. 08:30 取甲户 `LIGHT-A` 3000K、18 mm 间距及两项最低值。
2. 08:45 拿冷色 `SHADE-COOL-1` 试提工单，色温不相符会退回。
3. 09:00 对有效仿木罩料请求侧边可见率与照度三个分位。
4. 09:20 低分位未过门槛的深色样不进入安装。
5. 09:35 用第一批建立换片单，而批次更新后旧单不得签收。
6. 10:00 依据第二批实物罩片在甲户实际试照，确认乙户灯位材料被拒。
7. 10:15 记录原位最低照度与实物罩片号，主管复核验收号后签收本批。

## 纸本讲解场 · 全天曝光额度排灯

纸本展品一天有多场讲解，每场带时长与预约人数；每个灯档给出光通量（lm）与展面照度上限（lux），排灯接口按罩片预估侧边可见率的 P10/P50/P90 分位，**只有低分位 P10 过门槛（默认 0.40）的档才进入可选菜单**，P10 不过线的档（如种子里的 `PAPER-T5`，P10=0.28）整档禁用；任何一场也可以选择**整场熄灯**（零预留）。

全天共用一份曝光额度（单位 lux·分钟），每场预留 = 该档照度上限 × 时长。调度口径（纯内核 `backend/domain/tour_lighting.py`，无数据库依赖）：

1. **保底线**：每场先取最低可用档（T1）保证整场有灯；额度连全部底线都不够时，优先保小场（预约 ≤ 8）的底线，其余场熄灯并记 `off_budget`；没有过线档的场直接 `off_no_usable_tier`。
2. **热门更清楚**：底线之外的余量按清晰度优先级（显式 `priority` > 热门标记/预约人数，热门默认预约 ≥ 20）逐场升到“增量预留买得起”的最高档，热门场优先把纹样照清楚。
3. **公平补升**：仍有余量时按开场时间轮询，每场一次升一档，小场/常规场也能受益。
4. **开场锁档**：`POST /tour-days/{code}/sessions/{session}/lock` 后档位与预留冻结，重锁返回 409，后续重排不再改动已锁场。
5. **散场退余量**：回传实测曝光（`measured_exposure`，或 `avg_lux × lit_minutes`），结算退回 `max(0, 预留 − 实测)`；实测超预留记 `overrun`，退款为 0。
6. **晚到归原场、重试不重复退额**：回调始终按路径上的原场号结算；`report_ref`（或 `Idempotency-Key` 头）在一天内唯一，同一回传重试返回 `duplicate=true` 与原结算，退款事件只写一条；已结算场收到不同编号的迟到记录返回 `already_settled=true`，不二次退额。
7. **腾额度重排**：每次退款落账后自动对所有 `planned`（未开场）场重算分配（可用池 = 额度 − 已锁预留 − 已结算实测），也可显式 `POST /tour-days/{code}/replan`；已锁/已结算场不受影响，响应给出逐场 `changes`。

种子日 `PAPER-DAY-01`（额度 8550）演示完整故事：5 场（含 2 个小场、2 个热门场）、5 档（T5 的 P10 不过线）。初始计划为 TOUR-04（22 人）升到 T2；08:30 小场 TOUR-01 锁 T1（预留 1200），实测 720 退回 480；自动重排后最热门的 TOUR-02（34 人，60 分钟）由 T1 升到 T2（预留 3600）。

接口（全部需 Bearer 登录；读接口任意角色，写接口 `operator`/`admin`；请求体为宽松 JSON，字段支持 `quota/budget/exposure_quota`、`booked_count/预约人数`、`lux_cap/展面照度上限`、`visibility_p10/p10`、`start_at:"HH:MM"` 等别名）：

| 流程 | 请求 |
|---|---|
| 建日（可内嵌 `tiers` 与 `sessions`，建完即出初始计划） | `POST /tour-days`（别名 `POST /tours`） |
| 列日 / 查日（台账、各场状态、结算、重排事件） | `GET /tour-days`、`GET /tour-days/{code}`（别名 `/tours`、`/tours/{code}`） |
| 查计划 / 额度台账 | `GET /tour-days/{code}/plan`、`GET /tour-days/{code}/ledger` |
| 追加档 / 追加场（追加场触发重排） | `POST /tour-days/{code}/tiers`、`POST /tour-days/{code}/sessions` |
| 开场锁档 | `POST /tour-days/{code}/sessions/{session}/lock`（别名 `/lock-tier`、`/start`、`/open`） |
| 回传实测曝光（幂等退款 + 自动重排） | `POST /tour-days/{code}/sessions/{session}/measurement`（别名 `/measurements`、`/report`、`/reports`、`/settle`、`/settlements`、`/exposure`、`/callback`；支持 `Idempotency-Key` 头） |
| 用腾出额度重排未开场灯 | `POST /tour-days/{code}/replan`（别名 `/reschedule`、`/reallocate`、`/replanning`） |

表在 `backend/migrations/050_tour_lighting.sql`（`tour_days/tour_tiers/tour_sessions/tour_measurement_reports/tour_refund_events/tour_replan_events`，退款与回传按 `(day_code, report_ref)` 唯一约束兜底），持久化与行锁状态机在 `domain/tour_ledger.py`，路由在 `domain/tour_routes.py`；纯内核另以 `domain/tours.py`、`domain/exposure.py`、`domain/schedule.py`、`domain/lighting_plan.py`、`domain/sessions.py`、`domain/budget.py`、`domain/lighting.py`、`domain/tour_schedule.py` 等别名模块导出。测试：`cd backend && python -m pytest tests/`（22 条内核规则测试无依赖；6 条 HTTP+PostgreSQL 集成测试在数据库不可达时自动 skip）。

算法对透光、雾度、边圈、灯架间距与光源测量分别拟合可见率和最低照度的梯度提升分位回归。返回按分位单调排序的 P10、P50、P90 情景和样本摘要。两项 P10 都过性能门槛才立单，现场两项实测继续核对。灯座规格枚举和批次状态在 `fixtures.py`、`shades.py`、`orders.py` 和迁移定义。

## 目录结构

```text
├── backend/                 FastAPI 应用、业务处理和后台任务
│   ├── main.py              应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile           构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt     Python 依赖清单
│   ├── core/                运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py        读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py   登录和身份查询接口
│   │   ├── jobs.py          后台任务入队与状态查询
│   │   └── queue_worker.py  从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/              灯具签域、罩片批次、照度估计和换装验收
│   │   ├── routes.py        业务 API 的路由入口
│   │   ├── fixtures.py      管理灯座实物和物业签域
│   │   ├── quantile_fit.py  用分位回归估算罩片照度
│   │   ├── witnesses.py     登记与实物位置和批次绑定的检查证据
│   │   ├── releases.py      复核同签域证据并登记换装放行
│   │   ├── tasks.py         为 worker 注册本项目的异步任务
│   │   └── seed.py          准备业务演示数据
│   ├── migrations/          按编号执行的 PostgreSQL 迁移，覆盖签域灯座、罩片批次、照度分位和放行
│   │   └── 001_core.sql     创建账号、审计事件和任务队列表
│   └── scripts/             演示环境初始化命令
│       └── seed_demo.py     初始化演示账号并导入业务样例
├── gateway/                 Nginx 网关配置
│   └── default.conf         转发 HTTP 请求到 API，并限制登录频率
├── .env.example             本地启动所需的环境变量示例
└── docker-compose.yml       编排网关、API、worker、PostgreSQL 与 Redis
```
