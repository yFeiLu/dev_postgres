#!/usr/bin/env python3
"""回填历史样本元数据.

扫描 rawdata 下已存在的数据集目录, 复用 ``router_download.py`` 的样本解析逻辑,
把 method / size / md5 更新到 samples 表中已存在的样本行.

默认只预览, 不写数据库; 确认后使用 ``--apply`` 执行更新.

用法::

    # 预览所有数据集
    python apis/backfill_samples.py

    # 只预览某个数据集
    python apis/backfill_samples.py --dataset X101SC26021935-Z01-J285

    # 实际更新
    python apis/backfill_samples.py --apply

    # 实际更新指定数据集
    python apis/backfill_samples.py --apply --dataset X101SC26021935-Z01-J285
"""

from __future__ import annotations

import argparse
import importlib.util
import logging
import sys
from pathlib import Path
from types import ModuleType

APIS_DIR = Path(__file__).resolve().parent
if str(APIS_DIR) not in sys.path:
    sys.path.insert(0, str(APIS_DIR))

from utils.postgres_operation import (  # noqa: E402
    ConfigurationError,
    DatabaseError,
    Operator,
    load_config,
)

logger = logging.getLogger("nmop.backfill")


def load_download_module() -> ModuleType:
    """加载 routers/router_download.py, 复用已有的样本解析与下载配置."""
    path = APIS_DIR / "routers" / "router_download.py"
    spec = importlib.util.spec_from_file_location("router_download", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载下载模块: {path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules["router_download"] = module
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="回填 rawdata 中历史样本的 method / size / md5 元数据",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际写数据库; 默认只预览",
    )
    parser.add_argument(
        "--dataset",
        action="append",
        default=None,
        help="只处理指定数据集名称, 可重复指定",
    )
    parser.add_argument(
        "--rawdata",
        type=Path,
        default=None,
        help="rawdata 根目录; 默认读取 configs/local_server.yaml 的 TargetDatabase",
    )
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    args = parse_args()
    download_module = load_download_module()

    rawdata_root = (args.rawdata or download_module.dataStore).expanduser().resolve()
    fastq_suffixes = download_module.fastq_suffixes

    if not rawdata_root.is_dir():
        logger.error("rawdata 目录不存在: %s", rawdata_root)
        return 1
    if not fastq_suffixes:
        logger.error("configs/local_server.yaml 中未配置 fastq_suffix")
        return 1

    mode = "APPLY" if args.apply else "DRY-RUN"
    logger.info("开始回填 (%s), rawdata=%s", mode, rawdata_root)
    logger.info("fastq_suffix=%s", fastq_suffixes)

    selected = set(args.dataset or [])
    errors = 0
    totals = {
        "datasets": 0,
        "parsed_samples": 0,
        "matched_samples": 0,
        "updated_samples": 0,
    }

    try:
        with Operator(load_config()) as operator:
            datasets = operator.fetch_all(
                "SELECT id, dataset_name, status FROM datasets ORDER BY id"
            )

            for dataset in datasets:
                dataset_id = int(dataset["id"])
                dataset_name = dataset["dataset_name"]

                if selected and dataset_name not in selected:
                    continue

                dataset_dir = rawdata_root / dataset_name
                if not dataset_dir.is_dir():
                    logger.debug("跳过无 rawdata 目录的数据集: %s", dataset_name)
                    continue

                totals["datasets"] += 1

                try:
                    parsed = download_module.parse_samples(
                        dataset_dir,
                        fastq_suffixes,
                    )
                except Exception as err:  # noqa: BLE001
                    errors += 1
                    logger.error(
                        "解析样本失败 dataset=%s error=%s",
                        dataset_name,
                        err,
                    )
                    continue

                existing_rows = operator.fetch_all(
                    "SELECT sample_name FROM samples WHERE dataset_id = %s",
                    (dataset_id,),
                )
                existing = {str(row["sample_name"]) for row in existing_rows}
                parsed_by_name = {
                    str(sample["sample_name"]): sample
                    for sample in parsed
                }

                matched = [
                    parsed_by_name[name]
                    for name in sorted(existing)
                    if name in parsed_by_name
                ]
                missing_in_parse = sorted(existing - set(parsed_by_name))
                missing_in_db = sorted(set(parsed_by_name) - existing)

                logger.info(
                    "dataset=%s status=%s db_samples=%d parsed=%d matched=%d "
                    "missing_in_db=%d missing_in_parse=%d",
                    dataset_name,
                    dataset.get("status"),
                    len(existing),
                    len(parsed),
                    len(matched),
                    len(missing_in_db),
                    len(missing_in_parse),
                )

                if missing_in_db:
                    logger.warning(
                        "dataset=%s 解析出但数据库不存在的样本: %s",
                        dataset_name,
                        ", ".join(missing_in_db),
                    )
                if missing_in_parse:
                    logger.warning(
                        "dataset=%s 数据库存在但目录中未匹配到的样本: %s",
                        dataset_name,
                        ", ".join(missing_in_parse),
                    )

                totals["parsed_samples"] += len(parsed)
                totals["matched_samples"] += len(matched)

                if not args.apply or not matched:
                    continue

                try:
                    updated = operator.update_sample_metadata(dataset_id, matched)
                    totals["updated_samples"] += updated
                    logger.info(
                        "dataset=%s 更新样本元数据 %d 条",
                        dataset_name,
                        updated,
                    )
                except (DatabaseError, ConfigurationError) as err:
                    errors += 1
                    logger.error(
                        "更新样本元数据失败 dataset=%s error=%s",
                        dataset_name,
                        err,
                    )
    except ConfigurationError as err:
        logger.error("读取数据库配置失败: %s", err)
        return 1

    logger.info(
        "回填完成 (%s): datasets=%d, parsed_samples=%d, matched_samples=%d, "
        "updated_samples=%d, errors=%d",
        mode,
        totals["datasets"],
        totals["parsed_samples"],
        totals["matched_samples"],
        totals["updated_samples"],
        errors,
    )

    if not args.apply:
        logger.info("当前为 DRY-RUN, 未修改数据库; 确认后使用 --apply 执行更新")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
