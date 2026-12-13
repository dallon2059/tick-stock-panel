"""定时导出注册 — 复用项目已有的 AsyncIOScheduler, 不另起线程/调度器。

启动钩子在 lifespan 内执行, 此时 app.state.scheduler 已创建; 拿不到就只跳过
定时任务, 手动 /run 仍然可用, 不能因为调度缺失让扩展加载失败。
"""
from __future__ import annotations

import logging
from pathlib import Path

from app.custom.mysql_export.config import ExportConfig, load_config
from app.custom.mysql_export.exporter import record_failure, run_export
from app.extensions.contracts import ExtensionContext

logger = logging.getLogger(__name__)


def register_schedule(context: ExtensionContext) -> None:
    config = load_config(context.data_dir)
    if not config.enabled or not config.schedule:
        logger.info("mysql export: 未启用或未配置 schedule, 跳过定时任务")
        return
    hour, minute = (int(part) for part in config.schedule.split(":"))
    scheduler = _scheduler()
    if scheduler is None:
        logger.info("mysql export: 调度器不可用, 定时导出未注册 (可手动调用 /run)")
        return
    scheduler.add_job(
        run_scheduled_export,
        "cron",
        hour=hour,
        minute=minute,
        args=[context.data_dir],
        id="mysql_export_minute",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    logger.info("mysql export: 定时任务已注册 %s -> %s", config.schedule, config.target())


def run_scheduled_export(data_dir: Path) -> None:
    try:
        stats = run_export(data_dir)
        logger.info("mysql export: 定时导出完成 %s 行 -> %s", stats["rows_written"], stats["target"])
    except Exception as exc:  # noqa: BLE001 — 定时任务失败只留痕, 不能让调度器崩
        logger.warning("mysql export 定时任务失败: %s", exc)
        record_failure(data_dir, str(exc))


def _scheduler():
    try:
        from app.main import app as fastapi_app
    except Exception as exc:  # noqa: BLE001 — 循环导入/启动早期都不应中断扩展
        logger.warning("mysql export: 无法获取 app 实例: %s", exc)
        return None
    scheduler = getattr(fastapi_app.state, "scheduler", None)
    return scheduler if scheduler is not None and getattr(scheduler, "running", False) else None


def schedule_for(config: ExportConfig) -> tuple[int, int] | None:
    """便于测试: 把 HH:MM 解析成 (hour, minute)。"""
    if not config.schedule:
        return None
    hour, minute = (int(part) for part in config.schedule.split(":"))
    return hour, minute
