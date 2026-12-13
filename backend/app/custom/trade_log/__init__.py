"""人工成交记录 — L2 二开模块。

只做买卖记录的持久化; 图表标注与 FIFO 盈亏在前端计算, 后端不产生交易建议。
剔除本目录即整体停用, 不影响任何核心读取路径。
"""
from __future__ import annotations

from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    BackendExtensionRegistrar,
    ExtensionContext,
)

EXTENSION_ID = "trade_log.records"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


def setup(registrar: BackendExtensionRegistrar) -> None:
    from app.custom.trade_log.routes import build_router

    registrar.include_router(build_router())


def startup(context: ExtensionContext) -> None:
    _ = context
