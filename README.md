# abyss-score · 深渊成绩管理

面向《忍者必须死 3》深渊家族的每周成绩、丢符记录与符数推断管理系统。

## 1. 项目简介

`abyss-score` 解决的是深渊家族每周手工作业的问题：官方战报是一张 xlsx，队长还要单独提交本队成员的丢符层数，管理员需要把两份数据对齐、去符重算、统计每周成绩，并判断下周大概要准备多少符。

系统按周维护赛季与轮次，接收官方战报和队长填写的丢符表，计算去符后的有效伤害与名次，输出完整成绩、深渊表和后 15 名预警；同时基于历史数据反推每层满员伤害，给出本周最高层、逐层次数/补符方案和总符预估。

使用角色分三类：

| 角色 | 入口 | 主要用途 |
| --- | --- | --- |
| 管理员 | `/admin` | 密码登录换取 token；成员/小队/赛季维护、战报与丢符表上传、成绩计算、丢符统计、符数推断 |
| 队长 | `/admin` | 选择自己的小队号，填写本队成员丢符层数、查看成绩与深渊表；沿用 `squad_no` 参数，不签发 token |
| 队员 | `/member` | 公开查看本周成绩、深渊表和个人历史（隐藏丢符细节） |

> 管理端已接入最小 token 鉴权；队长端仍按 `squad_no` 开放。具体边界见「管理端鉴权与身份边界」。

## 2. 管理端鉴权与身份边界

### 2.1 登录与 token

- `POST /api/admin/login`：校验 `ABYSS_ADMIN_PASSWORD`，成功返回带过期时间的 HMAC token。
- token 使用 `ABYSS_AUTH_SECRET` 签名，有效期由 `ABYSS_TOKEN_TTL_SECONDS` 控制（默认 12 小时）；两者都只从环境变量读取。
- 管理端接口需要携带 `Authorization: Bearer <token>`；下载类链接无法设置请求头，允许用 `?token=` 兜底。
- token 无状态，服务重启后仍可校验；修改 `ABYSS_AUTH_SECRET` 会使已签发的 token 全部失效。
- 前端把 token 存在 `localStorage` 的 `abyss_admin_token`，管理端请求自动加请求头；遇到 401 会清除 token 并跳回 `/admin/select`。
- 未配置 `ABYSS_AUTH_SECRET` 时，登录接口返回 503，无法签发 token。

### 2.2 接口边界

需要 token 的接口主要包括：成员/小队/赛季写操作、Boss 名单维护、战报上传、丢符表导入、丢符统计、后 15 名预警、层配置、符数推断、大多数导出接口，以及推断记录查询。

仍保持开放的接口主要包括：

| 接口 | 用途 |
| --- | --- |
| `GET /api/admin/identity/info` | 身份选择页说明 |
| `POST /api/admin/login`、`POST /api/admin/verify-password` | 登录与旧版密码校验 |
| `GET /api/admin/members` | 成员列表（填写丢符表需要） |
| `POST/GET /api/admin/talisman-loss` | 队长提交/查询本队丢符层数 |
| `GET /api/admin/round-roster` | 轮次名单 |
| `GET /api/admin/results/full`、`GET /api/admin/results/abyss-table` | 完整成绩与深渊表查询 |
| `POST /api/admin/results/recompute` | 成绩重算 |
| `GET /api/admin/export/abyss-table`、`GET /api/admin/export/abyss-table-image` | 公开版深渊表导出 |

这说明当前鉴权是**管理端单密码 + token**，不是完整的用户体系：

- 管理员登录后访问受保护接口。
- 队长端不签发 token，仍通过 `squad_no` 参数限定小队范围；后端对队长身份没有强制校验。
- 部署到公网时建议在 nginx 层启用 HTTPS，因为 Bearer token 会随请求头发送；CORS 目前仍为开放配置。

## 3. 功能模块

| 模块 | 前端入口 | 功能说明 |
| --- | --- | --- |
| 成员管理 | `/admin/roster` | 维护成员 UID、当前昵称、所属小队和队内序号；支持名单导入、名单同步、昵称确认、设置/取消队长 |
| 小队管理 | `/admin/squads` | 维护 0–9 号小队及可选别名 |
| 战报上传 | `/admin/upload` | 上传官方深渊战报 xlsx；按 UID 主匹配、昵称模糊匹配，未匹配成员可自动建为“未分配小队”，昵称不一致会标记待确认 |
| 丢符层数填写 | `/admin/loss` | 按轮次逐人填写丢符层数，`0` 表示未丢符；支持队长按小队提交，也支持 xlsx 导入 |
| 丢符统计 | `/admin/loss-stats` | 生成“小队 × 56–75 层”的丢符人数矩阵和合计行，展示各层 Boss、血量、挑战次数；支持 CSV / PNG 导出 |
| 完整成绩 | `/admin/full` | 查看去符后的有效伤害、去符名次、名次变化等完整成绩 |
| 深渊表 | `/admin/table`、`/table` | 管理端显示完整深渊表，队员端为公开版（隐藏丢符细节）；按小队分块并展示平均排名，支持图片 / CSV 导出 |
| 后 15 名预警 | `/admin/bottom15` | 按轮次标出成绩后 N 名（默认 15，可通过环境变量调整），用于劝退/帮扶预警 |
| 符数推断 · 本周 | `/admin/forecast` | 查看当前轮次的最高层、总符数、总耗时、失败次数（已用 / 目标 4 / 差距）及置信度；锁定期内显示提示并禁止重跑 |
| 符数推断 · 逐层方案 | `/admin/forecast/layers` | 查看每层的 1 / 1.5 / 2 次方案、所需补符、耗时、预算余量和最终推荐 |
| 符数推断 · 规则配置 | `/admin/forecast/settings` | 修改符预算、失败上限/目标次数、总时长/最后进场预留、高层起点/耗时、最高层、高消耗策略、top2 折算和锁定期，并保留变更日志 |
| 推断记录（API） | `GET /api/admin/forecast/records` | 按 `week_key` / `round_id` 查询历史推断记录；每次运行新增草稿记录，不覆盖历史 |

后端另外提供 CLI：

```bash
cd backend
python forecast_cli.py check      # 数据体检
python forecast_cli.py seed       # 写入赛季强度、属性回填、Boss 匹配
python forecast_cli.py backtest   # walk-forward 回测
python forecast_cli.py forecast --round-id <round-id>
python forecast_cli.py outcome --round-id <round-id>
python forecast_cli.py selftest
```

## 4. 技术栈与版本

以下为当前开发环境实测版本；`requirements.txt` / `package.json` 中使用的是版本下限或区间约束。

### 后端

| 组件 | 版本 |
| --- | --- |
| Python | 3.14.6 |
| FastAPI | 0.141.1 |
| SQLAlchemy | 2.0.51 |
| Alembic | 1.20.0 |
| PyMySQL | 2.2.8 |
| Uvicorn | 0.40.0 |
| Pydantic | 2.13.4 |
| pandas | 3.0.3 |
| MySQL | 8.0.46 |
| openpyxl | >= 3.1 |
| Pillow | >= 10.0 |

### 前端

| 组件 | 版本 |
| --- | --- |
| Node.js | 24.19.0 |
| npm | 11.17.0 |
| Vue | 3.5.43 |
| Vue Router | 4.6.4 |
| Pinia | 2.3.1 |
| Element Plus | 2.14.6 |
| Vite | 5.4.21 |
| @vitejs/plugin-vue | 5.2.4 |
| axios | 1.20.0 |

## 5. 目录结构

```text
abyss-score/
├── backend/
│   ├── app/
│   │   ├── api/routers/          # admin / common / member 三组接口
│   │   ├── core/                 # 配置读取、数据库连接、HMAC token 鉴权
│   │   ├── models/               # SQLAlchemy ORM 模型
│   │   ├── schemas/              # Pydantic 请求/响应模型
│   │   └── services/             # 战报解析、成绩计算、丢符统计、符数推断等业务逻辑
│   │       └── talisman_forecast/  # 样本筛选、D1 反推、DP、解释器扩展点
│   ├── alembic/                  # 数据库迁移
│   ├── init_db.py                # 首次建库、建表、灌入初始数据
│   ├── forecast_cli.py           # 符数推断命令行
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── views/admin/          # 管理端页面（含符数推断三个页面）
│   │   ├── views/member/         # 队员端页面
│   │   ├── layouts/              # 管理端 / 队员端布局
│   │   ├── components/           # 管理端侧边菜单等公共组件
│   │   ├── router/               # 前端路由与身份守卫
│   │   ├── stores/               # Pinia 状态
│   │   └── api.js                # axios 接口封装（含 token 注入）
│   ├── vite.config.js            # dev server 与 /api 代理
│   └── package.json
├── data/                         # 符伤害对照表等静态数据
├── deploy/                       # nginx 配置示例
├── docs/                         # 推断设计、回测报告、功能方案
└── .env.example                  # 环境变量模板
```

## 6. 快速开始

### 6.1 前置环境

- Python 3.14.x
- Node.js 24.x 与 npm 11.x
- MySQL 8.0.x

### 6.2 准备数据库

使用具备建库权限的账号执行（密码用占位符替换）：

```sql
CREATE DATABASE abyss_score
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE USER 'abyss'@'localhost' IDENTIFIED BY '<db-password>';
GRANT ALL PRIVILEGES ON abyss_score.* TO 'abyss'@'localhost';
FLUSH PRIVILEGES;
```

### 6.3 启动后端

在项目根目录复制环境变量模板，并填写数据库信息：

```powershell
Copy-Item .env.example .env
```

至少填写数据库相关项和 `ABYSS_ADMIN_PASSWORD`；要使用管理端登录，还必须设置 `ABYSS_AUTH_SECRET`，否则登录接口会返回 503。

安装依赖并初始化数据库：

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 首次使用：建库、建表，并灌入符伤害对照表和 0–9 号小队
python init_db.py

# init_db.py 已按当前模型建好全部表，将迁移版本对齐到最新
alembic stamp head
```

已有库升级/补列时，执行幂等的初始化命令（只补缺，不重建）：

```powershell
cd backend
python -m app.bootstrap_schema
```

> 后端启动默认不执行任何 DDL。旧库上线前请先跑上面的初始化命令；本地开发若想启动时自动补齐，可设置 `ABYSS_AUTO_MIGRATE=true`，启动时会先获取 MySQL 咨询锁 `abyss_schema`，拿不到锁就跳过并打日志。

启动 API 服务：

```powershell
cd backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- 健康检查：`http://127.0.0.1:8000/health`
- 接口文档：`http://127.0.0.1:8000/docs`
- API 前缀：`/api/common/*`、`/api/admin/*`、`/api/member/*`

### 6.4 启动前端

```powershell
cd frontend
npm install
npm run dev
```

- 开发地址：`http://127.0.0.1:5173`
- Vite 已配置代理：前端 `/api` 请求转发到 `http://127.0.0.1:8000`（见 `frontend/vite.config.js`）
- 管理端：`http://127.0.0.1:5173/admin`
- 队员端：`http://127.0.0.1:5173/`

## 7. 环境变量

在项目根目录创建 `.env`（已被 `.gitignore` 忽略）。以下只列键名与占位值：

```dotenv
# 数据库
ABYSS_DB_HOST=127.0.0.1
ABYSS_DB_PORT=3306
ABYSS_DB_USER=<db-user>
ABYSS_DB_PASSWORD=<db-password>
ABYSS_DB_NAME=abyss_score

# 管理端密码（用于 POST /api/admin/login）
ABYSS_ADMIN_PASSWORD=<admin-password>

# 管理端 token 签名密钥（必填；修改后已签发 token 全部失效）
ABYSS_AUTH_SECRET=<long-random-secret>

# token 有效期（秒），默认 12 小时
ABYSS_TOKEN_TTL_SECONDS=43200

# 启动时是否执行建表/补列，生产保持 false
ABYSS_AUTO_MIGRATE=false

# 高消耗层策略：prefer_talisman | prefer_attempts
ABYSS_HIGH_COST_MODE=prefer_talisman

# Qwen / OpenAI 兼容网关（扩展点预留，当前代码不会调用）
QWEN_BASE_URL=https://<your-openai-compatible-gateway>/v1
QWEN_API_KEY=<your-api-key>
```

可选键（有默认值，通常无需配置）：

- `ABYSS_BOTTOM_N`：后 N 名预警，默认 `15`
- `ABYSS_LAYER_MIN` / `ABYSS_LAYER_MAX`：深渊层范围，默认 `56` / `75`
- `ABYSS_AUTO_MIGRATE`：启动时是否执行表结构初始化，默认 `false`；生产请用一次性命令

> 锁定期不是环境变量，配置保存在 `forecast_settings` 表，可在规则配置页修改。
>
> 不要提交真实密码、API Key、服务器地址或私钥路径。生产环境建议 `chmod 600 .env`。

## 8. 部署

以 Linux 服务器为例，目录、域名、用户均使用占位符。

### 8.1 构建

```bash
# 前端
cd /opt/abyss_score/frontend
npm ci
npm run build

# 后端
cd /opt/abyss_score/backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

前端产物输出到 `frontend/dist`。

### 8.2 nginx

仓库提供示例配置 `deploy/nginx_abyss.conf`，复制到 nginx 配置目录并按实际域名修改：

```nginx
server {
    listen 80;
    server_name <your-domain-or-_>;
    root /opt/abyss_score/frontend/dist;
    index index.html;

    location = /index.html {
        add_header Cache-Control "no-cache, no-store, must-revalidate";
    }

    location /assets/ {
        add_header Cache-Control "public, max-age=31536000, immutable";
    }

    location / {
        try_files $uri $uri/ /index.html;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 50M;
    }
}
```

```bash
sudo nginx -t
sudo systemctl reload nginx
```

### 8.3 systemd

仓库提供示例单元 `deploy/abyss-score.service`，复制到 `/etc/systemd/system/abyss-score.service` 并按实际用户/路径修改：

```ini
[Service]
User=<service-user>
WorkingDirectory=/opt/abyss_score/backend
EnvironmentFile=/opt/abyss_score/.env
# 服务启动前执行一次幂等的表结构初始化，失败则本次启动失败
ExecStartPre=/opt/abyss_score/backend/.venv/bin/python -m app.bootstrap_schema
ExecStart=/opt/abyss_score/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=5
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now abyss-score
sudo systemctl status abyss-score
```

> `ABYSS_AUTO_MIGRATE` 生产保持 `false`。`ExecStartPre` 会在每次服务启动前执行一次初始化命令，执行完即退出；多 worker 启动时不会再出现并发建表/补列冲突。

### 8.4 上线与升级顺序

每次上线拉代码后，按以下顺序操作：

1. 拉取代码并安装依赖、构建前端；
2. 执行一次表结构初始化：`cd /opt/abyss_score/backend && .venv/bin/python -m app.bootstrap_schema`；
3. 重启后端服务：`sudo systemctl restart abyss-score`；
4. 检查 `/health` 与 `systemctl status abyss-score`。

`app.bootstrap_schema` 是幂等的，只补缺表/列/索引，不删除、不重建已有结构；重复执行不会报 1050/1060。

> `.env` 需要包含 `ABYSS_ADMIN_PASSWORD` 和 `ABYSS_AUTH_SECRET`；前者用于登录校验，后者用于 token 签名。生产环境建议在 nginx 层启用 HTTPS，避免 Bearer token 明文传输。

## 9. 符数推断说明

符数推断的目标不是“只猜一个总符数”，而是逐层回答：满员打一次能打掉多少血、能否一次打完、需要补多少符、改打 1.5 / 2 次是否更划算，再在全周资源约束下排出可行方案。

### 9.1 样本筛选

历史“周 × 层”样本按以下优先级取参照：

1. 当前赛季 + 同属性
2. 当前赛季 + 同属性等级
3. 其他赛季 + 同属性
4. 其他赛季 + 同属性等级
5. 全局兜底

同时应用这些规则：

- 每个赛季**前 3 轮不参与参考**：早期符伤害尚未到 1.4% 上限，直接使用会高估所需符数。
- 样本按时间衰减加权：`exp(-Δ周数 / 12)`，再乘以匹配权重。
- 使用加权中位数聚合；有效样本量 `n_eff >= 4` 时停止继续补桶。
- 小样本做收缩（`k = 5`）；同层没有样本时按相邻层或全局比例退化。
- 跨赛季样本按赛季强度 delta 修正（当前默认 S17 = +10%）。
- **分值制默认纳入目标档上下各一档**：`level_window_default=1`，按 rank 距离把目标档 ±1 档的样本一起放进候选池；可配置为 0（严格同档）或 2（±2 档）。窗口内样本等权参与加权中位数/分位数，只有时间衰减和匹配权重，不额外按档距加权。
- 窗口内可用样本仍少于 `min_samples_per_tier`（默认 8）时，按 rank 继续逐档放宽；实际窗口宽度、额外放宽档数、实际使用的等级和样本数写入推断结果与警告，例如“同等级（A）样本仅 0 条，样本池窗口从 ±1 放宽到 ±2”。
- 旧方案（三档 top1/top2/other）窗口恒为严格同档（0），不做放宽；界面上会标注「旧方案（三档）」，避免与分值制 SS+/SS/S/A/B/C/D 混淆。

### 9.1.1 属性分级（分值制）

属性解析后按组件数量计分：**1 个 top1 = 3 分，1 个 top2 = 1 分，其它 0 分**。游戏规则一队最多 3 个属性，分值上限 7。

| 等级 | 分值区间 | 典型组合 |
| --- | --- | --- |
| SS+ | ≥ 6 | 2 个 top1；或 2 top1 + 1 top2 |
| SS | 5 | 1 top1 + 2 top2 |
| S | 4 | 1 top1 + 1 top2 |
| A | 3 | 1 top1；或 3 个 top2 |
| B | 2 | 2 个 top2 |
| C | 1 | 1 个 top2 |
| D | 0 | 只有其它属性或未识别（兜底） |

分值权重、每档分值区间、档位名称与 rank 都在「属性配置」页可改；默认等级方案仍是旧方案（`legacy`，三档 top1/top2/other），可按回测结论切换到 `multi_tier`（分值制 SS+/SS/S/A/B/C/D）。旧的“3×top2 折算 top1”仅保留为旧方案开关，默认关闭；3 个 top2 在分值制下自然落到 A 档，与 1 个 top1 同档。历史 `abyss_rounds.attribute_level` 不做改写。

已有配置里的旧分值制档名（top0~top5/other）会在读取时自动迁移为 SS+/SS/S/A/B/C/D（幂等，只改名称并按 rank 重排，不动分值区间与权重），迁移记录写入配置变更日志。

两套命名对照：`top1 ≈ SS`，`top2 ≈ S~C`（按实际分值落档），`other ≈ D`；不是严格一一对应。属性试算和本周推断会同时展示两套等级，便于对照。

解析超过 3 个属性时不静默截断，接口返回 `overflow=true` 与“检测到 N 个属性，超出上限 3 个”，前端试算和本周属性输入都会提示并阻止提交。

### 9.2 D1 反推

从历史某层的 Boss 血量 `H`、单张符伤害 `T`、投放符数 `q`、剩余血量 `R`、挑战次数 `a` 反推“满员打一次”的伤害 `D1`：

```text
R > 0：D1 = max(0, (H - R - q × T) / a)
R = 0：B = max(0, H - q × T)，按次数取区间，点估计取区间中点
D1_per100 = D1 × 100 / N_history
```

`D1` 最终统一归一到 100 人口径，便于跨轮次比较。

### 9.3 单层方案

每层生成三种方案：

| 次数 | 含义 | 耗时 | 额外失败 |
| --- | --- | --- | --- |
| 1 次（高层起点以上） | 全员各打一次 | 2.5 分钟 | 0 |
| 1 次（高层起点及以下） | 全员各打一次 | 普通单层耗时（默认 1 分钟） | 0 |
| 1.5 次 | 5 个队伍打两次、5 个队伍打一次 | 5 分钟 | 0.5 |
| 2 次 | 全员各打两次 | 5 分钟 | 1 |

高层起点 `high_layer_start` 默认 **60**：只有**超过** 60 的层（61 层起）单次才按 2.5 分钟计，56–60 层仍按普通单层耗时。1.5 次相对 2 次节省失败次数，相对 1 次节省符，但不节省时间。

### 9.4 全周 DP 约束

逐层从 56 层推进到 **74 层**（本季最高层按 74 截断），在以下硬约束下做动态规划：

- 全周符数 `<= 100`（默认 100 人 × 每人 1 张，全周共享）
- 全周额外失败次数 `<= 5`，目标是用满 **4 次**、留 1 次不用
- 全周总耗时 `+ 最后进场预留 <= 60 分钟`（50–55 层固定 6 分钟；56–60 层每层 1 分钟；超过 `high_layer_start` 才按 2.5/5/5 分钟计；预留默认 2.5 分钟）
- 若 4 次失败必然导致超时，则退到 3 次并给出警告；为多打一层用满 5 次也会提示没有失败余量

目标按字典序：**最高层最大 → 失败次数贴近 4（差距相同优先少于 5 次）→ 总耗时最短 → 总符数最少**。

结果在 `prediction` / `budget` 和逐层方案中输出 `deaths_used`、`deaths_target`、`deaths_gap`；逐层的 `deaths_used` 为累计已用失败次数。

高消耗 Boss 层有两种策略：

- `prefer_talisman`（默认）：优先补符保持 1 次，符预算或时间不够时才回退到 1.5 / 2 次。
- `prefer_attempts`：高消耗层允许改打 1.5 / 2 次省符。

### 9.5 回测表现

当前使用按时间切分的四折回测（每折只用严格更早的样本，避免泄漏）。三套配置用同一批 fold 对比：

| 指标 | A 严格同档（window=0） | B 上下各一档（window=1） | C 旧方案（legacy + 折算） |
| --- | --- | --- | --- |
| fold 数 | 4 | 4 | 4 |
| 最高层精确命中率 | 50.00% | 50.00% | 50.00% |
| 最高层 ±1 命中率 | 75.00% | 75.00% | 75.00% |
| 最高层 MAE | 2.00 层 | 2.00 层 | 2.00 层 |
| 总符 WAPE | 4.92% | 4.92% | **4.15%** |
| 总符 MAE | 4.75 张 | 4.75 张 | **4.00 张** |
| 次数判断准确率 | 77.19% | 77.19% | 77.19% |
| 平均每层样本量 | 0.553 | 0.553 | 0.421 |
| 额外放宽层数 | 76（4/4 fold） | 38（2/4 fold） | 0 |

分值制每档样本量（全库周×层）：SS+ 18、**SS 0**、S 26、A 17、B 14、C 34。B 用默认 ±1 窗口覆盖了 A 需要放宽才能拿到的样本，因此精度与 A 完全相同；但 B 仍比 C 的 WAPE 差 0.77 个百分点，且 SS 无样本、2/4 fold 仍需额外放宽。

结论：**B 没有明显优于 A 和 C，默认保持旧方案（`legacy`）**；`multi_tier + level_window_default=1` 保留为可配置选项，待 SS 档积累到 ≥5 条样本后再复测。历史属性组件数量分布：1 个 34 条、2 个 40 条、3 个 35 条，超过 3 个的原始写法 0 条。

> 回测只有 4 折，且高层样本很少，以上结果**仅供参考**，不代表稳定线上精度。

**目标函数变更对比（2026-12-09，同一批 4 折；当时高层起点仍为 56）**：

| 指标 | 新目标（贴近 4 次 + 预留最后进场） | 旧目标（耗时优先） |
| --- | --- | --- |
| 最高层精确命中率 | 25.00% | **50.00%** |
| 最高层 ±1 命中率 | 50.00% | **75.00%** |
| 最高层 MAE | 2.50 层 | **2.00 层** |
| 总符 WAPE | 18.13% | **5.18%** |
| 总符 MAE | 17.50 张 | **5.00 张** |
| 平均失败次数 | 3.875 | 3.375 |
| 失败次数命中 4 次比例 | 50.00% | 0%（旧目标无此定义） |
| 超时（>60 分钟）发生率 | 0% | 0% |
| 最后进场预留不足发生率 | **0%** | 50.00% |

结论（差就说差）：新目标把失败次数推近 4 次、把最后进场预留不足从 2/4 折降到 0，但**最高层 ±1 命中率和总符 WAPE 明显变差**。主要原因是 2.5 分钟的预留挤占了总时长，个别 fold 少打一层（70→71、71→72），同时贴近 4 次会更多采用 2 次方案、消耗更多符。若更看重最高层命中率，可把 `reserve_last_attempt_time` 调小或把 `target_deaths` 调回接近旧行为；当前按需求默认保留新目标。

**时间模型 A/B/C 对比（2026-12-09，同一批 4 折）**：

| 指标 | A：`high_layer_start=56` | B：`=60`（当前默认） | C：`=60` + 预留仅校验 |
| --- | --- | --- | --- |
| 平均最高层 | 69.25 | 70.25 | **71.00** |
| 平均总符 | **84.75** | 91.00 | 92.25 |
| 平均总耗时 | 51.38 分 | **49.62 分** | 52.12 分 |
| 平均失败次数 | **4.125** | 4.25 | 4.50 |
| 最高层精确命中率 | **50.00%** | 25.00% | 0.00% |
| 最高层 ±1 命中率 | **75.00%** | 50.00% | 25.00% |
| 最高层 MAE | **2.00 层** | 2.50 层 | 3.25 层 |
| 总符 WAPE | 12.18% | 7.77% | **6.48%** |
| 总符 MAE | 11.75 张 | 7.50 张 | **6.25 张** |
| 最后进场预留不足率 | 0% | 0% | 75.00% |

结论：B 的总符 WAPE 7.77% 已 ≤8%，但最高层 ±1 命中率只有 50%，**没有达到“±1 ≥70% 且 WAPE ≤8%”的上线门槛**，不建议直接启用。C 的 WAPE 更低，但最高层精度更差且最后进场预留不足率升到 75%，不采用。A（56 起点）的最高层精度仍最好，但 WAPE 12.18% 偏高。数据表明问题主要不在时间阈值本身，而是 56–60 层提速后模型对高层更乐观；建议先保持 56 起点或复核该区间的 D1 估计，再决定是否切到 60。

### 9.6 三个页面与 CLI

管理端提供三个符数推断页面：

| 页面 | 路由 | 说明 |
| --- | --- | --- |
| 本周推断 | `/admin/forecast` | 展示当前轮次最新推断结果，包括属性解析、最高层区间、总符/耗时/失败、置信度和逐层摘要；可手动重跑 |
| 逐层方案 | `/admin/forecast/layers` | 展示符数/失败/耗时预算余量，以及每层 1 / 1.5 / 2 次方案、所需补符和最终推荐 |
| 规则配置 | `/admin/forecast/settings` | 修改资源预算、时间模型、最高层、高消耗模式、top2 折算、锁定期和解释器开关；带变更日志 |
| 属性配置 | `/admin/forecast/attributes` | 维护 top1/top2 名单与别名、后缀规则、分值权重、分档区间、样本池窗口、最小样本数；支持等级试算 |

对应 CLI：

```bash
cd backend
python forecast_cli.py check
python forecast_cli.py seed
python forecast_cli.py backtest --high-cost-mode prefer_talisman
python forecast_cli.py backtest --compare-levels   # A 严格同档 / B ±1 档 / C 旧方案 三套对比
python forecast_cli.py backtest --compare-objectives   # 新目标（贴近 4 次）vs 旧目标（耗时优先）
python forecast_cli.py backtest --compare-time-models   # A=56 / B=60 / C=60 且预留仅校验
python forecast_cli.py backtest --level-scheme multi_tier --level-window 1 --min-samples 8
python forecast_cli.py forecast --round-id <round-id> --element <属性>
python forecast_cli.py outcome --round-id <round-id>
python forecast_cli.py selftest
```

推断记录查询接口：`GET /api/admin/forecast/records?week_key=<week-key>&round_id=<round-id>`。

### 9.7 推断记录与锁定期

每次运行会新增一条草稿推断记录，保留当次的周次、原始/规范属性、规则快照、触发方式（`manual` / `auto`）和操作人，不覆盖历史记录。

锁定期默认规则：

- **周五 21:00 至周日 05:00 期间禁止新建推断，周日 05:00 自动解锁。**
- 锁定期间 `POST /api/admin/forecast/run` 返回 403；查询接口不受影响。
- 锁定期内若没有历史记录，本周推断页只显示锁定提示；已有记录仍可查看。
- 旧记录如果缺少当日配置快照，会按当前规则**临时重算展示**，不写库、不新增记录，并标记为临时结果。

锁定期配置存放在 `forecast_settings` 表，字段包括 `lock_enabled`、`lock_weekday`、`lock_hour`、`lock_minute`、`lock_end_weekday`、`lock_end_hour`、`lock_end_minute`（星期以 0 = 周一计），可在规则配置页修改。结束时间必须晚于开始时间，且按同一自然周计算。

### 9.8 ForecastInterpreter 扩展点

当前只有规则解释器，不调用任何外部模型。扩展点位于 `backend/app/services/talisman_forecast/interpreter.py`：

- `ForecastInterpreter`：解释器协议，定义 `interpret(context) -> dict`。
- `RuleInterpreter`：现有实现，只生成结构化摘要。
- `get_interpreter(settings)`：按配置选择解释器；目前未注册大模型实现，会回落到规则解释器。
- 配置开关：`forecast_settings.llm_enabled`，默认关闭。
- 将来接入 Qwen 时，实现同一协议并在 `get_interpreter` 中按配置返回即可；解释只影响文案，不参与数值推断。

## 10. 已知限制

- **数据缺口**：部分历史丢符记录缺少挑战次数，无法反推 D1（当前报告中为 42 条）；缺失层配置或属性记录的轮次也会降低推断质量。
- **高层样本少**：72、73 层各只有约 1 条历史样本，74 层没有样本，最高层区间偏乐观，越往高层误差越大。
- **回测样本有限**：目前只有四折，指标波动较大，不能当作严格的生产精度承诺。
- **复合属性识别**：属性按规则做全半角归一、别名映射和分隔符拆分；无法识别的属性会归为 `other` 并降低置信度。多属性叠加的强度折算仍是规则口径，可能产生偏差。
- **高消耗 Boss 依赖人工确认**：自动候选只提供建议，未确认的高消耗 Boss 不参与保守值计算。
- **鉴权边界有限**：管理端已使用 HMAC token，但仍是无用户体系的单密码方案；token 以 Bearer 形式传输，建议启用 HTTPS；CORS 仍为开放配置。队长端不签发 token，只靠 `squad_no` 参数限定范围，后端没有强制身份校验。
- **未接入大模型**：当前所有数值都由规则模型计算。Qwen 仅预留了 `.env` 配置与 `ForecastInterpreter` 扩展点，`llm_enabled` 默认关闭，代码尚未调用 Qwen；即使后续接入，也只用于解释结果，不参与数值计算。
- **锁定期依赖服务器时间**：锁定期按后端本地时间判断，部署时需保证服务器时区/时间正确。
- **游戏数值变动**：单层伤害依赖冻结的层配置与约 1.4% 的符伤害比例；游戏调整数值后需要同步更新配置。

## 11. 仓库说明

欢迎通过 Issue 反馈问题或提交 PR；请勿在 Issue 中粘贴真实账号、密码、API Key 或服务器信息。

本仓库当前未包含 `LICENSE` 文件，暂未声明开源许可证。
