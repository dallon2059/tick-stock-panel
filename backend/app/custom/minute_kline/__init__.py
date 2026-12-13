"""分钟K多周期 — L2 二开模块。

本地 1m 分区聚合为 1/5/15/30/60/120 分钟 K 线, 支持时间游标向前翻页。
不新增落库、不复制数据源逻辑; 剔除本目录即整体停用。
"""
from __future__ import annotations

from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    BackendExtensionRegistrar,
    ExtensionContext,
)

EXTENSION_ID = "minute_kline.aggregate"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


def setup(registrar: BackendExtensionRegistrar) -> None:
    from app.custom.minute_kline.routes import build_router

    registrar.include_router(build_router())


def startup(context: ExtensionContext) -> None:
    _ = context
