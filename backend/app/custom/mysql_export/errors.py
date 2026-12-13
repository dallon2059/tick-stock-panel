"""导出模块的错误类型 — 便于路由层映射 HTTP 状态。"""
from __future__ import annotations


class ExportError(RuntimeError):
    """导出前置条件不满足或数据不可用 (映射 400)。"""


class ExportBusy(ExportError):
    """已有导出任务在跑 (映射 409)。"""


class MySqlUnavailable(ExportError):
    """MySQL 连接或写入失败 (映射 502)。"""


class MissingDriver(ExportError):
    """缺少 Python MySQL 驱动 (映射 503)。"""
