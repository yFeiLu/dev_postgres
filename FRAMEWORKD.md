# NMOP 多组学分析平台框架说明（FRAMEWORKD）

> 本文档用于说明 NMOP 多组学分析平台当前已经实现的目标、架构、数据模型、接口、下载流程和前端交互。
> 后续接入新的 AI Agent 或开发者时，应优先阅读本文档，再结合 `TASK.md`、`apis/api-helper.md` 和源码继续开发。

---

## 1. 项目目标

NMOP 是一个面向内网用户的多组学数据自助分析平台，总体设计目标包括：

1. 前端使用纯 HTML/CSS/JavaScript 提供用户交互；
2. PostgreSQL 作为中间数据层，记录用户、数据集、样本和后续分析任务；
3. FastAPI 提供所有调度接口；
4. 后台使用 aria2、tar、md5sum 完成真实数据下载与校验；
5. 后续使用 Snakemake 执行组学分析流程。

当前阶段重点完成：

- 登录 / 注册；
- 数据下载任务提交；
- 真实数据下载、解包和 MD5 校验；
- 样本自动解析与 `method` / `size` / `md5` 元数据写入；
- 数据集任务列表查询与筛选；
- 用户样本管理；
- 数据集样本查看。

---

## 2. 总体架构

```text
┌──────────────────────────────┐
│ 浏览器                        │
│ login.html                    │
│ dashboard.html                │
│ downloads.html                │
└──────────────┬───────────────┘
               │ HTTP/JSON、multipart
               ▼
┌──────────────────────────────┐
│ FastAPI 聚合服务 app.py       │
│                              │
│ routers/router_login.py      │
│ routers/router_datasets.py   │
│ routers/router_download.py   │
│ routers/router_samples.py    │
└──────────────┬───────────────┘
               │ psycopg2
               ▼
┌──────────────────────────────┐
│ PostgreSQL: trypost          │
│ users / datasets / samples   │
│ analyses / analysis_datasets │
│ analysis_samples             │
└──────────────────────────────┘

下载后台：
routers/router_download.py
  → aria2c 下载链接文件
  → tar 解包 / directory 交付
  → md5sum 校验
  → 解析 FASTQ 样本
  → 写入 samples 表
  → 更新 datasets.status / succeed_at
```

---

## 3. 目录结构

```text
task.postgresql_try/
├── TASK.md                         # 阶段任务说明
├── FRAMEWORKD.md                   # 本文档
├── pyproject.toml                  # Python 依赖
├── uv.lock
├── postgres.py                     # 早期 marimo 数据库实验脚本（历史文件）
│
├── apis/
│   ├── app.py                      # FastAPI 聚合入口
│   ├── backfill_samples.py         # 历史样本元数据回填脚本
│   ├── table_creator.py            # 实际分析表创建 SQL
│   ├── api-helper.md               # 接口使用说明
│   ├── configs/
│   │   ├── postgres_server.yaml    # PostgreSQL 连接与表结构定义
│   │   ├── local_server.yaml       # 当前服务器本地化参数（下载/分析路径、软件路径等）
│   │   ├── email_server.yaml       # 邮件服务器配置
│   │   └── analysis_server.yaml    # 分析服务配置
│   ├── routers/
│   │   ├── router_login.py         # 登录/注册
│   │   ├── router_datasets.py      # 数据集创建、查询、筛选
│   │   ├── router_download.py      # 上传链接、真实下载、样本解析
│   │   └── router_samples.py       # 样本查询
│   └── utils/
│       ├── postgres_operation.py   # 统一数据库操作层
│       └── email_server.py         # 邮件操作工具（待接入）
│
├── htmls/
│   ├── config.routes.js            # 前端统一接口和页面路由配置
│   ├── login.html                  # 登录/注册页
│   ├── dashboard.html              # 工作台
│   └── downloads.html              # 数据下载与样本管理页面
│
└── rawdata/                        # 真实下载数据存储（运行时生成）
    └── metalinks/                  # 上传的链接文件临时目录
```

---

## 4. 环境与依赖

### 4.1 Python

- Python 3.12+
- FastAPI / Starlette
- psycopg2-binary
- PyYAML
- argon2-cffi
- loguru
- pandas
- openpyxl
- uvicorn

依赖定义在 `pyproject.toml`，使用 `uv` 管理：

```bash
uv sync
```

### 4.2 系统工具

下载流程需要：

- `aria2c`：HTTP/FTP 下载
- `tar`：解包
- `md5sum`：MD5 校验

当前下载工具路径在 `apis/configs/local_server.yaml` 中配置：

```yaml
aria2_tool: "/usr/bin/aria2c"
```

### 4.3 PostgreSQL

本机 Docker 部署，默认端口 `5432`，数据库名 `trypost`。

连接信息统一在 `apis/configs/postgres_server.yaml` 中维护。

---

## 5. 配置文件设计

### 5.1 `apis/configs/postgres_server.yaml`

负责数据库连接和所有表结构定义。

连接字段：

```yaml
host: "127.0.0.1"
port: 5432
database: "trypost"
user: "postgres"
password: "..."
connect_timeout: 5
admin_user_id: 26
```

`admin_user_id` 为超级管理员用户 ID。查询数据集和样本时，如果请求的 `user_id` 与该值相同，则不再按 `submitter_id` 过滤，可查看所有用户数据。

表结构字段支持：

| 配置键 | 说明 |
|---|---|
| `type` | SQL 类型，例如 `INTEGER`、`VARCHAR(255)`、`TIMESTAMPTZ`、`TEXT` |
| `generated` | 自增定义，例如 `ALWAYS AS IDENTITY` |
| `primary_key` | 是否主键 |
| `nullable` | 是否可空；`false` 会生成 `NOT NULL` |
| `unique` | 是否唯一 |
| `default` | 字面默认值，例如 `"queued"`、`""` |
| `default_sql` | SQL 表达式默认值，例如 `CURRENT_TIMESTAMP` |
| `references` | 外键，格式 `{table: users, column: id, on_delete: RESTRICT}`，`on_delete` 支持 `CASCADE/RESTRICT/SET NULL/SET DEFAULT/NO ACTION` |
| `allowed_values` | 生成 `CHECK (column IN (...))` |
| 表级 `constraints` | 支持 `UNIQUE`、`PRIMARY KEY`、`CHECK`；`CHECK` 使用 `expression` 字段 |

`init_database()` 会根据这些定义生成 `CREATE TABLE IF NOT EXISTS`，但：

- 不创建数据库本身；
- 不修改已有表结构；
- 仅手动执行；
- 没有字段定义的表会跳过。

### 5.2 `apis/configs/local_server.yaml`

服务器本地化配置：保存与当前服务器环境相关的路径、软件和并发参数，迁移到新设备时需要调整。当前内容：

```yaml
TargetDatabase: "/home/novo/bioinfo/develop/task.postgresql_try/rawdata"
TmpDir: "/home/novo/bioinfo/develop/task.postgresql_try/rawdata/metalinks"

aria2_tool: "/usr/bin/aria2c"
threads: 4
chunks: 8

fastq_suffix:
  - "_1.fq.gz"
```

含义：

- `TargetDatabase`：每个数据集的下载目标根目录；
- `TmpDir`：上传链接文件和中间 `.links` 文件目录；
- `aria2_tool`：下载工具路径；
- `threads` / `chunks`：aria2 并发参数；
- `fastq_suffix`：用于从文件名识别样本名的 FASTQ 后缀列表。

后续可将分析数据路径、分析软件路径等本地化参数继续加入本文件；`apis/configs/analysis_server.yaml` 预留给分析服务相关配置（当前为空）。

### 5.3 `htmls/config.routes.js`

前端唯一接口路由配置：

```js
window.NMOP_ROUTES = {
  apiBase: "http://192.168.2.12:20088",
  adminUserId: 26,
  endpoints: {
    signin: "/signin",
    signup: "/signup",
    datasets: "/datasets",
    datasetsSearch: "/datasets/search",
    datasetsExport: "/datasets/export",
    downloadUpload: "/autoDown/upload",
    samples: "/samples",
    samplesExport: "/samples/export"
  },
  pages: {
    login: "login.html",
    dashboard: "dashboard.html",
    downloads: "downloads.html"
  }
};
```

前端 HTML 中不允许硬编码接口路径，必须从该配置读取。

为避免浏览器缓存旧配置，HTML 使用版本参数加载：

```html
<script src="config.routes.js?v=20261211e"></script>
```

修改配置后，如果浏览器仍使用旧版本，需要强制刷新（Ctrl + F5），并视情况更新版本号。

---

## 6. 数据库设计

### 6.1 users

| 字段 | 类型 | 约束 |
|---|---|---|
| `id` | INTEGER | 主键，自增 Identity |
| `username` | VARCHAR(50) | 非空，允许重复 |
| `email` | VARCHAR(255) | 非空，唯一 |
| `password_hash` | TEXT | 非空，argon2 哈希 |
| `created_at` | TIMESTAMPTZ | 默认 CURRENT_TIMESTAMP |
| `updated_at` | TIMESTAMPTZ | 默认 CURRENT_TIMESTAMP |

### 6.2 datasets

| 字段 | 类型 | 约束 |
|---|---|---|
| `id` | BIGINT | 主键，自增 Identity |
| `dataset_name` | VARCHAR(255) | 非空，唯一，同时作为下载项目编号 |
| `submitter_id` | INTEGER | 外键 -> `users.id` |
| `submit_at` | TIMESTAMPTZ | 默认 CURRENT_TIMESTAMP |
| `succeed_at` | TIMESTAMPTZ | 可空，无默认值 |
| `status` | TEXT | 默认 `queued`，可选 `queued/downloading/succeed/error` |

状态含义：

- `queued`：任务已创建，等待下载；
- `downloading`：后台下载进行中；
- `succeed`：下载、MD5 校验、样本写入成功；
- `error`：任一步失败。

### 6.3 samples

| 字段 | 类型 | 约束 |
|---|---|---|
| `id` | BIGINT | 主键，自增 Identity |
| `sample_name` | VARCHAR(255) | 非空 |
| `dataset_id` | BIGINT | 外键 -> `datasets.id` |
| `created_at` | TIMESTAMPTZ | 默认 CURRENT_TIMESTAMP |
| `method` | TEXT | 默认 `''`，例如 `PE150`、`SE100` |
| `size` | TEXT | 默认 `''`，例如 `1024.2MB` |
| `md5` | TEXT | 默认 `''`，单端为 md5；双端为 `R1:md5\nR2:md5` |

表级约束：

```text
dataset_sample_unique UNIQUE (dataset_id, sample_name)
```

同一数据集内样本名不可重复；跨数据集可以重复。

### 6.4 analyses 与分析关联表

实际表结构以 `apis/table_creator.py` 为准，与 `configs/postgres_server.yaml` 保持一致。

#### analyses

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `id` | BIGINT | 主键，自增 Identity |
| `submitter_id` | INTEGER | 非空，外键 -> `users.id`，`ON DELETE RESTRICT` |
| `analysis_name` | VARCHAR(255) | 非空，唯一 |
| `analysis_type` | VARCHAR(255) | 非空，例如 transcriptome / cuttag / atacseq |
| `params` | JSONB | 非空，默认 `{}`，通用参数与特异参数 |
| `status` | TEXT | 非空，默认 `queued` |
| `result_common` | JSONB | 非空，默认 `{}`，通用结果 |
| `result_specific` | JSONB | 非空，默认 `{}`，类型特异结果 |
| `report_path` | TEXT | 非空，默认 `''`，结果报告路径 |
| `created_at` | TIMESTAMPTZ | 默认 CURRENT_TIMESTAMP |
| `succeed_at` | TIMESTAMPTZ | 可空，成功时间 |

#### analysis_datasets

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `analysis_id` | BIGINT | 非空，外键 -> `analyses.id`，`ON DELETE CASCADE` |
| `dataset_id` | BIGINT | 非空，外键 -> `datasets.id`，`ON DELETE CASCADE` |
| `created_at` | TIMESTAMPTZ | 非空，默认 CURRENT_TIMESTAMP |

约束：

- 组合主键 `analysis_datasets_pkey (analysis_id, dataset_id)`
- 无独立 `id` 字段

#### analysis_samples

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `analysis_id` | BIGINT | 非空，外键 -> `analyses.id`，`ON DELETE CASCADE` |
| `sample_id` | BIGINT | 非空，外键 -> `samples.id`，`ON DELETE CASCADE` |
| `group_name` | TEXT | 非空，默认 `'default'`，不允许空白 |
| `biosample` | TEXT | 非空，默认 `'default'`，不允许空白 |
| `biological_replicate` | INTEGER | 非空，默认 `1`，要求 `>= 1` |
| `technical_replicate` | INTEGER | 非空，默认 `1`，要求 `>= 1` |

约束：

- 组合主键 `analysis_samples_pkey (analysis_id, sample_id)`
- 唯一约束 `analysis_design_unique (analysis_id, group_name, biosample, biological_replicate, technical_replicate)`
- CHECK 约束：
  - `check_group_name_not_blank`
  - `check_biosample_not_blank`
  - `check_biological_replicate_ge1`
  - `check_technical_replicate_ge1`

> 分析创建流程应保证选中的样本属于 `analysis_datasets` 中选中的数据集，该跨表约束由应用层校验。

> 当前实际表中 `analyses` 没有 `log_path`、`error_message`、`updated_at` 等扩展字段；后续如有需要需先迁移数据库再更新本配置。

---

## 7. 数据库访问层 `utils/postgres_operation.py`

所有 Router 不允许直接使用 psycopg2 或手写连接参数。统一使用：

```python
from utils.postgres_operation import Operator, load_config

with Operator(load_config()) as operator:
    ...
```

### 7.1 生命周期

- 每个接口请求创建一个 `Operator`；
- `with` 退出时关闭连接；
- 写操作在方法内部自动提交；
- 异常自动回滚。

### 7.2 自定义异常

| 异常 | 含义 |
|---|---|
| `ConfigurationError` | 配置缺失或格式错误 |
| `DatabaseConnectionError` | 连接失败 |
| `DuplicateRecordError` | 唯一约束冲突 |
| `RecordNotFoundError` | 需要关联的记录不存在 |
| `ForeignKeyViolationError` | 外键约束冲突 |
| `DatabaseError` | 其他数据库错误 |

Router 捕获这些异常并转换为统一响应。

### 7.3 通用方法

- `fetch_one(query, params)`
- `fetch_all(query, params)`
- `execute(query, params)`
- `execute_returning(query, params)`

### 7.4 业务方法

用户：

- `get_user_by_email`
- `create_user`
- `update_password_hash`
- `user_exists`

数据集：

- `create_dataset`
- `get_dataset_by_name`
- `update_dataset_status`
- `query_datasets`
- `query_all_datasets`

样本：

- `add_samples`
- `list_samples`
- `update_sample_metadata`

管理员判断：

- `Operator.is_admin(user_id)` 读取配置中的 `admin_user_id`
- `query_datasets` / `query_all_datasets` / `list_samples` 在管理员请求时跳过 `submitter_id` 条件
- 普通用户始终只查询自己的数据

`add_samples` 使用 `ON CONFLICT (dataset_id, sample_name) DO UPDATE` 写入：

- `sample_name`
- `method`
- `size`
- `md5`

因此重复解析同一数据集会更新样本元数据，而不会产生重复记录。

`update_sample_metadata` 只更新已存在的样本行，用于历史数据回填；不会插入新样本，也不会修改数据集状态。

### 7.5 初始化表结构

```bash
python apis/utils/postgres_operation.py
```

只在需要初始化缺失表时手动运行，不随服务启动自动执行。

---

## 8. FastAPI 聚合层

`apis/app.py`：

1. 扫描 `apis/routers/router_*.py`；
2. 通过 importlib 按文件加载模块；
3. 查找模块中的 `router` 变量；
4. 注册到同一个 FastAPI 应用；
5. 自动提供 `/docs`、`/openapi.json`；
6. 测试阶段允许跨域。

新增路由文件必须：

- 文件名符合 `apis/routers/router_*.py`；
- 定义 `router = APIRouter(...)`；
- 不需要修改 `app.py`。

### 启动命令

```bash
# 方式一
python apis/app.py

# 方式二
uvicorn app:app --app-dir apis --host 0.0.0.0 --port 20088
```

> 是否启动后台服务需要由开发者/运维明确操作，不应由文档执行流程自动启动。

---

## 9. API 规范

### 9.1 统一响应

```json
{
  "code": 200,
  "data": {},
  "message": "提示信息"
}
```

- `code` 与 HTTP 状态码一致；
- 成功 `200`；
- 业务失败 `400`；
- 服务器/数据库异常 `500`；
- 失败时 `data` 通常为空对象。

### 9.2 登录注册

#### `POST /signup`

请求：

```json
{
  "username": "zhangsan",
  "email": "zhangsan@example.com",
  "password": "secret123"
}
```

成功：

```json
{
  "code": 200,
  "data": {
    "id": 1,
    "username": "zhangsan",
    "email": "zhangsan@example.com",
    "is_admin": false
  },
  "message": "注册成功"
}
```

#### `POST /signin`

请求：

```json
{"email": "zhangsan@example.com", "password": "secret123"}
```

成功返回 `id / username / email / is_admin`。

前端登录后保存：

- `sessionStorage.nmop.username`
- `sessionStorage.nmop.email`
- `sessionStorage.nmop.user_id`
- `sessionStorage.nmop.is_admin`

`htmls/config.routes.js` 中同时维护 `adminUserId`（仅用于前端展示控制），必须与 `apis/configs/postgres_server.yaml` 的 `admin_user_id` 保持一致。即使旧会话没有 `nmop.is_admin`，前端也会按 userId 与 adminUserId 的匹配关系显示管理员列。

### 9.3 数据集

#### `POST /datasets`

创建下载任务记录：

```json
{"dataset_name": "GSE12345", "user_id": 1}
```

返回数据集记录，初始状态 `queued`。

#### `GET /datasets?user_id=1&page=1&page_size=10`

查询当前用户数据集，按 `submit_at DESC, id DESC` 排序，分页返回。

返回字段包含：

- `dataset_name`
- `submitter_id`
- `submitter_name`
- `submit_at`
- `succeed_at`
- `status`

#### `POST /datasets/search`

请求：

```json
{
  "user_id": 1,
  "dataset_name": "GSE",
  "submitter_name": "zhangsan",
  "submitter_id": 1,
  "submit_start": "2026-12-01T00:00:00+08:00",
  "submit_end": "2026-12-31T23:59:59.999+08:00",
  "succeed_start": null,
  "succeed_end": null,
  "statuses": ["queued", "downloading"],
  "page": 1,
  "page_size": 10
}
```

各条件独立，同时提供时取交集。

#### `GET /datasets/export`

使用与 `/datasets/search` 相同的筛选条件导出 Excel，查询参数为：

- `user_id`
- `dataset_name`
- `submitter_name`（管理员）
- `submitter_id`（管理员）
- `submit_start` / `submit_end`
- `succeed_start` / `succeed_end`
- `statuses`（可重复传入）

Excel 列：数据集、提交时间、完成时间、任务状态。

响应头：

```text
Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet
Content-Disposition: attachment; filename="datasets_YYYYMMDD_HHMMSS.xlsx"
```

### 9.4 下载上传

#### `POST /autoDown/upload`

`multipart/form-data`：

| 字段 | 必填 | 说明 |
|---|---|---|
| `projectID` | 是 | 等于 `dataset_name` |
| `linkFile` | 是 | 下载链接文件 |
| `deliveryType` | 是 | `tar` 或 `directory`，默认 `tar` |

调用前必须已通过 `POST /datasets` 创建记录。

成功响应：

```json
{
  "code": 200,
  "data": {
    "dataset_name": "GSE12345",
    "delivery_type": "tar",
    "status": "queued"
  },
  "message": "文件上传成功，下载任务已排队"
}
```

### 9.5 样本查询与导出

#### `GET /samples`

支持以下筛选参数：

| 参数 | 说明 |
|---|---|
| `user_id` | 必填，当前用户 ID |
| `sample_name` | 样本名模糊匹配 |
| `dataset_name` | 数据集名称精确匹配 |
| `method` | 方法模糊匹配，例如 `PE150` |
| `submitter_name` | 提交用户名模糊匹配（管理员） |
| `submitter_id` | 提交用户 ID 精确匹配（管理员） |
| `created_start` | 创建时间起点，ISO 8601 |
| `created_end` | 创建时间终点，ISO 8601 |

条件相互独立，同时提供时取交集。

返回当前用户样本：

```json
{
  "code": 200,
  "data": {
    "items": [
      {
        "sample_name": "sampleA",
        "dataset_name": "GSE12345",
        "submitter_id": 1,
        "submitter_name": "zhangsan",
        "method": "PE150",
        "size": "1024.2MB",
        "md5": "R1:...\nR2:...",
        "created_at": "2026-12-11T15:30:00+08:00"
      }
    ],
    "total": 1
  },
  "message": "查询成功"
}
```

#### `GET /samples/export`

使用与 `/samples` 相同的筛选参数，返回 Excel 文件：

- `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- `Content-Disposition: attachment; filename="samples_YYYYMMDD_HHMMSS.xlsx"`

Excel 列：样本名、数据集编号、method、size、MD5、创建时间。

### 9.6 管理员可见性

`apis/configs/postgres_server.yaml` 中配置：

```yaml
admin_user_id: 26
```

- 普通用户：数据集和样本查询自动附加 `submitter_id = user_id`；
- 管理员：当 `user_id == admin_user_id` 时跳过该条件，返回所有用户的数据集和样本；
- 管理员可按提交用户（`submitter_name`）和用户 ID（`submitter_id`）筛选数据集和样本；
- 该逻辑同时作用于数据集查询、数据集导出、样本查询、样本导出和数据集搜索。
- 登录接口返回 `is_admin`，前端保存该标识。

管理员登录后：

- 数据集表格额外显示“提交用户”和“用户id”两列；
- 样本表格额外显示“提交用户”和“用户id”两列；
- 管理员导出的 Excel 同步包含这两列；
- 普通用户不显示、也不导出这两列。

当前测试管理员：

```text
用户名: admin123
邮箱:   admin123@novo.com
```

> 由于当前还没有正式登录鉴权，管理员判断依赖客户端传入的 `user_id`，不能作为正式安全边界。

---

## 10. 前端设计

### 10.1 页面关系

```text
login.html
   │ 登录成功, 保存 user_id
   ▼
dashboard.html
   │ 点击“数据下载 → 进入模块”
   ▼
downloads.html
```

### 10.2 登录页

- 邮箱 / 密码登录；
- 点击“注册”切换为用户名 / 邮箱 / 密码；
- 接口地址全部来自 `config.routes.js`；
- 成功后写入用户信息并跳转工作台。

### 10.3 工作台

- 右上角显示用户名；
- 数据下载模块可进入；
- 数据分析模块当前为占位。

### 10.4 数据下载页

页面组件：

1. 顶部用户信息；
2. 功能区：
   - “样本管理”按钮：打开当前用户全部样本表格；
   - “提交下载任务”按钮：打开提交弹窗；
3. 数据展示区：
   - 刷新；
   - 搜索（管理员可额外按提交用户、用户id搜索）；
   - 搜索区域内的“导出 Excel”按钮：导出当前筛选结果；
   - 数据集表格（管理员额外显示“提交用户”和“用户id”两列）；
   - 分页；
4. 提交下载任务弹窗：
   - 数据集编号；
   - 下载链接文件；
   - 格式类型 `tar` / `directory`；
5. 样本管理弹窗：
   - 筛选：样本名、数据集、方法、创建日期范围；管理员额外支持提交用户和用户id；
   - “查询”与“重置”按钮；
   - “导出 Excel”按钮：下载当前筛选结果；
   - 表格列：样本名、数据集编号、method、size、MD5、创建时间；
   - 管理员额外显示“提交用户”和“用户id”两列。

### 10.5 提交下载任务流程

```text
用户填写弹窗
   │
   ├─ 1. POST /datasets          创建 datasets 记录
   │
   └─ 2. POST /autoDown/upload   上传文件并启动后台下载

成功 → 关闭弹窗 → 刷新数据集表格
```

数据集表格中的数据集编号是按钮，点击后按 `dataset_name` 查询该数据集的样本。

### 10.6 样本展示

- 数据集编号可点击；
- 点击数据集编号后，样本弹窗自动按该数据集精确过滤；
- 支持按样本名、数据集、方法、创建日期筛选；
- 管理员额外支持按提交用户、用户id筛选；
- 筛选结果可导出为 Excel；
- MD5 列支持多行显示；
- 双端 MD5 显示为：

```text
R1:xxxxxxxx
R2:yyyyyyyy
```

- 样本管理表格与数据集样本表格复用同一个弹窗。

导出流程：

```text
点击“导出 Excel”
   → GET /samples/export?user_id=...&当前筛选参数
   → 后端 openpyxl 生成 xlsx
   → 浏览器下载 samples_YYYYMMDD_HHMMSS.xlsx
```

---

## 11. 下载与样本解析流程

### 11.1 上传阶段

1. 校验 `projectID`；
2. 查询 `datasets` 记录是否存在；
3. 拒绝重复提交 `downloading` / `succeed` 的任务；
4. 保存上传文件到 `TmpDir`，文件名带 UUID 前缀；
5. 通过 FastAPI `BackgroundTasks` 启动后台任务；
6. 返回 “已排队”。

### 11.2 后台阶段

1. `datasets.status = downloading`；
2. 按交付格式过滤链接文件：
   - `tar`：只保留 `.tar` / `.tar.gz`；
   - `directory`：过滤 MD5、Readme 等无关链接；
3. 创建 `TargetDatabase/<dataset_name>` 目录；
4. aria2c 下载；
5. `tar` 模式解包并整理 FASTQ / MD5 到项目根目录；
6. 执行 `md5sum` 校验；
7. 解析样本；
8. 写入 `samples`；
9. `datasets.status = succeed`，写入 `succeed_at`；
10. 任一步异常：`datasets.status = error`。

### 11.3 样本解析规则

入口：

```python
parse_samples(download_dir: Path, suffixes: Sequence[str]) -> list[dict]
```

步骤：

1. 扫描下载目录**顶层**中匹配 `fastq_suffix` 的文件，得到样本名；
2. 对每个样本名执行 glob：`<sample_name>*`；
3. 过滤 FASTQ 文件，扩展名支持：
   - `.fq.gz`
   - `.fastq.gz`
   - `.fq`
   - `.fastq`
4. 文件数量：
   - 1 个：SE；
   - 2 个：PE；
   - 超过 2 个：解析失败；
5. 按文件名中的 `_1` / `_R1` / `_2` / `_R2` 排序，确定 R1 / R2；
6. 读取第一个样本文件前 4 行，第二条为序列，长度作为 read length；
7. `method`：
   - SE：`SE<length>`，例如 `SE100`；
   - PE：`PE<length>`，例如 `PE150`；
8. `size`：
   - 该样本全部 FASTQ 文件大小求和；
   - 按 `1024 * 1024` 转为 MB；
   - 保留 1 位小数，例如 `1024.2MB`；
9. `md5`：
   - 分块计算每个文件 MD5；
   - SE：直接保存 md5；
   - PE：`R1:<md5>\nR2:<md5>`；
10. 写入 `samples`，冲突时更新 `method / size / md5`。

样例：

```json
{
  "sample_name": "sampleA",
  "method": "PE150",
  "size": "1024.2MB",
  "md5": "R1:aaaa...\nR2:bbbb..."
}
```

---

## 12. 错误处理与状态

### 前端

- 后端 `code != 200` 或 HTTP 非 2xx 时显示 `message`；
- 页面配置缺失时提示强制刷新；
- 网络错误提示无法连接 API。

### 后端

- 参数校验失败返回 400；
- 数据库异常返回 500；
- 下载后台异常只更新任务状态，不抛到 HTTP 响应；
- 下载失败日志包含：
  - `projectID`
  - 失败阶段
  - 错误信息

---

## 13. 运行与部署

### 13.1 初始化数据库表

```bash
python apis/utils/postgres_operation.py
```

### 13.2 启动 API

```bash
python apis/app.py
```

或：

```bash
uvicorn app:app --app-dir apis --host 0.0.0.0 --port 20088
```

### 13.3 启动前端静态服务

例如：

```bash
python -m http.server 18000 --bind 0.0.0.0
```

浏览器访问：

```text
http://<host>:18000/htmls/login.html
```

### 13.4 CORS

测试阶段 `app.py` 允许所有来源。生产环境需要收紧 `allow_origins`，并建议使用 Nginx 将前端和 API 放在同一域名下。

### 13.5 历史样本元数据回填

旧版本下载流程写入的样本可能只有样本名，`method / size / md5` 为空。可使用：

```bash
# 默认只预览, 不写数据库
python apis/backfill_samples.py

# 预览指定数据集
python apis/backfill_samples.py --dataset X101SC26021935-Z01-J285

# 实际更新
python apis/backfill_samples.py --apply

# 实际更新指定数据集
python apis/backfill_samples.py --apply --dataset X101SC26021935-Z01-J285
```

脚本行为：

- 扫描 `rawdata/<dataset_name>` 目录；
- 复用 `router_download.py` 的 `parse_samples()`；
- 只更新数据库中已存在的 `samples` 行；
- 不插入缺失样本；
- 不修改 `datasets.status`；
- 默认 DRY-RUN，必须显式 `--apply` 才写库。

### 13.6 超级管理员账号

当前测试环境已创建：

```text
username: admin123
email:    admin123@novo.com
id:       26
```

并在 `apis/configs/postgres_server.yaml` 中配置：

```yaml
admin_user_id: 26
```

如果数据库重建，需要重新创建该用户，并将新生成的用户 ID 更新到 `admin_user_id`。密码使用 argon2 `PasswordHasher` 生成后写入 `password_hash`。

---

## 14. 测试建议

### 14.1 登录

- 注册合法用户；
- 重复邮箱注册返回 400；
- 错误密码登录返回 400；
- 成功登录返回 `id`。

### 14.2 数据集

- 创建合法数据集；
- 重复名称返回 400；
- 分页顺序为 `submit_at DESC`；
- 模糊名称、时间范围、状态多选及组合筛选；
- 普通用户只看到自己的数据集；
- `admin_user_id` 对应用户可以看到所有用户的数据集和样本；
- 管理员登录后数据集/样本表格显示“提交用户”和“用户id”，普通用户不显示；
- 管理员可按提交用户、用户id筛选数据集和样本；
- 管理员导出 Excel 包含提交用户和用户id，普通用户导出不包含；
- `/datasets/export` 导出内容与当前筛选结果一致；
- `/samples/export` 导出内容与样本筛选结果一致。

### 14.3 下载

- 使用本地临时 HTTP 服务提供 tar.gz；
- 验证 aria2c 下载、tar 解包、MD5 校验；
- 验证任务状态 `downloading → succeed`；
- 模拟下载失败，验证状态变为 `error`。

### 14.4 样本解析

至少准备：

- 单端 FASTQ：`sample_se_1.fq.gz`；
- 双端 FASTQ：`sample_pe_1.fq.gz`、`sample_pe_2.fq.gz`；
- 非 FASTQ 干扰文件。

验证：

- `SE100` / `PE150`；
- size 格式；
- SE md5；
- PE `R1:...\nR2:...`；
- 重复写入更新元数据；
- `GET /samples` 全部查询与按样本名/数据集/方法/创建时间筛选；
- `GET /samples/export` 返回可被 openpyxl 正常读取的 Excel，且内容与筛选结果一致。

### 14.5 前端

- 提交任务产生两个请求：
  - `POST /datasets`
  - `POST /autoDown/upload`
- 样本管理按钮展示全部样本；
- 点击数据集编号展示该数据集样本；
- MD5 多行显示；
- 强制刷新后配置版本生效。

---

## 15. 开发约定

1. 所有数据库访问必须通过 `Operator`；
2. 所有前端接口路径必须来自 `config.routes.js`；
3. 所有接口返回统一 `{code, data, message}`；
4. 新增 Router：
   - 在 `apis/routers/` 创建 `router_xxx.py`
   - 定义 `router = APIRouter(...)`
   - `app.py` 自动发现；
5. 新增数据表：
   - 更新 `configs/postgres_server.yaml`
   - 更新 `utils/postgres_operation.py` 业务方法
   - 手动运行 `init_database`
6. 修改前端配置后：
   - 更新 `config.routes.js`
   - 视情况更新 HTML 中 `?v=` 版本号
7. 时间字段统一使用 ISO 8601 字符串；
8. 数据库连接参数不得写入 Router；
9. 下载目录名必须与 `dataset_name` 一致，并禁止路径分隔符；
10. 新功能完成后同步更新：
    - `apis/api-helper.md`
    - `FRAMEWORKD.md`
    - 相关测试

---

## 16. 已知限制与后续方向

### 当前限制

- 没有真正的登录会话/Token，前端使用 `sessionStorage` 保存用户信息；
- 接口通过 `user_id` 识别用户，客户端可伪造；管理员可见性也仅依赖 `user_id == admin_user_id`；
- 下载任务使用 FastAPI 进程内 `BackgroundTasks`，进程重启会丢失未完成任务；
- 下载失败后重试流程不完整；
- `directory` 模式下样本只扫描顶层目录；
- 样本查询接口暂未分页；
- `analyses` 相关接口和 Snakemake 分析流程尚未实现（分析表结构已创建）；
- 上传文件和 `.links` 文件未自动清理。

### 建议后续工作

1. 增加登录会话 / JWT / HttpOnly Cookie；
2. 将下载任务持久化为独立队列表，由独立 worker 消费；
3. 增加任务重试、取消、日志查看；
4. 增加样本分页、排序和更丰富的筛选；
5. 实现 analyses 相关接口和 Snakemake 分析流程；
6. 接入 Snakemake：
   - 创建分析任务接口；
   - 后台执行 workflow；
   - 记录日志、结果、失败原因；
7. 增加 Nginx 同源部署和 HTTPS；
8. 增加操作审计与权限控制；
9. 对上传链接文件做内容和大小校验；
10. 自动清理临时文件与失败目录。

---

## 17. 新 Agent 快速上手清单

1. 阅读 `TASK.md` 和本文档；
2. 检查 `apis/configs/postgres_server.yaml` 与数据库实际结构；
3. 检查 `apis/configs/local_server.yaml` 中的路径和 aria2 工具；
4. 运行 `python apis/utils/postgres_operation.py` 确保表结构存在；
5. 启动 API 和前端静态服务；
6. 用测试账号完成登录；
7. 创建一个数据集，上传一个本地可下载的 tar.gz 链接文件；
8. 检查 `datasets.status` 从 `queued → downloading → succeed`；
9. 检查 `samples` 中 `method / size / md5`；
10. 在下载页验证样本管理和数据集样本弹窗；
11. 修改代码后同步更新 `api-helper.md` 和本文件。

---

## 18. 当前任务完成状态

- [x] 登录 / 注册
- [x] 工作台
- [x] 数据下载任务创建与查询
- [x] 数据集搜索与分页
- [x] 数据集任务 Excel 导出
- [x] 真实下载、tar 解包、MD5 校验
- [x] 下载状态自动维护
- [x] 样本自动解析
- [x] `method / size / md5` 入库
- [x] 样本管理接口
- [x] 样本管理前端弹窗
- [x] 样本筛选与 Excel 导出
- [x] 数据集样本查看
- [x] 历史样本元数据回填脚本
- [x] 超级管理员数据可见性
- [x] 管理员按提交用户/用户id筛选
- [x] analyses / analysis_datasets / analysis_samples 表结构
- [ ] analyses 接口与 Snakemake 分析流程
- [ ] 正式登录会话与权限控制
