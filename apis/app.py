"""NMOP FastAPI 聚合服务.

自动发现 ``apis/routers`` 目录下所有 ``router_*.py`` 模块, 并注册其中名为
``router`` 的 ``APIRouter`` 对象, 统一提供正式 API 接口.

运行方式::

    python apis/app.py

或::

    uvicorn app:app --app-dir apis --host 0.0.0.0 --port 20088

启动后可访问 ``http://<host>:20088/docs`` 查看接口文档.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path
from types import ModuleType

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

logger = logging.getLogger("nmop.app")

APIS_DIR = Path(__file__).resolve().parent
ROUTERS_DIR = APIS_DIR / "routers"
ROUTER_GLOB = "router_*.py"

# 路由模块通过 importlib 按文件加载, 需要确保能 import 同目录的公共模块
if str(APIS_DIR) not in sys.path:
    sys.path.insert(0, str(APIS_DIR))


def load_module_from_path(path: Path) -> ModuleType:
    """按文件路径加载路由模块.

    路由文件位于 ``apis/routers/router_*.py``, 通过 importlib 按文件加载,
    并用文件名去掉后缀后的名称注册模块.
    """
    module_name = path.stem.replace("-", "_")
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载路由模块: {path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def register_routers(application: FastAPI) -> list[str]:
    """发现并注册所有 routers/router_*.py 中定义的 router."""
    registered: list[str] = []

    for path in sorted(ROUTERS_DIR.glob(ROUTER_GLOB)):
        if path.stat().st_size == 0:
            logger.warning("跳过空路由文件: %s", path.name)
            continue

        module = load_module_from_path(path)
        router = getattr(module, "router", None)
        if router is None:
            logger.warning("跳过未定义 router 的文件: %s", path.name)
            continue

        application.include_router(router)
        registered.append(path.name)
        logger.info("已注册路由文件: %s", path.name)

    if not registered:
        logger.warning("未发现任何可用的路由文件 (%s)", ROUTER_GLOB)

    return registered


def create_app() -> FastAPI:
    application = FastAPI(
        title="NMOP 多组学分析平台 API", # 标题, 显示在 /docs 界面顶部
        description="NMOP 平台后端调度接口, 聚合 apis/routers/router_*.py 中的全部路由.",
        version="0.1.0",
    )

    # 测试阶段允许前端页面跨源访问; 生产环境请收紧 allow_origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    register_routers(application)
    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=20088)
