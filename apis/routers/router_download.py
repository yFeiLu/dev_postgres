"""真实数据下载路由.

职责:
1. 接收下载链接文件与交付格式;
2. 将任务交给后台执行 aria2 下载、解包、MD5 校验;
3. 根据下载结果维护 datasets.status / succeed_at;
4. MD5 校验成功后扫描项目目录顶层匹配 fastq_suffix 的文件,
   将文件名去掉后缀后的部分作为样本名写入 samples 表.

数据库操作统一通过 ``utils.postgres_operation.Operator`` 完成.
"""

from __future__ import annotations

import asyncio
import glob as globlib
import gzip
import hashlib
import json
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Literal, Sequence

import pandas as pd
import yaml
from fastapi import APIRouter, BackgroundTasks, File, Form, UploadFile
from fastapi.responses import JSONResponse
from loguru import logger

from utils.postgres_operation import Operator, load_config

BASE_DIR = Path(__file__).resolve().parent
APIS_DIR = BASE_DIR.parent
CONFIG_PATH = APIS_DIR / "configs" / "local_server.yaml"


# ---------------------------------------------------------------------------
# 下载配置
# ---------------------------------------------------------------------------
def _resolve_path(value: Any) -> Path:
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        path = (APIS_DIR / path).resolve()
    return path


with CONFIG_PATH.open("r", encoding="utf-8") as f:
    conf = yaml.safe_load(f) or {}

linkStore = _resolve_path(conf["TmpDir"])
linkStore.mkdir(parents=True, exist_ok=True)
dataStore = _resolve_path(conf["TargetDatabase"])

aria2_tool = str(conf.get("aria2_tool", "aria2c"))
chunks = int(conf.get("chunks", 8))
threads = int(conf.get("threads", 4))

_raw_fastq_suffixes = conf.get("fastq_suffix") or []
if isinstance(_raw_fastq_suffixes, str):
    _raw_fastq_suffixes = [_raw_fastq_suffixes]
fastq_suffixes = [str(suffix) for suffix in _raw_fastq_suffixes if str(suffix)]


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------
router = APIRouter(prefix="/autoDown", tags=["download"])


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


def validate_project_id(project_id: str) -> str:
    """校验项目编号, 防止路径穿越."""
    value = (project_id or "").strip()
    if not value:
        raise ValueError("项目编号不能为空")
    if len(value) > 255:
        raise ValueError("项目编号长度不能超过 255 个字符")
    if (
        value in {".", ".."}
        or "/" in value
        or "\\" in value
        or "\x00" in value
    ):
        raise ValueError("项目编号不能包含路径字符")
    return value


def _set_dataset_status(project_id: str, status: str) -> None:
    """更新数据集状态, 数据库异常仅记录日志."""
    try:
        with Operator(load_config()) as operator:
            operator.update_dataset_status(project_id, status)
    except Exception as err:  # noqa: BLE001 - 后台任务需要兜底记录
        logger.error(
            "更新数据集状态失败: project={}, status={}, error={}",
            project_id,
            status,
            err,
        )


# ---------------------------------------------------------------------------
# 上传入口
# ---------------------------------------------------------------------------
@router.post("/upload", summary="上传下载链接并启动真实下载")
async def upload_link_file(
    bgTasks: BackgroundTasks,
    projectID: str = Form(..., description="项目编号, 即 dataset_name"),
    linkFile: UploadFile = File(..., description="下载链接文件"),
    deliveryType: Literal["tar", "directory"] = Form("tar", description="样本数据交付格式"),
) -> JSONResponse:
    """保存链接文件并安排后台下载.

    调用前应先通过 ``POST /datasets`` 创建数据集记录.
    """
    try:
        project_id = validate_project_id(projectID)
    except ValueError as err:
        return api_result(400, f"参数错误: {err}")

    storeDir = linkStore

    # 数据集必须已经存在, 后续状态更新与样本写入都依赖它
    try:
        with Operator(load_config()) as operator:
            dataset = operator.get_dataset_by_name(project_id)
    except Exception as err:  # noqa: BLE001
        logger.exception("上传前查询数据集失败: project={}, error={}", project_id, err)
        return api_result(500, "数据库操作异常，请稍后重试")

    if dataset is None:
        return api_result(400, "数据集不存在，请先创建下载任务")

    if dataset.get("status") in ("downloading", "succeed"):
        return api_result(
            400,
            f"数据集当前状态为 {dataset['status']}，不能重复提交下载",
        )

    # 保存上传文件; 使用随机前缀避免不同任务重名覆盖
    safe_name = Path(linkFile.filename or "links.txt").name or "links.txt"
    dest_path = storeDir / f"{project_id}_{uuid.uuid4().hex[:8]}_{safe_name}"
    try:
        with dest_path.open("wb") as buffer:
            shutil.copyfileobj(linkFile.file, buffer)
    except Exception as err:  # noqa: BLE001
        logger.exception("保存下载链接文件失败: project={}, error={}", project_id, err)
        _set_dataset_status(project_id, "error")
        return api_result(500, f"文件保存失败: {err}")
    finally:
        await linkFile.close()

    # 放入后台任务, 不阻塞接口响应
    bgTasks.add_task(
        downloadProcess,
        linkFilePath=dest_path,
        projectID=project_id,
        deliveryType=deliveryType,
        storeDir=storeDir,
    )

    return api_result(
        200,
        "文件上传成功，下载任务已排队",
        {
            "dataset_name": project_id,
            "delivery_type": deliveryType,
            "status": dataset.get("status", "queued"),
        },
    )


# ---------------------------------------------------------------------------
# 后台下载流程
# ---------------------------------------------------------------------------
async def downloadProcess(
    linkFilePath: Path,
    projectID: str,
    deliveryType: Literal["tar", "directory"],
    storeDir: Path = linkStore,
) -> None:
    """后台执行下载、解包、MD5 校验与样本入库."""
    stage = "更新下载状态"
    try:
        _set_dataset_status(projectID, "downloading")

        stage = "生成项目下载链接"
        outLinkPath = storeDir / f"{projectID}.links"
        treatLinkFile(
            linkFilePath=linkFilePath,
            outFilePath=outLinkPath,
            deliveryType=deliveryType,
        )

        stage = "创建项目原始数据目录"
        projectDir = createProjectDir(projectID=projectID)

        stage = "下载数据"
        await osDownload(
            linkFilePath=outLinkPath,
            projectID=projectID,
            downloadDir=projectDir,
        )

        if deliveryType == "tar":
            stage = "解包下载包"
            await osTarx(
                projectID=projectID,
                downloadDir=projectDir,
            )

            stage = "重构解包目录"
            moveFiles(
                projectID=projectID,
                downloadDir=projectDir,
            )

        stage = "MD5校验"
        await md5check(
            projectID=projectID,
            downloadDir=projectDir,
        )

        stage = "解析并写入样本"
        sample_records = parse_samples(projectDir, fastq_suffixes)
        with Operator(load_config()) as operator:
            dataset = operator.get_dataset_by_name(projectID)
            if dataset is None:
                raise RuntimeError(f"数据集不存在: {projectID}")
            inserted = operator.add_samples(dataset["id"], sample_records)
            operator.update_dataset_status(projectID, "succeed", succeed=True)

        logger.info(
            "{} 下载完成, 写入样本 {} 个: {}",
            projectID,
            inserted,
            ", ".join(sample["sample_name"] for sample in sample_records),
        )
    except Exception as err:  # noqa: BLE001 - 后台任务统一兜底
        logger.error(
            "\n"
            + json.dumps(
                {
                    "projectID": projectID,
                    "error stage": stage,
                    "message": str(err),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        _set_dataset_status(projectID, "error")


# ---------------------------------------------------------------------------
# 下载流程中的工具函数
# ---------------------------------------------------------------------------
def treatLinkFile(
    linkFilePath: Path,
    outFilePath: Path,
    deliveryType: Literal["tar", "directory"],
) -> Path:
    """根据交付格式过滤下载链接."""
    if outFilePath.exists():
        raise FileExistsError(f"该项目下载链接已存在: {outFilePath}")

    with linkFilePath.open("r", encoding="utf-8") as lf:
        links = [line.strip() for line in lf if line.strip()]

    if deliveryType == "directory":
        # 模式匹配删除不必要的下载
        patt_leaf_md = r"RawData.+MD5.txt"
        patt_rubbish = r"MD5.zip|Readme.html|Rawdata_Readme.txt|checkSize.xls|MD5-win.exe"
        validLinks = [
            ln for ln in links
            if (not re.search(patt_leaf_md, ln)) and (not re.search(patt_rubbish, ln))
        ]
    elif deliveryType == "tar":
        validLinks = [
            ln for ln in links
            if ".tar" in ln or ".tar.gz" in ln
        ]
    else:
        raise ValueError(f"不支持的交付格式: {deliveryType}")

    with outFilePath.open("w", encoding="utf-8") as of:
        for ln in validLinks:
            of.write(ln + "\n")

    return outFilePath


def createProjectDir(
    projectID: str,
    store: Path | None = None,
) -> Path:
    """创建项目目标目录."""
    project_id = validate_project_id(projectID)
    target_root = store if store is not None else dataStore
    projectDir = target_root / project_id
    if projectDir.exists():
        raise DownloadDirError(f"该项目下载目录已存在: {projectDir}")

    projectDir.mkdir(parents=True, exist_ok=False)
    return projectDir


async def osDownload(
    linkFilePath: Path,
    projectID: str,
    downloadDir: Path,
    xparam: int = chunks,
    jparam: int = threads,
) -> None:
    """调用 aria2 下载链接文件中的数据."""
    if not downloadDir.exists():
        raise DownloadDirError(f"该项目下载目录不存在: {downloadDir}")
    if any(downloadDir.iterdir()):
        raise DownloadDirError(f"该项目下载目录不为空: {downloadDir}")

    tool = aria2_tool
    if not Path(tool).exists() and shutil.which(tool) is None:
        raise FileNotFoundError(f"找不到下载工具: {tool}")

    cmd = [
        tool,
        "-i", str(linkFilePath.resolve()),
        "-d", str(downloadDir.resolve()),
        "-x", str(xparam),
        "-j", str(jparam),
        "-c",
    ]

    logger.info("{} 开始下载", projectID)
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    await asyncio.gather(
        log_stream(process.stdout),
        process.wait(),
    )

    if process.returncode != 0:
        raise RuntimeError(f"{projectID} 下载失败: 下载返回码 {process.returncode}")

    logger.info("{} 下载完成", projectID)


async def log_stream(stream) -> None:
    while True:
        line = await stream.readline()
        if not line:
            break


async def osTarx(
    projectID: str,
    downloadDir: Path,
) -> None:
    """解包下载目录中的唯一压缩包."""
    tars = [
        t for t in downloadDir.iterdir()
        if t.is_file() and t.name.endswith((".tar", ".tar.gz", ".tgz"))
    ]
    if len(tars) != 1:
        raise RuntimeError(f"{projectID} 项目下载目录中存在不唯一的压缩包: {[t.name for t in tars]}")

    cmd = [
        "tar",
        "-xf",
        str(tars[0]),
        "-C",
        str(downloadDir),
    ]
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    await asyncio.gather(
        log_stream(process.stdout),
        log_stream(process.stderr),
    )
    await process.wait()

    if process.returncode != 0:
        raise RuntimeError(f"{projectID} 解包失败: 返回码 {process.returncode}")

    logger.info("{} 解包成功", projectID)


def moveFiles(
    projectID: str,
    downloadDir: Path,
) -> None:
    """解包后把 fastq 与 MD5 文件移动到项目根目录, 清理其余内容."""
    tar_dirs = [p for p in downloadDir.iterdir() if p.is_dir()]
    if len(tar_dirs) != 1:
        raise RuntimeError(
            f"{projectID} 项目下载目录中存在不唯一目录: {[p.name for p in tar_dirs]}"
        )
    tar_dir = tar_dirs[0]

    for pattern in ["*.fq.gz", "*.fastq.gz"]:
        for fq in tar_dir.rglob(pattern):
            dest_fq = downloadDir / fq.name
            shutil.move(str(fq), str(dest_fq))

    total_md = tar_dir / "MD5.txt"
    if not total_md.exists():
        candidates = list(tar_dir.rglob("MD5.txt"))
        if len(candidates) == 1:
            total_md = candidates[0]
    if not total_md.exists():
        raise FileNotFoundError(f"{projectID} 解包目录中未找到 MD5.txt")
    shutil.move(str(total_md), str(downloadDir / "MD5.txt"))

    # 清除压缩包和无用目录, 保留移动过来的文件
    for item in downloadDir.iterdir():
        if item.is_file() and (
            item.name == "MD5.txt"
            or item.name.endswith((".fq.gz", ".fastq.gz"))
        ):
            continue
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            item.unlink(missing_ok=True)


async def md5check(
    projectID: str,
    downloadDir: Path,
) -> None:
    """校验 MD5, 并生成 md5sum 可用的 MD5.csv."""
    md5_file = downloadDir / "MD5.txt"
    if not md5_file.exists():
        candidates = list(downloadDir.rglob("MD5.txt"))
        if len(candidates) == 1:
            md5_file = candidates[0]

    if not md5_file.exists():
        raise FileNotFoundError(f"{projectID} 项目下载目录中未找到MD5文件: {md5_file}")

    md5_dir = md5_file.parent
    mdata = pd.read_table(
        md5_file,
        header=None,
        names=["md5", "filename"],
        sep=r"\s+",
    )
    mdata["filename"] = mdata["filename"].apply(lambda x: Path(x).name)
    md5_csv = md5_dir / "MD5.csv"
    mdata.to_csv(md5_csv, index=False, sep="\t", header=False)

    cmd = [
        "md5sum",
        "--ignore-missing",
        "-c",
        md5_csv.name,
    ]
    process = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(md5_dir.resolve()),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    await asyncio.gather(
        log_stream(process.stdout),
        log_stream(process.stderr),
    )
    await process.wait()

    if process.returncode != 0:
        raise RuntimeError(f"{projectID} MD5校验失败: 返回码 {process.returncode}")

    logger.info("{} MD5校验成功", projectID)


FASTQ_EXTENSIONS = (".fq.gz", ".fastq.gz", ".fq", ".fastq")
MD5_CHUNK_SIZE = 1024 * 1024


class SampleParseError(Exception):
    """样本解析异常."""


def _is_fastq_file(path: Path) -> bool:
    return path.is_file() and path.name.lower().endswith(FASTQ_EXTENSIONS)


def _open_fastq(path: Path):
    if path.name.lower().endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open("r", encoding="utf-8", errors="replace")


def _first_sequence_length(path: Path) -> int:
    """读取 FASTQ 前四行, 返回第一条序列长度."""
    try:
        with _open_fastq(path) as fh:
            lines = [fh.readline().strip() for _ in range(4)]
    except OSError as err:
        raise SampleParseError(f"读取文件失败: {path.name}: {err}") from err

    if len(lines) < 4 or not lines[0] or not lines[1]:
        raise SampleParseError(f"FASTQ 文件格式不完整: {path.name}")

    return len(lines[1])


def _file_md5(path: Path) -> str:
    """分块计算文件 MD5."""
    digest = hashlib.md5()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(MD5_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _format_size(paths: Sequence[Path]) -> str:
    """把样本关联文件的总大小转换为 MB 字符串."""
    total_bytes = sum(path.stat().st_size for path in paths)
    size_mb = total_bytes / (1024 * 1024)
    return f"{size_mb:.1f}MB"


def _read_index(path: Path) -> int:
    """从文件名识别 R1 / R2, 用于排序."""
    name = path.name.lower()
    if re.search(r"(?:^|[._-])r?1(?:[._-]|$)", name):
        return 1
    if re.search(r"(?:^|[._-])r?2(?:[._-]|$)", name):
        return 2
    return 0


def parse_samples(
    download_dir: Path,
    suffixes: Sequence[str],
) -> list[dict[str, Any]]:
    """解析样本文件并返回样本元数据.

    1. 用 fastq_suffix 从顶层文件提取样本名;
    2. 按样本名 glob 出该样本的全部 FASTQ 文件;
    3. 一个文件视为 SE, 两个文件视为 PE;
    4. 读取第一条序列确定长度, 组合为 SE100 / PE150;
    5. 汇总文件大小 (MB);
    6. 计算文件 MD5, PE 格式为 ``R1:md5\\nR2:md5``.
    """
    if not download_dir.is_dir():
        return []

    suffix_list = [str(suffix) for suffix in suffixes if str(suffix)]
    sample_names: list[str] = []
    seen_names: set[str] = set()

    # 先用配置中的 fastq_suffix 识别样本名
    for entry in sorted(download_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            continue
        for suffix in suffix_list:
            if not entry.name.endswith(suffix):
                continue
            sample_name = entry.name[: -len(suffix)].strip()
            if sample_name and sample_name not in seen_names:
                seen_names.add(sample_name)
                sample_names.append(sample_name)
            break

    records: list[dict[str, Any]] = []

    for sample_name in sample_names:
        # 按样本名 glob, 查找该样本的 R1 / R2 文件
        pattern = globlib.escape(sample_name) + "*"
        files = sorted(
            (path for path in download_dir.glob(pattern) if _is_fastq_file(path)),
            key=lambda path: (_read_index(path), path.name),
        )

        if not files:
            continue
        if len(files) > 2:
            raise SampleParseError(
                f"样本 {sample_name} 匹配到超过两个 FASTQ 文件: "
                + ", ".join(path.name for path in files)
            )

        read_length = _first_sequence_length(files[0])
        md5_values = [_file_md5(path) for path in files]

        if len(files) == 2:
            method = f"PE{read_length}"
            md5_field = f"R1:{md5_values[0]}\nR2:{md5_values[1]}"
        else:
            method = f"SE{read_length}"
            md5_field = md5_values[0]

        records.append(
            {
                "sample_name": sample_name,
                "method": method,
                "size": _format_size(files),
                "md5": md5_field,
            }
        )

    return records


class DownloadDirError(Exception):
    """下载目录异常."""

    def __init__(self, message: str):
        super().__init__(message)
        self.info = message
