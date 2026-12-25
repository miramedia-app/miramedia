"""Scheduler-owned encode preview worker."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia import database
from miramedia.encode import preview_repository as repo
from miramedia.encode.preflight import run_preflight
from miramedia.encode.preflight_schemas import (
    PreflightCounts,
    PreflightItem,
    PreflightPolicy,
)
from miramedia.encode.service import EncodeService, Kind

log = logging.getLogger(__name__)


class PreviewFenceLostError(Exception):
    """The preview owner lost its lease."""


def _raise_fence_lost() -> None:
    raise PreviewFenceLostError


def _background_sessionmaker() -> async_sessionmaker[AsyncSession]:
    maker = database.SessionLocalBackground
    if maker is None:
        msg = "Background session factory is not initialized"
        raise RuntimeError(msg)
    return maker


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def run_encode_preview_loop(stop: asyncio.Event) -> None:
    claim_owner = uuid4()
    pending: asyncio.Task | None = None
    try:
        while not stop.is_set():
            async with _background_sessionmaker()() as db:
                await repo.sweep_maintenance(db)
                await db.commit()
            if pending is not None and not pending.done():
                await _sleep(stop, repo.CLAIM_POLL_SECONDS)
                continue
            claimed = await _try_claim(claim_owner)
            if claimed is None:
                await _sleep(stop, repo.CLAIM_POLL_SECONDS)
                continue
            preview_id, token, kind, limit_files, budget = claimed
            pending = asyncio.create_task(
                _run_claimed(
                    stop,
                    claim_owner,
                    preview_id,
                    token,
                    kind,
                    limit_files,
                    budget,
                )
            )
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


async def _try_claim(
    claim_owner: UUID,
) -> tuple[UUID, UUID, str | None, int, float] | None:
    async with _background_sessionmaker()() as db:
        claimed = await repo.try_claim(db, claim_owner)
        if claimed is None:
            await db.rollback()
            return None
        await db.commit()
        return claimed


async def _run_claimed(  # noqa: C901
    stop: asyncio.Event,
    _claim_owner: UUID,
    preview_id: UUID,
    claim_token: UUID,
    kind: str | None,
    limit_files: int,
    time_budget_seconds: float,
) -> None:
    cancel_event = asyncio.Event()
    lost = asyncio.Event()
    ordinal = 0
    counts = PreflightCounts()
    kind_filter = cast(Kind | None, kind)

    async def heartbeat_loop() -> None:
        while not lost.is_set() and not stop.is_set():
            await _sleep(stop, repo.HEARTBEAT_SECONDS)
            if lost.is_set() or stop.is_set():
                break
            try:
                async with _background_sessionmaker()() as db:
                    still_owner, cancel = await repo.heartbeat(
                        db, preview_id, claim_token
                    )
                    await db.commit()
            except Exception as exc:  # noqa: BLE001
                log.log(logging.ERROR, type(exc).__name__)
                lost.set()
                cancel_event.set()
                break
            if not still_owner:
                lost.set()
                cancel_event.set()
                break
            if cancel:
                cancel_event.set()

    hb_task = asyncio.create_task(heartbeat_loop())
    try:
        async with _background_sessionmaker()() as db:
            from miramedia.encode.models import EncodePreviewRun

            header = await db.get(EncodePreviewRun, preview_id)
            if header is not None and header.cancel_requested:
                cancel_event.set()

        service = EncodeService(None)

        async def on_start(policy: PreflightPolicy, started_at: datetime) -> None:
            if lost.is_set():
                _raise_fence_lost()
            async with _background_sessionmaker()() as db:
                if lost.is_set():
                    _raise_fence_lost()
                ok = await repo.persist_on_start(
                    db,
                    preview_id,
                    claim_token,
                    policy=policy,
                    started_at=started_at,
                )
                await db.commit()
            if not ok:
                lost.set()
                _raise_fence_lost()

        async def on_item(item: PreflightItem) -> None:
            nonlocal ordinal, counts
            if lost.is_set():
                _raise_fence_lost()
            ordinal += 1
            counts = PreflightCounts(
                matches=counts.matches + (1 if item.disposition == "matches" else 0),
                skipped_hdr=counts.skipped_hdr
                + (1 if item.disposition == "skipped_hdr" else 0),
                would_encode=counts.would_encode
                + (1 if item.disposition == "would_encode" else 0),
                probe_failed=counts.probe_failed
                + (1 if item.disposition == "probe_failed" else 0),
                source_missing=counts.source_missing
                + (1 if item.disposition == "source_missing" else 0),
            )
            async with _background_sessionmaker()() as db:
                if lost.is_set():
                    _raise_fence_lost()
                ok = await repo.persist_item(
                    db,
                    preview_id,
                    claim_token,
                    ordinal=ordinal - 1,
                    item=item,
                    counts=counts,
                    processed_count=ordinal,
                )
                await db.commit()
            if not ok:
                lost.set()
                _raise_fence_lost()

        if stop.is_set():
            cancel_event.set()

        if lost.is_set():
            return

        result = await run_preflight(
            service,
            kind=kind_filter,
            limit_files=limit_files,
            time_budget_seconds=time_budget_seconds,
            cancel_event=cancel_event,
            on_start=on_start,
            on_item=on_item,
        )
        if lost.is_set():
            return
        async with _background_sessionmaker()() as db:
            if lost.is_set():
                return
            ok = await repo.persist_terminal_engine(db, preview_id, claim_token, result)
            await db.commit()
        if not ok:
            lost.set()
    except PreviewFenceLostError:
        return
    except Exception as exc:
        if lost.is_set():
            return
        log.exception("Encode preview worker failed")
        if lost.is_set():
            return
        async with _background_sessionmaker()() as db:
            if lost.is_set():
                return
            await repo.persist_terminal_failure(
                db,
                preview_id,
                claim_token,
                reason="worker_error",
                failure_class=type(exc).__name__,
            )
            await db.commit()
    finally:
        hb_task.cancel()
        await asyncio.gather(hb_task, return_exceptions=True)
