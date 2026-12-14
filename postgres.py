import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import pandas as pd

    return mo, pd


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 00. 尝试新建数据库
    """)
    return


@app.cell
def _():
    import psycopg2
    from psycopg2 import sql
    from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

    return (psycopg2,)


@app.cell
def _():
    # conn = psycopg2.connect(
    #     host = "127.0.0.1",
    #     port = 5432, 
    #     user = "postgres",
    #     password = "Touliwafo1",
    #     dbname = "postgres"
    # )
    return


@app.cell
def _():
    # # 创建新数据库, 命名为 trypost
    # # 创建数据库不能以事务级别操作, 因此必须设置自动commit
    # conn.autocommit = True
    # with conn.cursor() as cur:
    #     cur.execute(
    #         "SELECT 1 FROM pg_database WHERE datname = %s",
    #         ["trypost"]
    #     )
    #     exists = cur.fetchone()
    #     if exists:
    #         print("trypost 数据库已存在")
    #     else:
    #         cur.execute(
    #             sql.SQL(
    #                 "CREATE DATABASE {}"
    #             ).format(sql.Identifier("trypost"))
    #         )
    #         print("trypost 数据库创建成功")
    # conn.close()
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 01. 连接到新建的数据库
    """)
    return


@app.cell
def _(psycopg2):
    conn = psycopg2.connect(
        host = "127.0.0.1",
        port = 5432, 
        user = "postgres",
        password = "Touliwafo1",
        dbname = "trypost"
    )
    return (conn,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 01.1 创建用户数据表
    """)
    return


@app.cell
def _():
    # command = """
    # CREATE TABLE IF NOT EXISTS users (
    #     id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    #     username VARCHAR(50) NOT NULL,
    #     email VARCHAR(255) NOT NULL UNIQUE,
    #     password_hash TEXT NOT NULL,
    #     created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    #     updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    # );
    # """
    # try: 
    #     with conn.cursor() as cur:
    #         cur.execute(command)
    #     conn.commit()
    # except Exception:
    #     conn.rollback()
    #     raise
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 01.2 新增用户
    """)
    return


@app.cell
def _():
    # from argon2 import PasswordHasher

    # def register_user(conn, username, email, password):
    #     # hash
    #     password_hash = PasswordHasher().hash(password)
    
    #     command = f"""
    #     INSERT INTO users (
    #         username,
    #         email,
    #         password_hash
    #     )
    #     VALUES (%s, %s, %s)
    #     RETURNING id, username, email, created_at;
    #     """

    #     # 
    #     try:
    #         with conn.cursor() as cur:
    #             cur.execute(command, (username, email, password_hash))
    #             user = cur.fetchone()
    #         conn.commit()
    #         print("创建成功")
    #         print(user)
    #     except Exception as err:
    #         conn.rollback()
    #         print(f"创建用户失败, {str(err)}")
    return


@app.cell
def _():
    # register_user(
    #     conn=conn, 
    #     username="luyf",
    #     email="123com@163.com",
    #     password="hello"
    # )
    return


@app.cell
def _(conn):
    command_tmp = """
    ALTER TABLE samples
        ADD COLUMN IF NOT EXISTS MD5 TEXT DEFAULT '';
    """

    with conn.cursor() as curT:
        try:
            curT.execute(command_tmp)
            conn.commit()
        except Exception as err:
            conn.rollback()
            print(str(err))
    return


@app.cell
def _(conn, pd):
    pd.read_sql_query("SELECT * FROM samples", conn)
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 01.3 创建数据集表
    """)
    return


@app.cell
def _():
    # command = """
    # CREATE TABLE IF NOT EXISTS datasets (
    #     id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    
    #     dataset_name VARCHAR(255) NOT NULL UNIQUE,

    #     submitter_id INTEGER NOT NULL
    #         REFERENCES public.users(id) 
    #         ON DELETE RESTRICT,

    #     submit_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    #     succeed_at TIMESTAMPTZ,
    #     status TEXT NOT NULL DEFAULT 'queued'
    # );
    # """
    # try:
    #     with conn.cursor() as cur:
    #         cur.execute(command)
    #         conn.commit()
    # except Exception as err:
    #     print(str(err))
    #     conn.rollback()
    return


@app.cell
def _():
    class DataSet():
        def __init__(self, ds_name, submitter_id):
            self.dataset_name = ds_name
            self.submitter_id = submitter_id

    def insert_dataset(conn, table, ds_object):
        if table == "datasets":
            command = f"""
            INSERT INTO {table} (
                dataset_name,
                submitter_id
            )
            VALUES (%s, %s)
            RETURNING id, dataset_name, submitter_id;
            """
        try:
            with conn.cursor() as cur:
                cur.execute(command, (ds_object.dataset_name, ds_object.submitter_id))
                ds = cur.fetchone()
                conn.commit()
                print(ds)
        except Exception as err:
            conn.rollback()
            print(str(err))
        return

    return DataSet, insert_dataset


@app.cell
def _(DataSet, conn, insert_dataset):
    tds = DataSet("EST03", 10)
    insert_dataset(conn, "datasets", tds)
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 01.4 创建样本表
    """)
    return


@app.cell
def _(conn):
    command = """
    CREATE TABLE IF NOT EXISTS samples (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    
        sample_name VARCHAR(255) NOT NULL,

        dataset_id BIGINT NOT NULL
            REFERENCES public.datasets(id) 
            ON DELETE CASCADE,

        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    
        CONSTRAINT dataset_sample_unique
            UNIQUE (dataset_id, sample_name)
    );
    """
    try:
        with conn.cursor() as cur:
            cur.execute(command)
            conn.commit()
    except Exception as err:
        print(str(err))
        conn.rollback()
    return


@app.cell
def _():
    class Sample():
        def __init__(self, sample_name, dataset_id):
            self.target_table = "samples"
            self.sample_name = sample_name
            self.dataset_id = dataset_id


    def insert_sample(conn, obj):
        if (table := obj.target_table) == "samples":
            command = f"""
            INSERT INTO {table} (
                sample_name,
                dataset_id
            )
            VALUES (%s, %s);
            """
            value = (obj.sample_name, obj.dataset_id)
        else:
            return 
        try:
            with conn.cursor() as cur:
                cur.execute(command, value)
                conn.commit()
        except Exception as err:
            conn.rollback()
            print(str(err))
        return

    return Sample, insert_sample


@app.cell
def _(Sample, conn, insert_sample):
    s1 = Sample(
        sample_name="SST1",
        dataset_id=8
    )
    s2 = Sample(
        sample_name="SST2",
        dataset_id=8
    )
    for sam in [s1, s2]:
        insert_sample(conn, sam)
    return


@app.cell
def _(conn, pd):
    pd.read_sql_query("SELECT * FROM datasets", conn)

    return


@app.cell
def _(conn):
    conn.commit()
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 02. 测试邮件服务
    """)
    return


@app.cell
def _():
    from pydantic_settings import BaseSettings, SettingsConfigDict
    from pathlib import Path
    class MailSettings(BaseSettings):
        SMTP_HOST : str
        SMTP_PORT : 465
        SMTP_USERNAME : str
        SMTP_PASSWORD : str
        SMTP_USE_TLS : bool = True
        SMTP_START_TLS : bool = True
        MAIL_FROM : str



    return (Path,)


@app.cell
def _(Path):
    from email.message import EmailMessage
    import aiosmtplib
    import asyncio
    msg = EmailMessage()
    msg["From"] = "luyanfei@novoprotein.com.cn"
    msg["To"] = "18712314305@163.com"
    msg["Cc"] = "yfeilu8@gmail.com, yfei47444@126.com"
    msg["Subject"] = "你好"
    body = """
    Hello: 
        world.
        测试不同附件格式
    """
    msg.set_content(body)
    # 测试授权码
    pwd = "jXNaPmV$rP3XbzxX"

    supp_docx = Path("./test.supp.docx")
    supp_pdf = Path("./test.supp.pdf")
    msg.add_attachment(
        supp_docx.read_bytes(),
        maintype="application",
        subtype="octet-stream",
        filename=supp_docx.name,
    )
    msg.add_attachment(
        supp_pdf.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename=supp_pdf.name,
    )
    return aiosmtplib, msg, pwd


@app.cell
async def _(aiosmtplib, msg, pwd):
    async def test_email():
        await aiosmtplib.send(
            msg,
            hostname="smtp.qiye.163.com",
            port=465,
            username="luyanfei@novoprotein.com.cn",
            password=pwd,
            use_tls=True
        )
    await test_email()
    return


if __name__ == "__main__":
    app.run()
