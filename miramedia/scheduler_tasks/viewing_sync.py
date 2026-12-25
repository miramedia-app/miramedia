"""Scheduler task for Jellyfin viewing-state dry-run."""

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
    from miramedia.viewing_sync.service import ViewingSyncDryRunService

    if SessionLocalBackground is None:
        log.warning("SessionLocalBackground unavailable — skipping viewing-sync poll")
        return

    async with SessionLocalBackground() as db:
        service = ViewingSyncDryRunService(db)
        try:
            await service.poll_once()
            await db.commit()
        except Exception:
            await db.rollback()
            # exc_info would write the raw text of each chained exception.
            log.error(  # noqa: TRY400
                "Jellyfin viewing-state dry-run failed\n%s",
                redact_secret_text(
                    traceback.format_exc(), api_key=cfg.jellyfin.api_key
                ),
            )
