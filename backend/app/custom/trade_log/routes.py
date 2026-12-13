"""成交记录 HTTP 端点 — 读写 MySQL `tsp.st_trade` (软删除)。

MySQL 不可用时返回 502, 不回退本地文件; 记录不存在返回 404。
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.custom.trade_log.store import TradeDataError, TradeStore, TradeStoreUnavailable


class TradePayload(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    side: Literal["buy", "sell"]
    trade_date: str = Field(min_length=10, max_length=10)
    trade_time: str | None = Field(default=None, max_length=5)
    price: float = Field(gt=0)
    quantity: int = Field(gt=0)
    fee: float | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=200)


def _data_dir(request: Request) -> Path:
    repo = getattr(request.app.state, "repo", None)
    data_dir = getattr(getattr(repo, "store", None), "data_dir", None)
    if data_dir is None:
        raise HTTPException(503, "数据仓库未就绪, 暂时无法读写成交记录")
    return Path(data_dir)


def _raise(exc: Exception) -> None:
    if isinstance(exc, TradeStoreUnavailable):
        raise HTTPException(502, str(exc)) from exc
    status = 404 if "不存在" in str(exc) else 400
    raise HTTPException(status, str(exc)) from exc


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/custom/trade-log", tags=["trade-log"])

    @router.get("/trades")
    def list_trades(request: Request, symbol: str | None = Query(default=None, max_length=20)):
        try:
            with TradeStore(_data_dir(request)) as store:
                return {"trades": store.list_trades(symbol)}
        except (TradeStoreUnavailable, TradeDataError) as exc:
            _raise(exc)

    @router.post("/trades")
    def add_trade(request: Request, body: TradePayload):
        try:
            with TradeStore(_data_dir(request)) as store:
                return store.create(body.model_dump())
        except (TradeStoreUnavailable, TradeDataError) as exc:
            _raise(exc)

    @router.put("/trades/{trade_id}")
    def edit_trade(request: Request, trade_id: str, body: TradePayload):
        try:
            with TradeStore(_data_dir(request)) as store:
                return store.update(trade_id, body.model_dump())
        except (TradeStoreUnavailable, TradeDataError) as exc:
            _raise(exc)

    @router.delete("/trades/{trade_id}")
    def remove_trade(request: Request, trade_id: str):
        try:
            with TradeStore(_data_dir(request)) as store:
                store.delete(trade_id)
        except (TradeStoreUnavailable, TradeDataError) as exc:
            _raise(exc)
        return {"deleted": True, "id": trade_id}

    return router
