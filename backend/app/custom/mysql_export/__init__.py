"""分钟K导出到 MySQL — L2 二开模块 (方案 A)。

Parquet 仍是唯一事实源: 本模块只把 kline_minute 的增量幂等写入外部 MySQL,
供其他软件只读消费; 不改变任何核心读取路径, 卸载本目录即整体停用。
配置见 data/mysql_export.json, 口令可用 TSP_MYSQL_PASSWORD 覆盖。
"""
from __future__ import annotations

from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    BackendExtensionRegistrar,
    ExtensionContext,
)

EXTENSION_ID = "mysql_export.minute"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


def setup(registrar: BackendExtensionRegistrar) -> None:
    from app.custom.mysql_export.routes import build_router

    registrar.include_router(build_router())


def startup(context: ExtensionContext) -> None:
    from app.custom.mysql_export.scheduler import register_schedule

    register_schedule(context)
