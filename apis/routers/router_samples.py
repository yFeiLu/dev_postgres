"""NMOP 样本相关接口.

提供当前用户样本的筛选查询和 Excel 导出能力.
数据库操作统一通过 ``utils.postgres_operation.Operator`` 完成.
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from utils.postgres_operation import (
    ConfigurationError,
    DatabaseError,
    Operator,
    load_config,
)

logger = logging.getLogger("nmop.samples")

router = APIRouter(tags=["samples"])


def api_result(
    code: int,
    message: str,
    data: dict[str, Any] | None = None,
) -> JSONResponse:
    """统一返回格式: {code, data, message}."""
    return JSONResponse(
        status_code=code,
        content={"code": code, "data": data or {}, "message": message},
    )


def serialize_sample(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_name": row["sample_name"],
        "dataset_name": row["dataset_name"],
        "submitter_id": row.get("submitter_id"),
        "submitter_name": row.get("submitter_name") or "",
        "method": row.get("method") or "",
        "size": row.get("size") or "",
        "md5": row.get("md5") or "",
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


def validate_time_range(
    start: datetime | None,
    end: datetime | None,
) -> str | None:
    """校验创建时间范围, 合法返回 None."""
    if start is None or end is None:
        return None
    try:
        invalid = start > end
    except TypeError:
        invalid = start.replace(tzinfo=None) > end.replace(tzinfo=None)
    if invalid:
        return "创建时间的起始时间不能晚于结束时间"
    return None


def fetch_sample_rows(
    user_id: int,
    dataset_name: str | None,
    sample_name: str | None,
    method: str | None,
    submitter_name: str | None,
    submitter_id: int | None,
    created_start: datetime | None,
    created_end: datetime | None,
) -> tuple[list[dict[str, Any]], bool]:
    with Operator(load_config()) as operator:
        rows = operator.list_samples(
            user_id=user_id,
            dataset_name=dataset_name,
            sample_name=sample_name,
            method=method,
            submitter_name=submitter_name,
            submitter_id=submitter_id,
            created_start=created_start,
            created_end=created_end,
        )
        return rows, operator.is_admin(user_id)


def clean_filter(value: str | None) -> str | None:
    return (value or "").strip() or None


@router.get("/samples")
def list_samples(
    user_id: int = Query(..., ge=1, description="当前用户 ID"),
    sample_name: str | None = Query(None, description="样本名, 模糊匹配"),
    dataset_name: str | None = Query(None, description="数据集名称, 精确匹配"),
    method: str | None = Query(None, description="测序方法, 模糊匹配"),
    submitter_name: str | None = Query(None, description="提交用户名, 模糊匹配"),
    submitter_id: int | None = Query(None, description="提交用户 ID"),
    created_start: datetime | None = Query(None, description="创建时间起点"),
    created_end: datetime | None = Query(None, description="创建时间终点"),
) -> JSONResponse:
    """查询当前用户的样本, 所有筛选条件相互独立并取交集."""
    error = validate_time_range(created_start, created_end)
    if error:
        return api_result(400, f"查询失败: {error}")

    try:
        rows, _ = fetch_sample_rows(
            user_id=user_id,
            dataset_name=clean_filter(dataset_name),
            sample_name=clean_filter(sample_name),
            method=clean_filter(method),
            submitter_name=clean_filter(submitter_name),
            submitter_id=submitter_id,
            created_start=created_start,
            created_end=created_end,
        )
        items = [serialize_sample(row) for row in rows]
        return api_result(
            200,
            "查询成功",
            {"items": items, "total": len(items)},
        )
    except ConfigurationError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, "查询失败: 数据库配置错误")
    except DatabaseError as exc:
        logger.exception("查询样本时数据库操作失败: %s", exc)
        return api_result(500, "查询失败: 数据库操作异常，请稍后重试")


@router.get("/samples/export", response_model=None)
def export_samples(
    user_id: int = Query(..., ge=1, description="当前用户 ID"),
    sample_name: str | None = Query(None, description="样本名, 模糊匹配"),
    dataset_name: str | None = Query(None, description="数据集名称, 精确匹配"),
    method: str | None = Query(None, description="测序方法, 模糊匹配"),
    submitter_name: str | None = Query(None, description="提交用户名, 模糊匹配"),
    submitter_id: int | None = Query(None, description="提交用户 ID"),
    created_start: datetime | None = Query(None, description="创建时间起点"),
    created_end: datetime | None = Query(None, description="创建时间终点"),
):
    """按当前筛选条件导出样本为 Excel 文件."""
    error = validate_time_range(created_start, created_end)
    if error:
        return api_result(400, f"导出失败: {error}")

    try:
        rows, is_admin = fetch_sample_rows(
            user_id=user_id,
            dataset_name=clean_filter(dataset_name),
            sample_name=clean_filter(sample_name),
            method=clean_filter(method),
            submitter_name=clean_filter(submitter_name),
            submitter_id=submitter_id,
            created_start=created_start,
            created_end=created_end,
        )
    except ConfigurationError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, "导出失败: 数据库配置错误")
    except DatabaseError as exc:
        logger.exception("导出样本时数据库操作失败: %s", exc)
        return api_result(500, "导出失败: 数据库操作异常，请稍后重试")

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "samples"

    header_fill = PatternFill("solid", fgColor="FFE4D1")
    header_font = Font(bold=True)

    headers = ["样本名", "数据集编号"]
    if is_admin:
        headers.extend(["提交用户", "用户id"])
    headers.extend(["method", "size", "MD5", "创建时间"])

    for column, header in enumerate(headers, start=1):
        cell = worksheet.cell(row=1, column=column, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    md5_column = 7 if is_admin else 5
    for row_index, row in enumerate(rows, start=2):
        created_at = row.get("created_at")
        values: list[Any] = [
            row.get("sample_name") or "",
            row.get("dataset_name") or "",
        ]
        if is_admin:
            values.extend([
                row.get("submitter_name") or "",
                row.get("submitter_id") if row.get("submitter_id") is not None else "",
            ])
        values.extend([
            row.get("method") or "",
            row.get("size") or "",
            row.get("md5") or "",
            created_at.strftime("%Y-%m-%d %H:%M:%S") if created_at else "",
        ])

        for column, value in enumerate(values, start=1):
            cell = worksheet.cell(row=row_index, column=column, value=value)
            if column == md5_column:
                cell.alignment = Alignment(wrap_text=True, vertical="top")

    widths = [30, 32, 20, 10, 12, 14, 75, 22] if is_admin else [30, 32, 12, 14, 75, 22]
    for column, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(column)].width = width
    worksheet.freeze_panes = "A2"

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)

    filename = f"samples_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
