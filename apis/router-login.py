"""NMOP 登录相关接口.

实现 FastAPI 接口:
    POST /signup  注册
    POST /signin  登录

数据库连接参数全部从 ``apis/config.postgres.yaml`` 读取, 通过 psycopg2 连接;
密码使用 argon2 的 ``PasswordHasher`` 生成与校验.

本模块只定义路由, 由 ``apis/app.py`` 聚合后统一提供正式 API 服务::

    python apis/app.py
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import psycopg2
import yaml
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

logger = logging.getLogger("nmop.auth")

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.postgres.yaml"

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
USERNAME_RE = re.compile(r"^[\w.\-]{2,50}$", re.UNICODE)

PASSWORD_HASHER = PasswordHasher()

router = APIRouter(tags=["auth"])


# ---------------------------------------------------------------------------
# 请求体
# ---------------------------------------------------------------------------
class SignUpRequest(BaseModel):
    username: str = ""
    email: str = ""
    password: str = ""


class SignInRequest(BaseModel):
    email: str = ""
    password: str = ""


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


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def validate_username(username: str) -> str | None:
    """校验用户名, 合法返回 None, 否则返回错误原因."""
    if not username:
        return "用户名不能为空"
    if not (2 <= len(username) <= 50):
        return "用户名长度应为 2-50 个字符"
    if not USERNAME_RE.fullmatch(username):
        return "用户名只能包含中英文、数字、下划线、点和短横线"
    return None


def validate_email(email: str) -> str | None:
    """校验邮箱, 合法返回 None, 否则返回错误原因."""
    if not email:
        return "邮箱不能为空"
    if len(email) > 255:
        return "邮箱长度不能超过 255 个字符"
    if not EMAIL_RE.fullmatch(email):
        return "邮箱格式不正确"
    return None


def validate_password(password: str) -> str | None:
    """校验密码, 合法返回 None, 否则返回错误原因."""
    if not password:
        return "密码不能为空"
    if len(password) < 6:
        return "密码长度不能少于 6 个字符"
    if len(password) > 128:
        return "密码长度不能超过 128 个字符"
    return None


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
@router.post("/signup")
def signup(payload: SignUpRequest) -> JSONResponse:
    """注册接口.

    校验用户名/邮箱格式与邮箱唯一性后写入 users 表, 密码经 argon2 哈希.
    """
    username = (payload.username or "").strip()
    email = normalize_email(payload.email)
    password = payload.password or ""

    for error in (
        validate_username(username),
        validate_email(email),
        validate_password(password),
    ):
        if error:
            return api_result(400, f"注册失败: {error}")

    conn = None
    try:
        conn = get_connection()
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    "SELECT 1 FROM users WHERE lower(email) = %s LIMIT 1",
                    (email,),
                )
                if cur.fetchone() is not None:
                    return api_result(400, "注册失败: 该邮箱已被注册")

                password_hash = PASSWORD_HASHER.hash(password)
                cur.execute(
                    """
                    INSERT INTO users (username, email, password_hash)
                    VALUES (%s, %s, %s)
                    RETURNING id, username, email
                    """,
                    (username, email, password_hash),
                )
                user = cur.fetchone()

        return api_result(
            200,
            "注册成功，欢迎加入 NMOP 多组学分析平台",
            {
                "id": user["id"],
                "username": user["username"],
                "email": user["email"],
            },
        )
    except psycopg2.errors.UniqueViolation:
        # 并发情况下由数据库唯一约束兜底
        return api_result(400, "注册失败: 该邮箱已被注册")
    except psycopg2.Error as exc:
        logger.exception("注册时数据库操作失败: %s", exc)
        return api_result(500, "注册失败: 数据库操作异常，请稍后重试")
    except RuntimeError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, f"注册失败: {exc}")
    finally:
        if conn is not None:
            conn.close()


@router.post("/signin")
def signin(payload: SignInRequest) -> JSONResponse:
    """登录接口.

    根据邮箱查询 users 表, 并使用 argon2 校验密码.
    """
    email = normalize_email(payload.email)
    password = payload.password or ""

    if not email or not password:
        return api_result(400, "登录失败: 邮箱和密码不能为空")

    email_error = validate_email(email)
    if email_error:
        return api_result(400, f"登录失败: {email_error}")

    conn = None
    try:
        conn = get_connection()
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT id, username, email, password_hash
                    FROM users
                    WHERE lower(email) = %s
                    LIMIT 1
                    """,
                    (email,),
                )
                user = cur.fetchone()

                if user is None:
                    return api_result(400, "登录失败: 邮箱或密码错误")

                try:
                    PASSWORD_HASHER.verify(user["password_hash"], password)
                except (VerificationError, InvalidHashError):
                    return api_result(400, "登录失败: 邮箱或密码错误")

                # 哈希参数升级后自动更新
                if PASSWORD_HASHER.check_needs_rehash(user["password_hash"]):
                    cur.execute(
                        """
                        UPDATE users
                        SET password_hash = %s, updated_at = CURRENT_TIMESTAMP
                        WHERE lower(email) = %s
                        """,
                        (PASSWORD_HASHER.hash(password), email),
                    )

        return api_result(
            200,
            "登录成功，欢迎回来",
            {
                "id": user["id"],
                "username": user["username"],
                "email": user["email"],
            },
        )
    except psycopg2.Error as exc:
        logger.exception("登录时数据库操作失败: %s", exc)
        return api_result(500, "登录失败: 数据库操作异常，请稍后重试")
    except RuntimeError as exc:
        logger.exception("读取数据库配置失败: %s", exc)
        return api_result(500, f"登录失败: {exc}")
    finally:
        if conn is not None:
            conn.close()
