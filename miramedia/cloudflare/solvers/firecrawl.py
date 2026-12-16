"""Firecrawl scrape-API solver.

Managed scrape service with stealth + proxy built in. Free tier is 500 lifetime
credits then rate-limited, so it's best as a fallback rather than a daily
driver. Returns rendered HTML only (no cookie jar), which is all the indexer
parser needs.

Docs: https://docs.firecrawl.dev/api-reference/endpoint/scrape
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import httpx2

from miramedia.cloudflare.solvers import SolveResult
from miramedia.cloudflare.solvers.logging import solver_log_url

if TYPE_CHECKING:
    from miramedia.cloudflare.config import FirecrawlConfig
    from miramedia.cloudflare.solvers import ProgressCb

log = logging.getLogger(__name__)


class FirecrawlSolver:
    """Firecrawl ``/v1/scrape`` adapter."""

    def __init__(
        self, config: FirecrawlConfig, proxy: str = "", timeout: float = 180.0
    ) -> None:
        self.api_key = config.api_key
        self.base_url = config.base_url.rstrip("/")
        self.proxy = proxy
        self.timeout = timeout

    def solve(self, url: str, progress: ProgressCb | None = None) -> SolveResult | None:
        if not self.api_key:
            log.error("firecrawl solver missing api_key")
            return None
        if progress is not None:
            try:
                progress("Scraping via Firecrawl…")
            except Exception:  # noqa: S110 — progress sink must never break the solve
                pass
        payload: dict[str, object] = {"url": url, "formats": ["rawHtml"]}
        # Firecrawl's "stealth" proxy mode is the one that beats Cloudflare.
        payload["proxy"] = "stealth" if not self.proxy else self.proxy
        try:
            resp = httpx2.post(
                f"{self.base_url}/v1/scrape",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            log.error(  # noqa: TRY400 — must not log exception text or traceback
                "firecrawl request failed for %s (%s)",
                solver_log_url(url),
                type(exc).__name__,
            )
            return None

        if not data.get("success", True):
            log.warning(
                "firecrawl did not scrape %s (provider error)",
                solver_log_url(url),
            )
            return None
        body = data.get("data")
        if not body:
            log.warning(
                "firecrawl returned ok with empty data for %s",
                solver_log_url(url),
            )
            return None
        html = body.get("rawHtml") or body.get("html")
        if not html:
            log.warning(
                "firecrawl returned ok with no html for %s",
                solver_log_url(url),
            )
            return None
        return SolveResult(html=html)
