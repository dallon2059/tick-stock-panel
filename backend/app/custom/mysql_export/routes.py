"""MySQL 导出 HTTP 端点 — 状态查询与手动触发/回补。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.custom.mysql_export.config import ConfigError, config_path, load_config, redact
from app.custom.mysql_export.errors import ExportBusy, ExportError, MissingDriver, MySqlUnavailable
from app.custom.mysql_export.exporter import read_state, run_export
from app.custom.mysql_export.writer import driver_available
from app.services.minute_adjust import minute_basis_is_raw


class RunPayload(BaseModel):
    symbols: list[str] | None = Field(default=None, max_length=200)
    start: str | None = Field(default=None, max_length=10)
    end: str | None = Field(default=None, max_length=10)


def _data_dir(request: Request) -> Path:
    repo = getattr(request.app.state, "repo", None)
    data_dir = getattr(getattr(repo, "store", None), "data_dir", None)
    if data_dir is None:
        raise HTTPException(503, "数据仓库未就绪, 暂时无法导出")
    return Path(data_dir)


def _parse_date(value: str | None, label: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(400, f"{label} 必须是 YYYY-MM-DD: {value!r}") from None


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/custom/mysql-export", tags=["mysql-export"])

    @router.get("/status")
    def status(request: Request):
        data_dir = _data_dir(request)
        state = read_state(data_dir)
        try:
            config = load_config(data_dir)
        except ConfigError as exc:
            return {
                "configured": config_path(data_dir).exists(),
                "config_error": str(exc),
                "minute_basis_raw": minute_basis_is_raw(data_dir),
                "driver_available": driver_available(),
                "last_run": state.get("last_run"),
                "last_error": state.get("last_error"),
            }
        return {
            "configured": config_path(data_dir).exists(),
            "config": redact(config),
            "minute_basis_raw": minute_basis_is_raw(data_dir),
            "driver_available": driver_available(),
            "last_run": state.get("last_run"),
            "last_error": state.get("last_error"),
        }

    @router.post("/run")
    def run(request: Request, body: RunPayload | None = None):
        data_dir = _data_dir(request)
        payload = body or RunPayload()
        try:
            stats = run_export(
                data_dir,
                symbols=payload.symbols,
                start=_parse_date(payload.start, "start"),
                end=_parse_date(payload.end, "end"),
            )
            return {"status": "ok", **stats}
        except ExportBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except MissingDriver as exc:
            raise HTTPException(503, str(exc)) from exc
        except MySqlUnavailable as exc:
            raise HTTPException(502, str(exc)) from exc
        except (ExportError, ConfigError) as exc:
            raise HTTPException(400, str(exc)) from exc

    return router
