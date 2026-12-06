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
