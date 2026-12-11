from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.database import (
    create_memory_rule,
    get_conn,
    list_memory_rules,
    toggle_memory_rule,
    update_memory_rule,
)
from app.schemas import MemoryRuleCreate, MemoryRuleUpdate

router = APIRouter(prefix="/api/memory", tags=["memory"])


@router.get("")
def list_memory_route() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return list_memory_rules(conn, active_only=False)


@router.post("")
def create_memory_route(payload: MemoryRuleCreate) -> dict[str, Any]:
    if not payload.noi_dung.strip():
        raise HTTPException(status_code=400, detail="Nội dung quy tắc không được để trống.")
    with get_conn() as conn:
        return create_memory_rule(conn, payload.noi_dung, payload.nhom)


@router.put("/{rule_id}")
def update_memory_route(rule_id: int, payload: MemoryRuleUpdate) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    if "is_active" in updates:
        updates["is_active"] = 1 if updates["is_active"] else 0
    with get_conn() as conn:
        updated = update_memory_rule(conn, rule_id, updates)
    if updated is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy quy tắc.")
    return updated


@router.patch("/{rule_id}/toggle")
def toggle_memory_route(rule_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        updated = toggle_memory_rule(conn, rule_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy quy tắc.")
    return updated
