# NMOP API 说明文档

本文档说明 NMOP 平台 FastAPI 服务的框架结构，以及 `apis/router-*.py` 中各接口的输入输出规范。

## 1. 服务框架结构

```text
task.postgresql_try/
├── apis/
│   ├── app.py                  # 聚合入口：自动发现并注册 router-*.py
│   ├── config.postgres.yaml    # 数据库连接与表结构配置
│   ├── router-login.py         # 登录 / 注册路由
│   └── router-datasets.py      # 数据集 / 下载任务路由
└── htmls/
    ├── config.routes.js        # 前端统一路由与接口地址配置
    ├── login.html              # 登录 / 注册页面
    ├── dashboard.html          # 登录后工作台
    └── downloads.html          # 数据下载模块页面
```

### 1.1 聚合方式

`apis/app.py` 会扫描 `apis/router-*.py`，加载每个模块中名为 `router` 的 `APIRouter` 对象并注册到同一个 FastAPI 应用。新增路由时只需创建 `router-xxx.py` 并定义 `router`，无需修改 `app.py`。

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

所有路由通过 `psycopg2` 连接 PostgreSQL，连接参数统一从 `apis/config.postgres.yaml` 读取，不在路由脚本中硬编码。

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

---

## 2. 登录相关路由：`router-login.py`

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
    "email": "zhangsan@example.com"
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
    "email": "zhangsan@example.com"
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

## 3. 数据集相关路由：`router-datasets.py`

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
- 下载链接文件和格式类型目前仅在前端表单中使用，尚未落库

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
- 结果按 `submit_at` 从新到旧排序，同一时间按 `id` 倒序
- 返回字段固定为 `dataset_name`、`submit_at`、`succeed_at`、`status`

### 3.3 精确查询数据集

**`POST /datasets/search`**

请求体：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `user_id` | integer | 是 | 当前用户 ID |
| `dataset_name` | string | 否 | 数据集名称，模糊匹配（`ILIKE`） |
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

---

## 4. 数据集状态说明

| 状态 | 含义 | 前端颜色 |
|---|---|---|
| `queued` | 排队中 | 黄色 |
| `downloading` | 下载中 | 黄色 |
| `succeed` | 下载成功 | 绿色 |
| `error` | 下载失败 | 红色 |

---

## 5. 前端调用约定

前端所有接口路径来自 `htmls/config.routes.js`：

```js
window.NMOP_ROUTES = {
  apiBase: "http://192.168.2.12:20088",
  endpoints: {
    signin: "/signin",
    signup: "/signup",
    datasets: "/datasets",
    datasetsSearch: "/datasets/search"
  },
  pages: {
    login: "login.html",
    dashboard: "dashboard.html",
    downloads: "downloads.html"
  }
};
```

登录成功后前端保存 `nmop.user_id`，进入数据下载页面时通过 `user_id` 查询当前用户的数据集。
