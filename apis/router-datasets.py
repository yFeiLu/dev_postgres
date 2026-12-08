"""NMOP 数据集相关接口.

实现 FastAPI 接口:
    POST /datasets          提交下载任务 (创建数据集记录)
    GET  /datasets          查询当前用户的全部数据集 (分页)
    POST /datasets/search   按条件精确查询当前用户的数据集 (分页)

数据库连接参数全部从 ``apis/config.postgres.yaml`` 读取, 通过 psycopg2 连接.
本模块只定义路由, 由 ``apis/app.py`` 聚合后统一提供正式 API 服务.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg2
import yaml
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, Field

logger = logging.getLogger("nmop.datasets")

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.postgres.yaml"

ALLOWED_STATUSES = ("queued", "downloading", "succeed", "error")

router = APIRouter(tags=["datasets"])


# ---------------------------------------------------------------------------
# 请求体
# ---------------------------------------------------------------------------
class DatasetCreateRequest(BaseModel):
    dataset_name: str = ""
    user_id: int = 0


class DatasetSearchRequest(BaseModel):
    user_id: int = 0
    dataset_name: str | None = None
    submit_start: datetime | None = None
    submit_end: datetime | None = None
    succeed_start: datetime | None = None
    succeed_end: datetime | None = None
    statuses: list[str] = Field(default_factory=list)
    page: int = 1
    page_size: int = 10


# ---------------------------------------------------------------------------
# 配置与数据库连接
# ---------------------------------------------------------------------------
def load_db_config() -> dict[str, Any]:
    """从 config.postgres.yaml 读取数据库连接参数."""
    if not CONFIG_PATH.is_file():
        raise RuntimeError(f"数据库配置文件不存在: {CONFIG_PATH}")

    with CONFIG_PATH.open("r", encoding="utf-8") as fh:
        config = yaml.safe_load(fh) or {}

    if not isinstance(config, dict):
        raise RuntimeError("数据库配置文件格式错误, 应为 YAML 映射")

    host = config.get("host") or config.get("ip")
    port = config.get("port")
    database = config.get("database")
    user = config.get("user")
    password = config.get("password")

    missing = [
        name for name, value in (
            ("host (或 ip)", host),
            ("port", port),
            ("database", database),
            ("user", user),
            ("password", password),
        )
        if value in (None, "")
    ]
    if missing:
        raise RuntimeError("数据库配置缺少字段: " + ", ".join(missing))

    return {
        "host": str(host),
        "port": int(port),
        "dbname": str(database),
        "user": str(user),
        "password": str(password),
        "connect_timeout": int(config.get("connect_timeout", 5)),
    }


def get_connection() -> psycopg2.extensions.connection:
    """创建一个新的数据库连接 (每次请求独立连接, 请求结束后关闭)."""
    return psycopg2.connect(**load_db_config())


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def api_result(code: int, message: str, data: dict[str, Any] | None = None) -> JSONResponse:
    """统一返回格式: {code, data, message}."""
    return JSONResponse(
        status_code=code,
        content={"code": code, "data": data or {}, "message": message},
    )


def normalize_page(page: int, page_size: int) -> tuple[int, int]:
    """规范化分页参数, page_size 最大 100."""
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 10)))
    return page, page_size


def like_pattern(value: str) -> str:
    """构造安全的 ILIKE 模糊匹配模式 (使用 ! 作为转义符)."""
    escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"


def serialize_dataset(row: dict[str, Any]) -> dict[str, Any]:
    """把数据库行转换为接口返回结构."""
    return {
        "dataset_name": row["dataset_name"],
        "submit_at": row["submit_at"].isoformat() if row["submit_at"] else None,
        "succeed_at": row["succeed_at"].isoformat() if row["succeed_at"] else None,
        "status": row["status"],
    }


def page_payload(
    items: list[dict[str, Any]],
    total: int,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    total_pages = max(1, math.ceil(total / page_size)) if total else 1
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def fetch_dataset_page(
    user_id: int,
    conditions: list[str],
    condition_params: list[Any],
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """按条件查询某一页数据集, 返回 (items, total)."""
    where_sql = " AND ".join(["d.submitter_id = %s"] + conditions)
    params = [user_id] + condition_params
    offset = (page - 1) * page_size

    conn = None
    try:
        conn = get_connection()
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    f"SELECT count(*) AS total FROM datasets d WHERE {where_sql}",
                    params,
                )
                total = int(cur.fetchone()["total"])

                cur.execute(
                    f"""
                    SELECT d.dataset_name, d.submit_at, d.succeed_at, d.status
                    FROM datasets d
                    WHERE {where_sql}
                    ORDER BY d.submit_at DESC, d.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    params + [page_size, offset],
                )
                items = [serialize_dataset(row) for row in cur.fetchall()]
    finally:
        if conn is not None:
            conn.close()

    return items, total


def validate_time_range(
    label: str,
    start: datetime | None,
    end: datetime | None,
) -> str | None:
    """校验时间范围, 合法返回 None."""
    if start is None or end is None:
        return None
    try:
        invalid = start > end
    except TypeError:
        # 兼容一个带时区、一个不带时区的情况
        invalid = start.replace(tzinfo=None) > end.replace(tzinfo=None)
    if invalid:
        return f"{label}的起始时间不能晚于结束时间"
    return None


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
@router.post("/datasets")
def create_dataset(payload: DatasetCreateRequest) -> JSONResponse:
    """提交下载任务.

    当前仅把数据集名称和提交者写入 datasets 表, 状态默认为 queued;
    下载链接文件与格式类型暂由前端保存, 不落库.
    """
    dataset_name = (payload.dataset_name or "").strip()
    user_id = payload.user_id

    if not dataset_name:
        return api_result(400, "提交失败: 数据集编号不能为空")
    if len(dataset_name) > 255:
        return api_result(400, "提交失败: 数据集编号长度不能超过 255 个字符")
    if not isinstance(user_id, int) or user_id <= 0:
        return api_result(400, "提交失败: 用户 ID 无效")

    conn = None
    try:
        conn = get_connection()
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT 1 FROM users WHERE id = %s", (user_id,))
                if cur.fetchone() is None:
                    return api_result(400, "提交失败: 用户不存在")

                cur.execute(
                    """
                    INSERT INTO datasets (dataset_name, submitter_id)
                    VALUES (%s, %s)
                    RETURNING id, dataset_name, submit_at, succeed_at, status
                    """,
                    (dataset_name, user_id),
                )
                row = cur.fetchone()

        data = {"id": row["id"], **serialize_dataset(row)}
        return api_result(200, "下载任务提交成功", data)
    except psycopg2.errors.UniqueViolation:
        return api_result(400, "提交失败: 该数据集编号已存在")
    except psycopg2.errors.ForeignKeyViolation:
        return api_result(400, "提交失败: 用户不存在")
    except psycopg2.Error as exc:
        logger.exception("提交下载任务时数据库操作失败: %s", exc)
        return api_result(500, "提交失败: 数据库操作异常，请稍后重试")
    except RuntimeError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, f"提交失败: {exc}")
    finally:
        if conn is not None:
            conn.close()


@router.get("/datasets")
def list_user_datasets(
    user_id: int = Query(..., ge=1, description="当前用户 ID"),
    page: int = Query(1, ge=1, description="页码, 从 1 开始"),
    page_size: int = Query(10, ge=1, le=100, description="每页条数, 默认 10"),
) -> JSONResponse:
    """查询当前用户提交的全部数据集, 按提交时间从新到旧排序."""
    page, page_size = normalize_page(page, page_size)

    try:
        items, total = fetch_dataset_page(user_id, [], [], page, page_size)
        return api_result(200, "查询成功", page_payload(items, total, page, page_size))
    except psycopg2.Error as exc:
        logger.exception("查询用户数据集时数据库操作失败: %s", exc)
        return api_result(500, "查询失败: 数据库操作异常，请稍后重试")
    except RuntimeError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, f"查询失败: {exc}")


@router.post("/datasets/search")
def search_datasets(payload: DatasetSearchRequest) -> JSONResponse:
    """按条件精确查询当前用户的数据集.

    各条件相互独立, 同时提供时取交集:
      - dataset_name: 模糊匹配
      - submit_start / submit_end: 提交时间范围
      - succeed_start / succeed_end: 完成时间范围
      - statuses: 任务状态多选
    """
    if payload.user_id <= 0:
        return api_result(400, "查询失败: 用户 ID 无效")

    page, page_size = normalize_page(payload.page, payload.page_size)

    conditions: list[str] = []
    params: list[Any] = []

    dataset_name = (payload.dataset_name or "").strip()
    if dataset_name:
        conditions.append("d.dataset_name ILIKE %s ESCAPE '!'")
        params.append(like_pattern(dataset_name))

    if payload.submit_start is not None:
        conditions.append("d.submit_at >= %s")
        params.append(payload.submit_start)
    if payload.submit_end is not None:
        conditions.append("d.submit_at <= %s")
        params.append(payload.submit_end)

    if payload.succeed_start is not None:
        conditions.append("d.succeed_at >= %s")
        params.append(payload.succeed_start)
    if payload.succeed_end is not None:
        conditions.append("d.succeed_at <= %s")
        params.append(payload.succeed_end)

    if payload.statuses:
        invalid = [status for status in payload.statuses if status not in ALLOWED_STATUSES]
        if invalid:
            return api_result(400, "查询失败: 无效的任务状态 " + ", ".join(invalid))
        conditions.append("d.status = ANY(%s)")
        params.append(payload.statuses)

    for label, start, end in (
        ("提交时间", payload.submit_start, payload.submit_end),
        ("完成时间", payload.succeed_start, payload.succeed_end),
    ):
        error = validate_time_range(label, start, end)
        if error:
            return api_result(400, f"查询失败: {error}")

    try:
        items, total = fetch_dataset_page(
            payload.user_id, conditions, params, page, page_size
        )
        return api_result(200, "查询成功", page_payload(items, total, page, page_size))
    except psycopg2.Error as exc:
        logger.exception("精确查询数据集时数据库操作失败: %s", exc)
        return api_result(500, "查询失败: 数据库操作异常，请稍后重试")
    except RuntimeError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, f"查询失败: {exc}")
