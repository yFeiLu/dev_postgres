"""
给所有接口提供统一的数据库操作.

设计目标:
1. ``Operator`` 封装 psycopg2 连接及增删改查, router 中不再直接写连接逻辑与 SQL;
2. 每次接口请求创建一个 ``Operator`` 实例, 请求结束时通过上下文管理器关闭连接;
3. 将 psycopg2 异常转换为自定义异常, router 不直接依赖 psycopg2;
4. ``init_database()`` 根据 configs/postgres_server.yaml 中的表结构创建缺失的数据表,
   数据库本身仍由人工创建, 该函数仅用于手动初始化表结构.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping, Sequence

import psycopg2
import yaml
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

logger = logging.getLogger("nmop.postgres")

BASE_DIR = Path(__file__).resolve().parent
APIS_DIR = BASE_DIR.parent
CONFIG_PATH = APIS_DIR / "configs" / "postgres_server.yaml"

DATASET_STATUSES = ("queued", "downloading", "succeed", "error")
ON_DELETE_ACTIONS = {
    "CASCADE",
    "RESTRICT",
    "SET NULL",
    "SET DEFAULT",
    "NO ACTION",
}


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------
class PostgresOperationError(Exception):
    """数据库操作相关异常基类."""


class ConfigurationError(PostgresOperationError):
    """数据库配置缺失或格式错误."""


class DatabaseError(PostgresOperationError):
    """数据库操作失败."""


class DatabaseConnectionError(DatabaseError):
    """数据库连接失败."""


class DuplicateRecordError(DatabaseError):
    """违反唯一约束, 记录已存在."""


class RecordNotFoundError(DatabaseError):
    """需要关联的记录不存在."""


class ForeignKeyViolationError(DatabaseError):
    """违反外键约束."""


# ---------------------------------------------------------------------------
# 配置读取
# ---------------------------------------------------------------------------
def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """读取数据库配置文件, 默认读取 apis/configs/postgres_server.yaml."""
    config_path = Path(path).expanduser() if path else CONFIG_PATH
    if not config_path.is_file():
        raise ConfigurationError(f"数据库配置文件不存在: {config_path}")

    try:
        with config_path.open("r", encoding="utf-8") as fh:
            config = yaml.safe_load(fh) or {}
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"数据库配置文件格式错误: {exc}") from exc

    if not isinstance(config, dict):
        raise ConfigurationError("数据库配置文件格式错误, 应为 YAML 映射")

    return config


def get_db_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """从完整配置中提取 psycopg2 连接参数."""
    if not isinstance(config, Mapping):
        raise ConfigurationError("数据库配置必须是映射类型")

    host = config.get("host") or config.get("ip")
    port = config.get("port")
    database = config.get("database") or config.get("dbname")
    user = config.get("user") or config.get("username")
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
        raise ConfigurationError("数据库配置缺少字段: " + ", ".join(missing))

    try:
        port_value = int(port)
        timeout_value = int(config.get("connect_timeout", 5))
    except (TypeError, ValueError) as exc:
        raise ConfigurationError("数据库配置中的 port / connect_timeout 必须为整数") from exc

    return {
        "host": str(host),
        "port": port_value,
        "dbname": str(database),
        "user": str(user),
        "password": str(password),
        "connect_timeout": timeout_value,
    }


def get_admin_user_id(config: Mapping[str, Any]) -> int | None:
    """从配置读取超级管理员用户 ID; 未配置时返回 None."""
    raw = config.get("admin_user_id")
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError("admin_user_id 必须为整数") from exc


# ---------------------------------------------------------------------------
# 统一数据库操作
# ---------------------------------------------------------------------------
class Operator:
    """统一数据库操作.

    典型用法::

        with Operator(load_config()) as operator:
            user = operator.get_user_by_email("a@example.com")

    每次请求创建一个实例, 连接在 ``with`` 退出时关闭.
    写操作会在方法内部自动提交; 发生异常时自动回滚.
    """

    def __init__(self, config: Mapping[str, Any]):
        self.config = dict(config)
        self.db_config = get_db_config(self.config)
        self.admin_user_id = get_admin_user_id(self.config)
        try:
            self.connection: psycopg2.extensions.connection = psycopg2.connect(
                **self.db_config
            )
        except psycopg2.Error as exc:
            raise DatabaseConnectionError(f"数据库连接失败: {exc}") from exc

    def is_admin(self, user_id: int) -> bool:
        """判断用户是否为配置中的超级管理员."""
        try:
            return self.admin_user_id is not None and int(user_id) == self.admin_user_id
        except (TypeError, ValueError):
            return False

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def __enter__(self) -> "Operator":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def close(self) -> None:
        """关闭数据库连接."""
        connection = getattr(self, "connection", None)
        if connection is not None and not connection.closed:
            connection.close()

    def _ensure_open(self) -> None:
        if self.connection is None or self.connection.closed:
            raise DatabaseConnectionError("数据库连接已关闭")

    @staticmethod
    def _raise_translated(exc: psycopg2.Error) -> None:
        """把 psycopg2 异常转换为自定义异常."""
        message = str(exc).strip() or exc.__class__.__name__
        if isinstance(exc, psycopg2.errors.UniqueViolation):
            raise DuplicateRecordError(message) from exc
        if isinstance(exc, psycopg2.errors.ForeignKeyViolation):
            raise ForeignKeyViolationError(message) from exc
        if isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError)):
            raise DatabaseConnectionError(message) from exc
        raise DatabaseError(message) from exc

    # ------------------------------------------------------------------
    # 通用方法
    # ------------------------------------------------------------------
    def fetch_one(
        self,
        query: str | sql.Composable,
        params: Sequence[Any] | None = None,
    ) -> dict[str, Any] | None:
        """执行查询并返回单行字典, 无结果时返回 None."""
        self._ensure_open()
        try:
            with self.connection.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(query, params)
                row = cur.fetchone()
                return dict(row) if row is not None else None
        except psycopg2.Error as exc:
            self.connection.rollback()
            self._raise_translated(exc)

    def fetch_all(
        self,
        query: str | sql.Composable,
        params: Sequence[Any] | None = None,
    ) -> list[dict[str, Any]]:
        """执行查询并返回全部行."""
        self._ensure_open()
        try:
            with self.connection.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(query, params)
                return [dict(row) for row in cur.fetchall()]
        except psycopg2.Error as exc:
            self.connection.rollback()
            self._raise_translated(exc)

    def execute(
        self,
        query: str | sql.Composable,
        params: Sequence[Any] | None = None,
    ) -> int:
        """执行写操作并提交, 返回受影响行数."""
        self._ensure_open()
        try:
            with self.connection:
                with self.connection.cursor() as cur:
                    cur.execute(query, params)
                    return cur.rowcount
        except psycopg2.Error as exc:
            self._raise_translated(exc)

    def execute_returning(
        self,
        query: str | sql.Composable,
        params: Sequence[Any] | None = None,
    ) -> list[dict[str, Any]]:
        """执行带 RETURNING 的写操作, 提交并返回结果行."""
        self._ensure_open()
        try:
            with self.connection:
                with self.connection.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(query, params)
                    rows = cur.fetchall()
            return [dict(row) for row in rows]
        except psycopg2.Error as exc:
            self._raise_translated(exc)

    # ------------------------------------------------------------------
    # 用户相关
    # ------------------------------------------------------------------
    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        """按邮箱查询用户, 返回包含 password_hash 的用户信息."""
        return self.fetch_one(
            """
            SELECT id, username, email, password_hash
            FROM users
            WHERE lower(email) = lower(%s)
            LIMIT 1
            """,
            (email,),
        )

    def create_user(
        self,
        username: str,
        email: str,
        password_hash: str,
    ) -> dict[str, Any]:
        """创建用户并返回 id / username / email."""
        rows = self.execute_returning(
            """
            INSERT INTO users (username, email, password_hash)
            VALUES (%s, %s, %s)
            RETURNING id, username, email
            """,
            (username, email, password_hash),
        )
        if not rows:
            raise DatabaseError("创建用户失败, 数据库未返回用户信息")
        return rows[0]

    def update_password_hash(self, user_id: int, password_hash: str) -> int:
        """更新用户密码哈希."""
        return self.execute(
            """
            UPDATE users
            SET password_hash = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (password_hash, user_id),
        )

    def user_exists(self, user_id: int) -> bool:
        """判断用户 ID 是否存在."""
        return self.fetch_one(
            "SELECT 1 AS found FROM users WHERE id = %s",
            (user_id,),
        ) is not None

    # ------------------------------------------------------------------
    # 数据集相关
    # ------------------------------------------------------------------
    def create_dataset(
        self,
        dataset_name: str,
        user_id: int,
    ) -> dict[str, Any]:
        """创建下载任务; 用户不存在时抛出 RecordNotFoundError."""
        self._ensure_open()
        try:
            with self.connection:
                with self.connection.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(
                        "SELECT 1 FROM users WHERE id = %s",
                        (user_id,),
                    )
                    if cur.fetchone() is None:
                        raise RecordNotFoundError("用户不存在")

                    cur.execute(
                        """
                        INSERT INTO datasets (dataset_name, submitter_id)
                        VALUES (%s, %s)
                        RETURNING id, dataset_name, submit_at, succeed_at, status
                        """,
                        (dataset_name, user_id),
                    )
                    row = cur.fetchone()
        except psycopg2.Error as exc:
            self._raise_translated(exc)

        if row is None:
            raise DatabaseError("创建数据集失败, 数据库未返回数据集信息")
        return dict(row)

    def get_dataset_by_name(self, dataset_name: str) -> dict[str, Any] | None:
        """按数据集名称查询数据集."""
        return self.fetch_one(
            """
            SELECT id, dataset_name, submitter_id, submit_at, succeed_at, status
            FROM datasets
            WHERE dataset_name = %s
            LIMIT 1
            """,
            (dataset_name,),
        )

    def update_dataset_status(
        self,
        dataset_name: str,
        status: str,
        succeed: bool = False,
    ) -> int:
        """更新数据集任务状态; 成功时同时写入 succeed_at."""
        if status not in DATASET_STATUSES:
            raise ValueError(f"无效的数据集状态: {status}")

        if status == "succeed" or succeed:
            return self.execute(
                """
                UPDATE datasets
                SET status = %s, succeed_at = CURRENT_TIMESTAMP
                WHERE dataset_name = %s
                """,
                (status, dataset_name),
            )

        return self.execute(
            "UPDATE datasets SET status = %s WHERE dataset_name = %s",
            (status, dataset_name),
        )

    def add_samples(
        self,
        dataset_id: int,
        samples: Sequence[Mapping[str, Any] | str],
    ) -> int:
        """向 samples 表写入样本及其元数据.

        同一数据集内重复样本会更新 method / size / md5, 不会产生重复记录.
        """
        rows: list[tuple[int, str, str, str, str]] = []
        for sample in samples:
            if isinstance(sample, str):
                sample_name = sample.strip()
                method = ""
                size = ""
                md5 = ""
            else:
                sample_name = str(sample.get("sample_name") or "").strip()
                method = str(sample.get("method") or "")
                size = str(sample.get("size") or "")
                md5 = str(sample.get("md5") or "")

            if sample_name:
                rows.append((dataset_id, sample_name, method, size, md5))

        if not rows:
            return 0

        self._ensure_open()
        try:
            with self.connection:
                with self.connection.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO samples (
                            dataset_id, sample_name, method, size, md5
                        )
                        VALUES (%s, %s, %s, %s, %s)
                        ON CONFLICT (dataset_id, sample_name) DO UPDATE
                        SET method = EXCLUDED.method,
                            size = EXCLUDED.size,
                            md5 = EXCLUDED.md5
                        """,
                        rows,
                    )
                    return cur.rowcount
        except psycopg2.Error as exc:
            self._raise_translated(exc)

    def list_samples(
        self,
        user_id: int,
        dataset_name: str | None = None,
        sample_name: str | None = None,
        method: str | None = None,
        submitter_name: str | None = None,
        submitter_id: int | None = None,
        created_start: Any = None,
        created_end: Any = None,
    ) -> list[dict[str, Any]]:
        """查询某一用户的样本, 支持样本名/数据集/方法/提交用户/创建时间筛选."""
        if self.is_admin(user_id):
            conditions = ["TRUE"]
            params: list[Any] = []
        else:
            conditions = ["d.submitter_id = %s"]
            params = [user_id]

        dataset_name = (dataset_name or "").strip()
        if dataset_name:
            conditions.append("d.dataset_name = %s")
            params.append(dataset_name)

        sample_name = (sample_name or "").strip()
        if sample_name:
            conditions.append("s.sample_name ILIKE %s ESCAPE '!'")
            params.append(self._like_pattern(sample_name))

        method = (method or "").strip()
        if method:
            conditions.append("s.method ILIKE %s ESCAPE '!'")
            params.append(self._like_pattern(method))

        submitter_name = (submitter_name or "").strip()
        if submitter_name:
            conditions.append("u.username ILIKE %s ESCAPE '!'")
            params.append(self._like_pattern(submitter_name))

        if submitter_id is not None:
            conditions.append("d.submitter_id = %s")
            params.append(submitter_id)

        if created_start is not None:
            conditions.append("s.created_at >= %s")
            params.append(created_start)
        if created_end is not None:
            conditions.append("s.created_at <= %s")
            params.append(created_end)

        where_sql = " AND ".join(conditions)
        return self.fetch_all(
            f"""
            SELECT
                s.sample_name,
                d.dataset_name,
                d.submitter_id,
                u.username AS submitter_name,
                s.method,
                s.size,
                s.md5,
                s.created_at
            FROM samples s
            JOIN datasets d ON s.dataset_id = d.id
            JOIN users u ON d.submitter_id = u.id
            WHERE {where_sql}
            ORDER BY s.created_at DESC, s.id DESC
            """,
            params,
        )

    def update_sample_metadata(
        self,
        dataset_id: int,
        samples: Sequence[Mapping[str, Any]],
    ) -> int:
        """更新已存在样本的 method / size / md5, 不插入新样本."""
        rows: list[tuple[str, str, str, int, str]] = []
        for sample in samples:
            sample_name = str(sample.get("sample_name") or "").strip()
            if not sample_name:
                continue
            rows.append(
                (
                    str(sample.get("method") or ""),
                    str(sample.get("size") or ""),
                    str(sample.get("md5") or ""),
                    dataset_id,
                    sample_name,
                )
            )

        if not rows:
            return 0

        self._ensure_open()
        try:
            with self.connection:
                with self.connection.cursor() as cur:
                    cur.executemany(
                        """
                        UPDATE samples
                        SET method = %s, size = %s, md5 = %s
                        WHERE dataset_id = %s AND sample_name = %s
                        """,
                        rows,
                    )
                    return cur.rowcount
        except psycopg2.Error as exc:
            self._raise_translated(exc)

    @staticmethod
    def _like_pattern(value: str) -> str:
        """构造安全的 ILIKE 模糊匹配模式 (使用 ! 作为转义符)."""
        escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        return f"%{escaped}%"

    def _build_dataset_conditions(
        self,
        user_id: int,
        dataset_name: str | None = None,
        submitter_name: str | None = None,
        submitter_id: int | None = None,
        submit_start: Any = None,
        submit_end: Any = None,
        succeed_start: Any = None,
        succeed_end: Any = None,
        statuses: Sequence[str] | None = None,
    ) -> tuple[list[str], list[Any]]:
        """构造数据集筛选 SQL 条件和参数."""
        if self.is_admin(user_id):
            conditions = ["TRUE"]
            params: list[Any] = []
        else:
            conditions = ["d.submitter_id = %s"]
            params = [user_id]

        name = (dataset_name or "").strip()
        if name:
            conditions.append("d.dataset_name ILIKE %s ESCAPE '!'")
            params.append(self._like_pattern(name))

        submitter_name = (submitter_name or "").strip()
        if submitter_name:
            conditions.append("u.username ILIKE %s ESCAPE '!'")
            params.append(self._like_pattern(submitter_name))

        if submitter_id is not None:
            conditions.append("d.submitter_id = %s")
            params.append(submitter_id)

        if submit_start is not None:
            conditions.append("d.submit_at >= %s")
            params.append(submit_start)
        if submit_end is not None:
            conditions.append("d.submit_at <= %s")
            params.append(submit_end)

        if succeed_start is not None:
            conditions.append("d.succeed_at >= %s")
            params.append(succeed_start)
        if succeed_end is not None:
            conditions.append("d.succeed_at <= %s")
            params.append(succeed_end)

        if statuses:
            conditions.append("d.status = ANY(%s)")
            params.append(list(statuses))

        return conditions, params

    def query_datasets(
        self,
        user_id: int,
        page: int = 1,
        page_size: int = 10,
        dataset_name: str | None = None,
        submitter_name: str | None = None,
        submitter_id: int | None = None,
        submit_start: Any = None,
        submit_end: Any = None,
        succeed_start: Any = None,
        succeed_end: Any = None,
        statuses: Sequence[str] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """分页查询某一用户的数据集, 返回 (rows, total).

        各筛选条件相互独立, 同时提供时取交集.
        """
        page = max(1, int(page or 1))
        page_size = min(100, max(1, int(page_size or 10)))
        offset = (page - 1) * page_size

        conditions, params = self._build_dataset_conditions(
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
        where_sql = " AND ".join(conditions)

        self._ensure_open()
        try:
            with self.connection:
                with self.connection.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(
                        f"""
                        SELECT count(*) AS total
                        FROM datasets d
                        JOIN users u ON d.submitter_id = u.id
                        WHERE {where_sql}
                        """,
                        params,
                    )
                    total = int(cur.fetchone()["total"])

                    cur.execute(
                        f"""
                        SELECT
                            d.dataset_name,
                            d.submitter_id,
                            u.username AS submitter_name,
                            d.submit_at,
                            d.succeed_at,
                            d.status
                        FROM datasets d
                        JOIN users u ON d.submitter_id = u.id
                        WHERE {where_sql}
                        ORDER BY d.submit_at DESC, d.id DESC
                        LIMIT %s OFFSET %s
                        """,
                        params + [page_size, offset],
                    )
                    rows = [dict(row) for row in cur.fetchall()]
        except psycopg2.Error as exc:
            self._raise_translated(exc)

        return rows, total

    def query_all_datasets(
        self,
        user_id: int,
        dataset_name: str | None = None,
        submitter_name: str | None = None,
        submitter_id: int | None = None,
        submit_start: Any = None,
        submit_end: Any = None,
        succeed_start: Any = None,
        succeed_end: Any = None,
        statuses: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """查询某一用户满足筛选条件的全部数据集, 用于导出."""
        conditions, params = self._build_dataset_conditions(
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
        where_sql = " AND ".join(conditions)

        return self.fetch_all(
            f"""
            SELECT
                d.dataset_name,
                d.submitter_id,
                u.username AS submitter_name,
                d.submit_at,
                d.succeed_at,
                d.status
            FROM datasets d
            JOIN users u ON d.submitter_id = u.id
            WHERE {where_sql}
            ORDER BY d.submit_at DESC, d.id DESC
            """,
            params,
        )


# ---------------------------------------------------------------------------
# 建表 SQL 生成
# ---------------------------------------------------------------------------
def _build_column_sql(
    table_name: str,
    column_name: str,
    column: Mapping[str, Any],
) -> sql.Composable:
    """根据 YAML 列定义生成单列 SQL 片段."""
    column_type = column.get("type")
    if not column_type:
        raise ConfigurationError(
            f"表 {table_name} 的字段 {column_name} 缺少 type 定义"
        )

    parts: list[sql.Composable] = [
        sql.Identifier(column_name),
        sql.SQL(str(column_type)),
    ]

    generated = column.get("generated")
    if generated:
        generated_sql = str(generated).strip()
        if not generated_sql.upper().startswith("GENERATED"):
            generated_sql = "GENERATED " + generated_sql
        parts.append(sql.SQL(generated_sql))

    if column.get("primary_key"):
        parts.append(sql.SQL("PRIMARY KEY"))

    if column.get("nullable") is False and not column.get("primary_key"):
        parts.append(sql.SQL("NOT NULL"))

    if column.get("unique"):
        parts.append(sql.SQL("UNIQUE"))

    if column.get("default_sql") is not None:
        parts.append(sql.SQL("DEFAULT ") + sql.SQL(str(column["default_sql"])))
    elif "default" in column and column["default"] is not None:
        parts.append(sql.SQL("DEFAULT ") + sql.Literal(column["default"]))

    references = column.get("references")
    if references:
        ref_table = references.get("table")
        ref_column = references.get("column")
        if not ref_table or not ref_column:
            raise ConfigurationError(
                f"表 {table_name} 的字段 {column_name} 的 references 定义不完整"
            )
        parts.append(
            sql.SQL("REFERENCES ")
            + sql.Identifier(str(ref_table))
            + sql.SQL(" (")
            + sql.Identifier(str(ref_column))
            + sql.SQL(")")
        )

        on_delete = references.get("on_delete")
        if on_delete:
            action = str(on_delete).strip().upper()
            if action not in ON_DELETE_ACTIONS:
                raise ConfigurationError(
                    f"表 {table_name} 的字段 {column_name} 使用了不支持的 on_delete: {on_delete}"
                )
            parts.append(sql.SQL(" ON DELETE ") + sql.SQL(action))

    allowed_values = column.get("allowed_values")
    if allowed_values:
        check_name = f"{table_name}_{column_name}_check"
        values_sql = sql.SQL(", ").join(sql.Literal(value) for value in allowed_values)
        parts.append(
            sql.SQL("CONSTRAINT ")
            + sql.Identifier(check_name)
            + sql.SQL(" CHECK (")
            + sql.Identifier(column_name)
            + sql.SQL(" IN (")
            + values_sql
            + sql.SQL("))")
        )

    return sql.SQL(" ").join(parts)


def _build_table_constraint_sql(
    constraint_name: str,
    constraint: Mapping[str, Any],
) -> sql.Composable:
    """根据 YAML 表级约束定义生成 SQL 片段."""
    constraint_type = str(constraint.get("type", "")).upper()
    columns = constraint.get("columns") or []

    prefix = (
        sql.SQL("CONSTRAINT ")
        + sql.Identifier(constraint_name)
    )

    if constraint_type in ("UNIQUE", "PRIMARY KEY"):
        if not columns:
            raise ConfigurationError(
                f"表级约束 {constraint_name} 缺少 columns 定义"
            )
        keyword = "UNIQUE" if constraint_type == "UNIQUE" else "PRIMARY KEY"
        return (
            prefix
            + sql.SQL(" " + keyword + " (")
            + sql.SQL(", ").join(
                sql.Identifier(str(column)) for column in columns
            )
            + sql.SQL(")")
        )

    if constraint_type == "CHECK":
        expression = constraint.get("expression")
        if not expression:
            raise ConfigurationError(
                f"CHECK 约束 {constraint_name} 缺少 expression 定义"
            )
        return (
            prefix
            + sql.SQL(" CHECK (")
            + sql.SQL(str(expression))
            + sql.SQL(")")
        )

    raise ConfigurationError(
        f"暂不支持表级约束类型: {constraint_type or '(空)'}"
    )


def _build_table_sql(table_name: str, table: Mapping[str, Any]) -> sql.Composable | None:
    """生成单张表的 CREATE TABLE IF NOT EXISTS 语句."""
    columns = table.get("columns") or {}
    if not columns:
        return None

    definitions: list[sql.Composable] = []
    for column_name, column in columns.items():
        definitions.append(_build_column_sql(table_name, column_name, column))

    for constraint_name, constraint in (table.get("constraints") or {}).items():
        definitions.append(
            _build_table_constraint_sql(constraint_name, constraint)
        )

    return sql.SQL("CREATE TABLE IF NOT EXISTS {} (\n  {}\n)").format(
        sql.Identifier(table_name),
        sql.SQL(",\n  ").join(definitions),
    )


def _order_tables(tables: Mapping[str, Any]) -> list[str]:
    """按外键依赖顺序排列表名 (被引用的表在前)."""
    dependencies: dict[str, set[str]] = {}

    for table_name, table in tables.items():
        deps: set[str] = set()
        for column in (table.get("columns") or {}).values():
            references = column.get("references")
            if references:
                ref_table = references.get("table")
                if ref_table not in tables:
                    raise ConfigurationError(
                        f"表 {table_name} 引用了未定义的表: {ref_table}"
                    )
                deps.add(str(ref_table))
        dependencies[table_name] = deps

    ordered: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(table_name: str) -> None:
        if table_name in visited:
            return
        if table_name in visiting:
            raise ConfigurationError(f"表外键存在循环依赖: {table_name}")
        visiting.add(table_name)
        for dependency in dependencies.get(table_name, set()):
            visit(dependency)
        visiting.remove(table_name)
        visited.add(table_name)
        ordered.append(table_name)

    for table_name in tables:
        visit(table_name)

    return ordered


def init_database(config: Mapping[str, Any] | None = None) -> list[str]:
    """根据 configs/postgres_server.yaml 创建缺失的数据表.

    仅创建表结构, 不创建数据库, 不修改已有表. 该函数需要手动执行::

        python apis/utils/postgres_operation.py
    """
    current_config = dict(config) if config is not None else load_config()
    tables = current_config.get("tables") or {}

    if not isinstance(tables, Mapping) or not tables:
        raise ConfigurationError("数据库配置中缺少 tables 表结构定义")

    ordered_tables = _order_tables(tables)
    created_tables: list[str] = []

    with Operator(current_config) as operator:
        for table_name in ordered_tables:
            table = tables[table_name]
            ddl = _build_table_sql(table_name, table)
            if ddl is None:
                logger.warning("跳过无字段定义的表: %s", table_name)
                continue

            operator.execute(ddl)
            created_tables.append(table_name)
            logger.info("已创建/确认表: %s", table_name)

    return created_tables


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        created = init_database()
    except PostgresOperationError as exc:
        logger.error("数据库初始化失败: %s", exc)
        raise SystemExit(1)

    print("数据库表初始化完成:", ", ".join(created) if created else "无")
