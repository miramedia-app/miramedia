"""Scheduler task that reads viewing state from other servers."""

from __future__ import annotations

import logging
import traceback

from miramedia.config import MiraMediaConfig

log = logging.getLogger(__name__)


async def jellyfin_viewing_state_dry_run() -> None:
    cfg = MiraMediaConfig().viewing_sync
    if not cfg.enabled:
        return

    from miramedia.database import SessionLocalBackground
    from miramedia.viewing_sync.redact import redact_secret_text
    from miramedia.viewing_sync.service import ViewingSyncService

    if SessionLocalBackground is None:
        log.warning("SessionLocalBackground unavailable — skipping viewing-sync poll")
        return

    async with SessionLocalBackground() as db:
        service = ViewingSyncService(db)
        for poll in (service.poll_once, service.poll_trakt):
            try:
                await poll()
                await db.commit()
            except Exception:  # noqa: BLE001
                await db.rollback()
                # exc_info would write the raw text of each chained exception.
                log.error(  # noqa: TRY400
                    "Viewing sync failed\n%s",
                    redact_secret_text(
                        traceback.format_exc(), api_key=cfg.jellyfin.api_key
                    ),
                )
