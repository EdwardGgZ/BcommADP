"""平台侧定时任务管理（SDK 无此能力，借鉴原平台改造）。

调度层用 APScheduler；触发时创建/复用 SDK session 并调用
``POST /api/sessions/{id}/messages``，推理仍由 SDK 完成，平台不自建 Agent。

配置存于平台；``/schedules/{id}/sessions`` 返回历次触发产生的会话记录。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import HTTPException, Request

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from .identity import current_user, platform_router
from .ownership import (
    OwnershipError,
    owner_filters,
    require_agent_owner,
    require_record,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = platform_router(prefix="/api/schedule", tags=["platform-schedules"])
DOMAIN = "schedules"
logger = logging.getLogger("bocomadp.schedules")

_scheduler = AsyncIOScheduler()
_started = False


def _register(record: dict[str, Any]) -> None:
    """把启用的定时任务注册进 APScheduler。"""
    data = record.get("data") or {}
    cron = data.get("cron_expression")
    if not cron:
        return
    try:
        trigger = CronTrigger.from_crontab(
            cron, timezone=data.get("timezone") or "UTC"
        )
    except ValueError as exc:
        logger.warning("[Schedule:%s] invalid cron %s: %s", record["id"], cron, exc)
        return
    _scheduler.add_job(
        _fire, trigger, args=[record["id"]],
        id=record["id"], replace_existing=True,
    )


def _unregister(schedule_id: str) -> None:
    try:
        _scheduler.remove_job(schedule_id)
    except Exception:
        pass


async def _fire(schedule_id: str) -> None:
    """cron 触发：复用 SDK chat 能力执行，不自行实现推理。"""
    record = await get_product_repository().get(DOMAIN, schedule_id)
    if record is None:
        return
    data = dict(record.get("data") or {})
    if not data.get("enabled", True):
        return

    settings = SdkAdapterSettings.from_env()
    session_id = str(data.get("stateful_session_id") or "")
    status, error = "ok", None
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            if not session_id:
                response = await client.post(
                    f"{settings.base_url}{settings.api_prefix}/sessions",
                    json={
                        "agentCode": record.get("agent_code") or "",
                        "title": data.get("name") or "定时任务",
                    },
                )
                if response.is_error:
                    raise RuntimeError(f"create session failed: {response.status_code}")
                created = response.json()
                session_id = str(created.get("id") or created.get("sessionId") or "")
                if data.get("stateful") and session_id:
                    data["stateful_session_id"] = session_id

            if not session_id:
                raise RuntimeError("empty session id")

            response = await client.post(
                f"{settings.base_url}{settings.api_prefix}/sessions/{session_id}/messages",
                json={
                    "content": data.get("prompt") or data.get("name") or "执行定时任务",
                    "agent": record.get("agent_code") or None,
                },
            )
            if response.is_error:
                raise RuntimeError(f"send message failed: {response.status_code}")
            _ = response.text
    except Exception as exc:  # 不让 job 因异常被移除
        logger.warning("[Schedule:%s] fire failed: %s", schedule_id, exc)
        status, error = "failed", str(exc)

    sessions = list(data.get("sessions") or [])
    sessions.append({
        "session_id": session_id,
        "fired_at": now_iso(),
        "status": status,
        "error": error,
    })
    data["sessions"] = sessions[-50:]
    await get_product_repository().update(DOMAIN, schedule_id, {"data": data})


async def stop_scheduler() -> None:
    """应用关停时停止定时任务调度器。"""
    global _started
    _started = False
    try:
        if _scheduler.running:
            _scheduler.shutdown(wait=False)
    except Exception:  # noqa: BLE001 - 关停失败不影响退出
        pass


async def start_scheduler() -> None:
    """应用启动时恢复所有启用的定时任务。"""
    global _started
    if _started:
        return
    _started = True
    records = await get_product_repository().list(DOMAIN)
    for record in records:
        if (record.get("data") or {}).get("enabled", True):
            _register(record)
    if _scheduler.get_jobs():
        _scheduler.start()
        logger.info("Scheduler started with %d jobs", len(_scheduler.get_jobs()))


def _ownership_http_error(exc: OwnershipError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _require_schedule(
    schedule_id: str, request: Request
) -> tuple[str, dict[str, Any]]:
    operator = current_user(request)
    try:
        record = await require_record(
            get_product_repository(),
            DOMAIN,
            schedule_id,
            operator,
            resource="定时任务",
            code=schedule_id,
        )
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    return operator, record


async def _require_schedule_agent(agent_code: str, operator: str) -> None:
    if not agent_code:
        return
    service = AgentService(ManageClient(SdkAdapterSettings.from_env()))
    try:
        await require_agent_owner(service, agent_code, operator)
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    except ManageClientError as exc:
        status = 404 if exc.status_code == 404 else 502
        raise HTTPException(status_code=status, detail=exc.detail) from exc
    except AgentServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/")
async def list_schedules(request: Request) -> dict[str, Any]:
    owner = await visible_owner(current_user(request))
    items = await get_product_repository().list(DOMAIN, filters=owner_filters(owner))
    return {"items": items, "total": len(items)}


@router.post("/", status_code=201)
async def create_schedule(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    if not payload.get("name") or not payload.get("cron_expression"):
        raise HTTPException(status_code=400, detail="missing name or cron_expression")
    operator = current_user(request)
    agent_code = str(payload.get("agent_code") or "")
    await _require_schedule_agent(agent_code, operator)
    record = {
        "id": new_id(),
        "user_id": operator,
        "agent_code": agent_code,
        "data": {
            "name": payload["name"],
            "description": payload.get("description", ""),
            "enabled": payload.get("enabled", True),
            "timezone": payload.get("timezone", "UTC"),
            "cron_expression": payload["cron_expression"],
            "prompt": payload.get("prompt", ""),
            "chat_model_config": payload.get("chat_model_config", {}),
            "stateful": payload.get("stateful", False),
            "sessions": [],
        },
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(DOMAIN, record)
    if record["data"]["enabled"]:
        _register(record)
    return {"schedule_id": record["id"]}


@router.get("/{schedule_id}")
async def get_schedule(schedule_id: str, request: Request) -> dict[str, Any]:
    _, record = await _require_schedule(schedule_id, request)
    return record


@router.patch("/{schedule_id}")
async def update_schedule(
    schedule_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    _, record = await _require_schedule(schedule_id, request)
    data = dict(record.get("data") or {})
    for key in (
        "name", "description", "enabled", "cron_expression",
        "timezone", "stateful", "prompt",
    ):
        if key in payload:
            data[key] = payload[key]
    updated = await get_product_repository().update(DOMAIN, schedule_id, {"data": data})
    if data.get("enabled"):
        _register(updated or record)
    else:
        _unregister(schedule_id)
    return updated or record


@router.delete("/{schedule_id}", status_code=204)
async def delete_schedule(schedule_id: str, request: Request) -> None:
    await _require_schedule(schedule_id, request)
    if not await get_product_repository().delete(DOMAIN, schedule_id):
        raise HTTPException(status_code=404, detail="schedule not found")
    _unregister(schedule_id)


@router.get("/{schedule_id}/sessions")
async def schedule_sessions(schedule_id: str, request: Request) -> dict[str, Any]:
    _, record = await _require_schedule(schedule_id, request)
    sessions = (record.get("data") or {}).get("sessions") or []
    return {"sessions": sessions, "total": len(sessions)}
