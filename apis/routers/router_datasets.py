"""NMOP 数据集相关接口.

实现 FastAPI 接口:
    POST /datasets          提交下载任务 (创建数据集记录)
    GET  /datasets          查询当前用户的全部数据集 (分页)
    POST /datasets/search   按条件精确查询当前用户的数据集 (分页)

数据库连接与操作统一由 ``utils.postgres_operation.Operator`` 提供.
本模块只定义路由, 由 ``apis/app.py`` 聚合后统一提供正式 API 服务.
"""

from __future__ import annotations

import io
import logging
import math
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from utils.postgres_operation import (
    DATASET_STATUSES,
    ConfigurationError,
    DatabaseError,
    DuplicateRecordError,
    ForeignKeyViolationError,
    Operator,
    RecordNotFoundError,
    load_config,
)

logger = logging.getLogger("nmop.datasets")

ALLOWED_STATUSES = DATASET_STATUSES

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
    submitter_name: str | None = None
    submitter_id: int | None = None
    submit_start: datetime | None = None
    submit_end: datetime | None = None
    succeed_start: datetime | None = None
    succeed_end: datetime | None = None
    statuses: list[str] = Field(default_factory=list)
    page: int = 1
    page_size: int = 10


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


def serialize_dataset(row: dict[str, Any]) -> dict[str, Any]:
    """把数据库行转换为接口返回结构."""
    return {
        "dataset_name": row["dataset_name"],
        "submitter_id": row.get("submitter_id"),
        "submitter_name": row.get("submitter_name") or "",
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


def validate_dataset_filters(
    statuses: list[str] | None,
    submit_start: datetime | None,
    submit_end: datetime | None,
    succeed_start: datetime | None,
    succeed_end: datetime | None,
) -> str | None:
    """校验数据集筛选条件, 合法返回 None."""
    if statuses:
        invalid = [status for status in statuses if status not in ALLOWED_STATUSES]
        if invalid:
            return "无效的任务状态 " + ", ".join(invalid)

    for label, start, end in (
        ("提交时间", submit_start, submit_end),
        ("完成时间", succeed_start, succeed_end),
    ):
        error = validate_time_range(label, start, end)
        if error:
            return error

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
    if (
        "/" in dataset_name
        or "\\" in dataset_name
        or dataset_name in {".", ".."}
    ):
        return api_result(400, "提交失败: 数据集编号不能包含路径分隔符")
    if not isinstance(user_id, int) or user_id <= 0:
        return api_result(400, "提交失败: 用户 ID 无效")

    try:
        with Operator(load_config()) as operator:
            row = operator.create_dataset(dataset_name, user_id)

        data = {"id": row["id"], **serialize_dataset(row)}
        return api_result(200, "下载任务提交成功", data)
    except DuplicateRecordError:
        return api_result(400, "提交失败: 该数据集编号已存在")
    except (RecordNotFoundError, ForeignKeyViolationError):
        return api_result(400, "提交失败: 用户不存在")
    except ConfigurationError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, "提交失败: 数据库配置错误")
    except DatabaseError as exc:
        logger.exception("提交下载任务时数据库操作失败: %s", exc)
        return api_result(500, "提交失败: 数据库操作异常，请稍后重试")


@router.get("/datasets")
def list_user_datasets(
    user_id: int = Query(..., ge=1, description="当前用户 ID"),
    page: int = Query(1, ge=1, description="页码, 从 1 开始"),
    page_size: int = Query(10, ge=1, le=100, description="每页条数, 默认 10"),
) -> JSONResponse:
    """查询当前用户提交的全部数据集, 按提交时间从新到旧排序."""
    page, page_size = normalize_page(page, page_size)

    try:
        with Operator(load_config()) as operator:
            rows, total = operator.query_datasets(
                user_id=user_id,
                page=page,
                page_size=page_size,
            )

        items = [serialize_dataset(row) for row in rows]
        return api_result(200, "查询成功", page_payload(items, total, page, page_size))
    except ConfigurationError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, "查询失败: 数据库配置错误")
    except DatabaseError as exc:
        logger.exception("查询用户数据集时数据库操作失败: %s", exc)
        return api_result(500, "查询失败: 数据库操作异常，请稍后重试")


@router.get("/datasets/export", response_model=None)
def export_datasets(
    user_id: int = Query(..., ge=1, description="当前用户 ID"),
    dataset_name: str | None = Query(None, description="数据集名称, 模糊匹配"),
    submitter_name: str | None = Query(None, description="提交用户名, 模糊匹配"),
    submitter_id: int | None = Query(None, description="提交用户 ID"),
    submit_start: datetime | None = Query(None, description="提交时间起点"),
    submit_end: datetime | None = Query(None, description="提交时间终点"),
    succeed_start: datetime | None = Query(None, description="完成时间起点"),
    succeed_end: datetime | None = Query(None, description="完成时间终点"),
    statuses: list[str] | None = Query(None, description="任务状态, 可重复传入"),
):
    """按当前筛选条件导出数据集任务列表为 Excel."""
    error = validate_dataset_filters(
        statuses,
        submit_start,
        submit_end,
        succeed_start,
        succeed_end,
    )
    if error:
        return api_result(400, f"导出失败: {error}")

    try:
        with Operator(load_config()) as operator:
            is_admin = operator.is_admin(user_id)
            rows = operator.query_all_datasets(
                user_id=user_id,
                dataset_name=dataset_name,
                submitter_name=submitter_name,
                submitter_id=submitter_id,
                submit_start=submit_start,
                submit_end=submit_end,
                succeed_start=succeed_start,
                succeed_end=succeed_end,
                statuses=statuses,
            )
    except ConfigurationError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, "导出失败: 数据库配置错误")
    except DatabaseError as exc:
        logger.exception("导出数据集时数据库操作失败: %s", exc)
        return api_result(500, "导出失败: 数据库操作异常，请稍后重试")

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "datasets"

    headers = ["数据集"]
    if is_admin:
        headers.extend(["提交用户", "用户id"])
    headers.extend(["提交时间", "完成时间", "任务状态"])
    header_fill = PatternFill("solid", fgColor="FFE4D1")
    header_font = Font(bold=True)
    for column, header in enumerate(headers, start=1):
        cell = worksheet.cell(row=1, column=column, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row_index, row in enumerate(rows, start=2):
        submit_at = row.get("submit_at")
        succeed_at = row.get("succeed_at")
        values: list[Any] = [row.get("dataset_name") or ""]
        if is_admin:
            values.extend([
                row.get("submitter_name") or "",
                row.get("submitter_id") if row.get("submitter_id") is not None else "",
            ])
        values.extend([
            submit_at.strftime("%Y-%m-%d %H:%M:%S") if submit_at else "",
            succeed_at.strftime("%Y-%m-%d %H:%M:%S") if succeed_at else "",
            row.get("status") or "",
        ])
        for column, value in enumerate(values, start=1):
            worksheet.cell(row=row_index, column=column, value=value)

    widths = [42, 20, 10, 22, 22, 14] if is_admin else [42, 22, 22, 14]
    for column, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(column)].width = width
    worksheet.freeze_panes = "A2"

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)

    filename = f"datasets_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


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

    error = validate_dataset_filters(
        payload.statuses,
        payload.submit_start,
        payload.submit_end,
        payload.succeed_start,
        payload.succeed_end,
    )
    if error:
        return api_result(400, f"查询失败: {error}")

    try:
        with Operator(load_config()) as operator:
            rows, total = operator.query_datasets(
                user_id=payload.user_id,
                page=page,
                page_size=page_size,
                dataset_name=payload.dataset_name,
                submitter_name=payload.submitter_name,
                submitter_id=payload.submitter_id,
                submit_start=payload.submit_start,
                submit_end=payload.submit_end,
                succeed_start=payload.succeed_start,
                succeed_end=payload.succeed_end,
                statuses=payload.statuses,
            )

        items = [serialize_dataset(row) for row in rows]
        return api_result(200, "查询成功", page_payload(items, total, page, page_size))
    except ConfigurationError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, "查询失败: 数据库配置错误")
    except DatabaseError as exc:
        logger.exception("精确查询数据集时数据库操作失败: %s", exc)
        return api_result(500, "查询失败: 数据库操作异常，请稍后重试")
