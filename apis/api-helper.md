# NMOP API 说明文档

本文档说明 NMOP 平台 FastAPI 服务的框架结构，以及 `apis/routers/router_*.py` 中各接口的输入输出规范。

## 1. 服务框架结构

```text
task.postgresql_try/
├── apis/
│   ├── app.py                      # 聚合入口：自动发现并注册 routers/router_*.py
│   ├── api-helper.md               # 接口说明文档
│   ├── backfill_samples.py         # 历史样本元数据回填脚本
│   ├── table_creator.py            # 实际分析表创建 SQL
│   ├── configs/
│   │   ├── postgres_server.yaml    # PostgreSQL 连接与表结构配置
│   │   ├── local_server.yaml       # 当前服务器本地化参数（路径/工具等）
│   │   ├── email_server.yaml       # 邮件服务器配置
│   │   └── analysis_server.yaml    # 分析服务配置
│   ├── routers/
│   │   ├── router_login.py         # 登录 / 注册路由
│   │   ├── router_datasets.py      # 数据集查询 / 任务记录路由
│   │   ├── router_download.py      # 文件上传与真实下载路由
│   │   └── router_samples.py       # 样本查询路由
│   └── utils/
│       ├── postgres_operation.py   # 统一数据库操作层 (Operator / init_database)
│       └── email_server.py         # 邮件操作工具（待接入）
└── htmls/
    ├── config.routes.js            # 前端统一路由与接口地址配置
    ├── login.html                  # 登录 / 注册页面
    ├── dashboard.html              # 登录后工作台
    └── downloads.html              # 数据下载模块页面
```

### 1.1 聚合方式

`apis/app.py` 会扫描 `apis/routers/router_*.py`，加载每个模块中名为 `router` 的 `APIRouter` 对象并注册到同一个 FastAPI 应用。新增路由时只需在 `routers` 下创建 `router_xxx.py` 并定义 `router`，无需修改 `app.py`。

### 1.2 启动方式

```bash
# 方式一
python apis/app.py

# 方式二
uvicorn app:app --app-dir apis --host 0.0.0.0 --port 20088
```

启动后：

- API 根地址：`http://<host>:20088`
- Swagger 文档：`http://<host>:20088/docs`
- OpenAPI 描述：`http://<host>:20088/openapi.json`

### 1.3 数据库连接

所有数据库访问统一通过 `utils.postgres_operation.Operator` 完成，路由脚本中不再直接使用 psycopg2 或手写连接逻辑：

- 每个接口请求通过 `with Operator(load_config()) as operator:` 创建一个实例
- 连接参数统一从 `apis/configs/postgres_server.yaml` 读取
- 写操作自动提交，异常自动回滚
- psycopg2 异常会转换为 `DuplicateRecordError`、`RecordNotFoundError`、`DatabaseError` 等自定义异常
- `Operator` 同时提供业务方法（如 `get_user_by_email`、`create_dataset`、`query_datasets`）和通用方法（`fetch_one`、`fetch_all`、`execute`、`execute_returning`）

初始化缺失的数据表（手动执行，不随服务启动自动运行）：

```bash
python apis/utils/postgres_operation.py
```

该命令根据 `configs/postgres_server.yaml` 中的 `tables` 定义执行 `CREATE TABLE IF NOT EXISTS`，不会创建数据库，也不会修改已有表结构。

### 1.4 通用返回格式

所有业务接口使用统一信封：

```json
{
  "code": 200,
  "data": {},
  "message": "提示信息"
}
```

- `code` 与 HTTP 状态码保持一致：成功为 `200`，业务失败为 `400`，服务器内部错误为 `500`
- `data` 在失败时为空对象 `{}`
- 请求体与响应体均为 JSON，字符编码为 UTF-8
- 前端跨域由 `app.py` 中的 CORS 中间件处理（测试阶段允许所有来源）

### 1.5 超级管理员数据可见性

`apis/configs/postgres_server.yaml` 中维护超级管理员用户 ID：

```yaml
admin_user_id: 26
```

`htmls/config.routes.js` 中维护用于前端展示的对应值：

```js
adminUserId: 26
```

两者必须保持一致；后者只用于前端是否显示“提交用户/用户id”两列，真正的数据权限仍由后端 `admin_user_id` 判断。

规则：

- 普通用户：数据集、样本查询仅返回 `submitter_id = user_id` 的数据；
- 超级管理员：请求中的 `user_id` 等于 `admin_user_id` 时，查询不再按 `submitter_id` 限制，可查看所有用户的数据集和样本；
- 该规则自动作用于：
  - `GET /datasets`
  - `POST /datasets/search`
  - `GET /datasets/export`
  - `GET /samples`
  - `GET /samples/export`

管理员登录后，前端数据集表格和样本表格会额外显示：

- 提交用户（`submitter_name`）
- 用户 ID（`submitter_id`）

普通用户不显示这两列。管理员导出的 Excel 也会包含这两列。

管理员的数据集搜索、数据集导出、样本筛选和样本导出还支持：

- `submitter_name`：提交用户名模糊匹配
- `submitter_id`：提交用户 ID 精确匹配

当前测试管理员：

```text
用户名: admin123
邮箱:   admin123@novo.com
```

> 当前系统尚未实现真正的登录会话和接口鉴权，`user_id` 由客户端传递。因此管理员可见性只是业务层判断，不能作为正式安全边界。

---

## 2. 登录相关路由：`router_login.py`

路由前缀：无，接口直接位于根路径。

### 2.1 注册接口

**`POST /signup`**

请求体：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `username` | string | 是 | 用户名，2–50 字符，允许重复 |
| `email` | string | 是 | 邮箱，最长 255 字符，全局唯一 |
| `password` | string | 是 | 密码，6–128 字符，服务端用 argon2 哈希 |

请求示例：

```json
{
  "username": "zhangsan",
  "email": "zhangsan@example.com",
  "password": "secret123"
}
```

成功响应示例：

```json
{
  "code": 200,
  "data": {
    "id": 1,
    "username": "zhangsan",
    "email": "zhangsan@example.com",
    "is_admin": false
  },
  "message": "注册成功，欢迎加入 NMOP 多组学分析平台"
}
```

失败响应示例：

```json
{
  "code": 400,
  "data": {},
  "message": "注册失败: 该邮箱已被注册"
}
```

常见失败原因：

- 用户名格式不合法
- 邮箱格式不合法
- 密码长度不足
- 邮箱已存在

> `data.id` 为用户主键，前端登录后保存，用于数据集模块按用户查询。

### 2.2 登录接口

**`POST /signin`**

请求体：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `email` | string | 是 | 注册邮箱 |
| `password` | string | 是 | 登录密码 |

请求示例：

```json
{
  "email": "zhangsan@example.com",
  "password": "secret123"
}
```

成功响应示例：

```json
{
  "code": 200,
  "data": {
    "id": 1,
    "username": "zhangsan",
    "email": "zhangsan@example.com",
    "is_admin": false
  },
  "message": "登录成功，欢迎回来"
}
```

失败响应示例：

```json
{
  "code": 400,
  "data": {},
  "message": "登录失败: 邮箱或密码错误"
}
```

---

## 3. 数据集相关路由：`router_datasets.py`

用于提交下载任务、查询当前用户的下载任务以及按条件筛选任务。

### 3.1 提交下载任务

**`POST /datasets`**

请求体：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `dataset_name` | string | 是 | 数据集编号/名称，最长 255 字符，全局唯一 |
| `user_id` | integer | 是 | 当前用户 ID，对应 `users.id` |

请求示例：

```json
{
  "dataset_name": "GSE12345",
  "user_id": 1
}
```

成功响应示例：

```json
{
  "code": 200,
  "data": {
    "id": 10,
    "dataset_name": "GSE12345",
    "submit_at": "2026-12-08T14:38:54.039332+08:00",
    "succeed_at": null,
    "status": "queued"
  },
  "message": "下载任务提交成功"
}
```

失败响应示例：

```json
{
  "code": 400,
  "data": {},
  "message": "提交失败: 该数据集编号已存在"
}
```

说明：

- 新任务写入 `datasets` 表，`status` 默认为 `queued`，`submit_at` 默认为当前时间
- 创建记录后，前端还需要调用 **`POST /autoDown/upload`** 上传链接文件并触发真实下载
- 上传成功后由后台任务自动维护 `downloading / succeed / error` 状态以及 `succeed_at`

### 3.2 查询当前用户的全部数据集

**`GET /datasets`**

查询参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `user_id` | integer | 是 | — | 当前用户 ID |
| `page` | integer | 否 | `1` | 页码，从 1 开始 |
| `page_size` | integer | 否 | `10` | 每页条数，范围 1–100 |

请求示例：

```text
GET /datasets?user_id=1&page=1&page_size=10
```

成功响应示例：

```json
{
  "code": 200,
  "data": {
    "items": [
      {
        "dataset_name": "GSE12345",
        "submitter_id": 1,
        "submitter_name": "zhangsan",
        "submit_at": "2026-12-08T14:38:54.039332+08:00",
        "succeed_at": null,
        "status": "queued"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 10,
    "total_pages": 1
  },
  "message": "查询成功"
}
```

说明：

- 仅返回 `submitter_id` 等于当前 `user_id` 的数据集
- 当 `user_id` 等于配置中的 `admin_user_id` 时，返回所有用户数据集（见 1.5）
- 结果按 `submit_at` 从新到旧排序，同一时间按 `id` 倒序
- 返回字段固定为 `dataset_name`、`submit_at`、`succeed_at`、`status`

### 3.3 精确查询数据集

**`POST /datasets/search`**

请求体：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `user_id` | integer | 是 | 当前用户 ID |
| `dataset_name` | string | 否 | 数据集名称，模糊匹配（`ILIKE`） |
| `submitter_name` | string | 否 | 提交用户名，模糊匹配（管理员筛选） |
| `submitter_id` | integer | 否 | 提交用户 ID（管理员筛选） |
| `submit_start` | string | 否 | 提交时间起点，ISO 8601 时间 |
| `submit_end` | string | 否 | 提交时间终点，ISO 8601 时间 |
| `succeed_start` | string | 否 | 完成时间起点，ISO 8601 时间 |
| `succeed_end` | string | 否 | 完成时间终点，ISO 8601 时间 |
| `statuses` | string[] | 否 | 任务状态多选，可选 `queued`、`downloading`、`succeed`、`error` |
| `page` | integer | 否 | 页码，默认 `1` |
| `page_size` | integer | 否 | 每页条数，默认 `10` |

各筛选条件相互独立，同时提供时取交集。

请求示例：

```json
{
  "user_id": 1,
  "dataset_name": "GSE",
  "submitter_name": "zhangsan",
  "submitter_id": 1,
  "submit_start": "2026-12-01T00:00:00+08:00",
  "submit_end": "2026-12-31T23:59:59+08:00",
  "succeed_start": null,
  "succeed_end": null,
  "statuses": ["queued", "downloading"],
  "page": 1,
  "page_size": 10
}
```

成功响应示例：

```json
{
  "code": 200,
  "data": {
    "items": [
      {
        "dataset_name": "GSE12345",
        "submitter_id": 1,
        "submitter_name": "zhangsan",
        "submit_at": "2026-12-08T14:38:54.039332+08:00",
        "succeed_at": null,
        "status": "queued"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 10,
    "total_pages": 1
  },
  "message": "查询成功"
}
```

失败响应示例：

```json
{
  "code": 400,
  "data": {},
  "message": "查询失败: 提交时间的起始时间不能晚于结束时间"
}
```

说明：

- 返回结构与用户查询接口完全一致
- 时间条件包含边界（`>=` / `<=`）
- 前端下载任务页面的时间筛选精确到天：起始日期转换为当天 `00:00:00`，结束日期转换为当天 `23:59:59.999`
- 未提交任何筛选条件时，等价于查询当前用户的全部数据集

### 3.4 导出数据集任务 Excel

**`GET /datasets/export`**

使用与精确查询相同的筛选条件，导出当前筛选结果。

查询参数：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `user_id` | integer | 是 | 当前用户 ID |
| `dataset_name` | string | 否 | 数据集名称，模糊匹配 |
| `submitter_name` | string | 否 | 提交用户名，模糊匹配 |
| `submitter_id` | integer | 否 | 提交用户 ID |
| `submit_start` | datetime | 否 | 提交时间起点 |
| `submit_end` | datetime | 否 | 提交时间终点 |
| `succeed_start` | datetime | 否 | 完成时间起点 |
| `succeed_end` | datetime | 否 | 完成时间终点 |
| `statuses` | string[] | 否 | 状态多选，可重复传入 `statuses=queued&statuses=error` |

请求示例：

```text
GET /datasets/export?user_id=1&dataset_name=GSE&statuses=succeed&statuses=error
```

响应：

- `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- `Content-Disposition: attachment; filename="datasets_YYYYMMDD_HHMMSS.xlsx"`

Excel 列：

1. 数据集
2. 提交时间
3. 完成时间
4. 任务状态

管理员导出时额外增加：

- 提交用户
- 用户 ID

列顺序为：数据集、提交用户、用户 ID、提交时间、完成时间、任务状态。

前端在任务列表的搜索区域点击“导出 Excel”即可下载当前筛选结果。

---

## 4. 下载相关路由：`router_download.py`

### 4.1 上传链接文件并启动下载

**`POST /autoDown/upload`**

调用前需要先通过 `POST /datasets` 创建数据集记录，`projectID` 必须与 `dataset_name` 相同。

请求格式：`multipart/form-data`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `projectID` | string | 是 | 项目编号，即 `datasets.dataset_name` |
| `linkFile` | file | 是 | 下载链接文件 |
| `deliveryType` | string | 是 | `tar` 或 `directory`，默认 `tar` |

请求示例（curl）：

```bash
curl -X POST "http://192.168.2.12:20088/autoDown/upload" \
  -F "projectID=GSE12345" \
  -F "deliveryType=tar" \
  -F "linkFile=@links.txt"
```

成功响应示例：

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

失败响应示例：

```json
{
  "code": 400,
  "data": {},
  "message": "数据集不存在，请先创建下载任务"
}
```

后台流程：

1. 将 `datasets.status` 更新为 `downloading`
2. 使用 `aria2c` 下载链接文件中的数据
3. `tar` 模式自动解包并整理文件
4. 校验 `MD5.txt`
5. MD5 校验成功后，仅扫描项目目录**顶层**中匹配 `configs/local_server.yaml` 中 `fastq_suffix` 的文件
6. 按样本名 glob 该样本的全部 FASTQ 文件：1 个文件为 SE，2 个文件为 PE
7. 读取第一条序列长度，组合为 `SE100` / `PE150` 形式的 `method`
8. 汇总样本文件大小，格式化为 `1024.2MB` 形式的 `size`
9. 计算样本文件 MD5；双端格式为 `R1:md5\nR2:md5`，单端直接保存 md5
10. 将 `sample_name / method / size / md5` 写入 `samples` 表；重复样本更新元数据
11. 成功时更新为 `succeed` 并写入 `succeed_at`；任一步失败更新为 `error`

服务器本地化配置位于 `apis/configs/local_server.yaml`（当前主要提供下载路径、软件路径和解析参数，后续可扩展分析路径等）：

```yaml
TargetDatabase: "/home/novo/bioinfo/develop/task.postgresql_try/rawdata"
TmpDir: "/home/novo/bioinfo/develop/task.postgresql_try/rawdata/metalinks"
aria2_tool: "/usr/bin/aria2c"
threads: 4
chunks: 8
fastq_suffix:
  - "_1.fq.gz"
```

---

## 5. 样本相关路由：`router_samples.py`

### 5.1 查询用户样本

**`GET /samples`**

查询当前用户所有数据集中的样本，支持按样本名、数据集、方法、创建时间筛选。

查询参数：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `user_id` | integer | 是 | 当前用户 ID |
| `sample_name` | string | 否 | 样本名，模糊匹配 |
| `dataset_name` | string | 否 | 数据集名称，精确匹配 |
| `method` | string | 否 | 方法，模糊匹配，例如 `PE150` |
| `submitter_name` | string | 否 | 提交用户名，模糊匹配（管理员筛选） |
| `submitter_id` | integer | 否 | 提交用户 ID（管理员筛选） |
| `created_start` | datetime | 否 | 创建时间起点，ISO 8601 |
| `created_end` | datetime | 否 | 创建时间终点，ISO 8601 |

所有筛选条件相互独立，同时提供时取交集。

请求示例：

```text
GET /samples?user_id=1
GET /samples?user_id=1&dataset_name=GSE12345
GET /samples?user_id=1&sample_name=sample&method=PE&created_start=2026-12-01T00:00:00%2B08:00
```

成功响应示例：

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
        "md5": "R1:aaaa...\nR2:bbbb...",
        "created_at": "2026-12-11T15:30:00+08:00"
      }
    ],
    "total": 1
  },
  "message": "查询成功"
}
```

说明：

- 结果通过 `samples.dataset_id` 关联 `datasets.submitter_id`
- 普通用户仅返回自己的样本；`user_id` 等于 `admin_user_id` 时返回所有用户样本（见 1.5）
- 按样本创建时间从新到旧排序
- 单端样本的 `md5` 直接保存文件 MD5；双端样本格式为 `R1:md5\nR2:md5`

### 5.2 导出样本 Excel

**`GET /samples/export`**

使用与 `GET /samples` 完全相同的筛选参数，返回 `.xlsx` 文件。

请求示例：

```text
GET /samples/export?user_id=1&method=PE150
```

响应：

- `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- `Content-Disposition: attachment; filename="samples_YYYYMMDD_HHMMSS.xlsx"`

Excel 列：

1. 样本名
2. 数据集编号
3. method
4. size
5. MD5
6. 创建时间

管理员导出时额外增加：

- 提交用户
- 用户 ID

列顺序为：样本名、数据集编号、提交用户、用户 ID、method、size、MD5、创建时间。

前端在样本管理弹窗中点击“导出 Excel”即可下载当前筛选结果。

### 5.3 历史样本元数据回填

旧版本下载的样本可能只有样本名，`method / size / md5` 为空。使用：

```bash
# 默认只预览, 不写库
python apis/backfill_samples.py

# 实际更新
python apis/backfill_samples.py --apply

# 只处理指定数据集
python apis/backfill_samples.py --apply --dataset X101SC26021935-Z01-J285
```

脚本只更新数据库中已存在的样本行，不插入缺失样本，也不修改数据集状态。

---

## 6. 数据集状态说明

| 状态 | 含义 | 前端颜色 |
|---|---|---|
| `queued` | 排队中 | 黄色 |
| `downloading` | 下载中 | 黄色 |
| `succeed` | 下载成功 | 绿色 |
| `error` | 下载失败 | 红色 |

---

## 7. 前端调用约定

前端所有接口路径来自 `htmls/config.routes.js`：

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

登录成功后前端保存 `nmop.user_id`，进入数据下载页面时通过 `user_id` 查询当前用户的数据集。
