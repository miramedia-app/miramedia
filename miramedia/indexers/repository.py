import ipaddress
import logging
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.exceptions import BadRequestError, NotFoundError
from miramedia.indexers.backends.native import invalidate_native_indexer
from miramedia.indexers.mirror_state import (
    MirrorRuleError,
    apply_user_update,
    derive_available_urls,
    load_entries,
    mirrors_from_urls,
)
from miramedia.indexers.models import IndexerQueryResult, IndexerSite
from miramedia.indexers.schemas import (
    IndexerQueryResult as IndexerQueryResultSchema,
)
from miramedia.indexers.schemas import (
    IndexerQueryResultId,
    IndexerSiteCreate,
    IndexerSiteId,
    IndexerSiteRead,
    IndexerSiteUpdate,
    MirrorEntry,
)
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites import get_preloaded_sites
from miramedia.notifications.destination_policy import validate_resolved_address

log = logging.getLogger(__name__)


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


def _refuse_key_for_new_origin(urls: list[str], *, known: list[str]) -> None:
    """A stored API key must not go to a server that the site did not use before."""
    if {_origin(url) for url in urls} - {_origin(url) for url in known}:
        msg = (
            "The site has a new address. Open Edit, and enter the new URL "
            "together with the API key."
        )
        raise MirrorRuleError(msg)


def _require_torznab_url(url: str) -> None:
    """Refuse an address that no Torznab server has. A private one is normal."""
    msg = "Enter the address of the Torznab server with http:// or https://"
    try:
        parts = urlsplit(url)
        _port = parts.port  # Access validates the port.
    except ValueError:
        raise BadRequestError(msg) from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or "\\" in parts.netloc
    ):
        raise BadRequestError(msg)
    try:
        ipaddress.ip_address(parts.hostname)
    except ValueError:
        return
    if not validate_resolved_address(
        parts.hostname, allow_private_network=True
    ).allowed:
        raise BadRequestError(msg)


_CLASS_OWNED_FIELDS = (
    "name",
    "supports_tv",
    "supports_movies",
    "cloudflare_protected",
)


class IndexerRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_result(
        self, result_id: IndexerQueryResultId, *, for_recovery: bool = False
    ) -> IndexerQueryResultSchema:
        row = await self.db.get(IndexerQueryResult, result_id)
        if row is None:
            msg = "This search result is not stored any more. Search again."
            raise NotFoundError(msg)
        result = IndexerQueryResultSchema.model_validate(row)
        # A pending attempt can still check the client for a job already sent.
        if not for_recovery:
            await self.require_current_source(result)
        return result

    async def require_current_source(self, result: IndexerQueryResultSchema) -> None:
        """Check the source again before using a saved URL or starting a job."""
        site_id = result.source_site_id
        revision = result.source_config_revision
        if site_id is None and revision is None:
            # Manual uploads, external backends and pre-migration results.
            return
        if site_id is not None and revision is not None:
            # Read the current revision even if the session already loaded the site.
            current = await self.db.scalar(
                select(IndexerSite.config_revision).where(
                    IndexerSite.id == site_id, IndexerSite.enabled.is_(True)
                )
            )
            if current == revision:
                return
        msg = "This search source changed or is no longer available. Search again."
        raise NotFoundError(msg)

    async def save_result(
        self, result: IndexerQueryResultSchema
    ) -> IndexerQueryResultSchema:
        """Persist one indexer result (idempotent)."""
        saved = await self.save_results([result])
        return saved[0] if saved else result

    async def save_results(
        self, results: list[IndexerQueryResultSchema]
    ) -> list[IndexerQueryResultSchema]:
        """Idempotent batch persist — one commit per call.

        Streaming search saves each chunk before sending live IDs. Other
        searches save a complete batch. A repeated ID is a no-op.
        """
        if not results:
            return []

        ids: list[UUID] = [r.id for r in results]
        existing_ids = set(
            (
                await self.db.execute(
                    select(IndexerQueryResult.id).where(IndexerQueryResult.id.in_(ids))
                )
            )
            .scalars()
            .all()
        )
        for result in results:
            if result.id in existing_ids:
                continue
            # Different actions can share all their display fields. Persist each
            # exposed ID exactly once. Keep presentation keys out of storage.
            existing_ids.add(result.id)
            self.db.add(
                IndexerQueryResult(
                    id=result.id,
                    source_site_id=result.source_site_id,
                    source_config_revision=result.source_config_revision,
                    title=result.title,
                    download_url=result.download_url,
                    seeders=parse_seeders(result.seeders),
                    flags=result.flags,
                    quality=result.quality,
                    season=result.season,
                    episode=result.episode,
                    size=result.size,
                    usenet=result.usenet,
                    age=result.age,
                    score=result.score,
                    indexer=result.indexer,
                )
            )

        await self.db.commit()
        return results

    # --- IndexerSite CRUD ---

    async def get_all_sites(self) -> list[IndexerSiteRead]:
        stmt = select(IndexerSite).order_by(
            IndexerSite.priority.asc(), IndexerSite.name.asc()
        )
        result = await self.db.execute(stmt)
        sites = result.scalars().all()
        return [IndexerSiteRead.model_validate(s) for s in sites]

    async def record_site_test(self, site_id: IndexerSiteId, status_value: str) -> None:
        """Persist the result of the most recent connectivity test on the site row."""
        from datetime import UTC, datetime

        site = await self.db.get(IndexerSite, site_id)
        if site is None:
            return
        site.last_test_status = status_value
        site.last_test_at = datetime.now(UTC)
        await self.db.commit()

    async def record_site_success(self, site_id: IndexerSiteId) -> None:
        """Stamp ``last_success_at`` so users can see which sites are actually returning."""
        from datetime import UTC, datetime

        site = await self.db.get(IndexerSite, site_id)
        if site is None:
            return
        site.last_success_at = datetime.now(UTC)
        await self.db.commit()

    async def get_site(self, site_id: IndexerSiteId) -> IndexerSiteRead:
        site = await self.db.get(IndexerSite, site_id)
        if not site:
            msg = f"Indexer site {site_id} not found"
            raise ValueError(msg)
        return IndexerSiteRead.model_validate(site)

    async def create_site(self, data: IndexerSiteCreate) -> IndexerSiteRead:
        dump = data.model_dump()
        # A user-created site's mirrors are all deletable (source="user"), with
        # the active URL first. ``available_urls`` is derived from them.
        mirrors = mirrors_from_urls(
            list(dump.get("available_urls") or []),
            dump["url"],
            source="user",
        )
        if data.site_type == "native":
            if data.name not in get_preloaded_sites():
                msg = f"There is no built-in site with the name {data.name!r}"
                raise BadRequestError(msg)
            try:
                mirrors = apply_user_update(
                    [], mirrors, data.url, validate_new_urls=True
                )
            except MirrorRuleError as exc:
                raise BadRequestError(str(exc)) from None
        else:
            for url in (dump["url"], *(m.url for m in mirrors)):
                _require_torznab_url(url)
        dump["available_urls"] = derive_available_urls(mirrors)
        dump["mirrors"] = [m.model_dump() for m in mirrors]
        site = IndexerSite(
            id=uuid4(),
            **dump,
        )
        self.db.add(site)
        await self.db.commit()
        await self.db.refresh(site)
        invalidate_native_indexer()
        return IndexerSiteRead.model_validate(site)

    async def update_site(
        self, site_id: IndexerSiteId, data: IndexerSiteUpdate
    ) -> IndexerSiteRead:
        site = await self.db.get(IndexerSite, site_id, with_for_update=True)
        if not site:
            msg = f"Indexer site {site_id} not found"
            raise ValueError(msg)

        # Snapshot the stored mirror list before applying scalar changes so the
        # seeded/user classification is read from storage, not the client.
        existing_mirrors = load_entries(site.mirrors, site.available_urls, site.url)

        stored_url = site.url

        update_data = data.model_dump(exclude_none=True)
        # Mirror fields are reconciled separately (see below), not blindly set.
        update_data.pop("mirrors", None)
        update_data.pop("available_urls", None)
        if site.site_type == "native":
            # The class of the site owns these values. The search reads them there.
            changed = [
                key
                for key in _CLASS_OWNED_FIELDS
                if key in update_data and update_data[key] != getattr(site, key)
            ]
            if changed:
                msg = f"A built-in site has a fixed value for: {', '.join(changed)}"
                raise MirrorRuleError(msg)
        for key, value in update_data.items():
            setattr(site, key, value)

        new_url = data.url if data.url is not None else site.url
        incoming: list[MirrorEntry] | None = None
        if data.mirrors is not None:
            incoming = data.mirrors
        elif data.available_urls is not None:
            # Legacy flat list: full replace, all enabled, order as given. The
            # reconcile still enforces that seeded mirrors cannot be dropped.
            incoming = [
                MirrorEntry(url=u, enabled=True, source="user")
                for u in data.available_urls
            ]

        reconciled: list[MirrorEntry] | None = None
        if incoming is not None:
            reconciled = apply_user_update(
                existing_mirrors,
                incoming,
                new_url,
                validate_new_urls=site.site_type == "native",
            )
        elif data.url is not None and new_url not in derive_available_urls(
            existing_mirrors
        ):
            # Active URL changed to an endpoint that isn't an enabled mirror
            # (e.g. a Torznab URL edit): make it the active user mirror while
            # keeping any existing mirrors.
            reconciled = apply_user_update(
                existing_mirrors,
                [
                    MirrorEntry(url=new_url, enabled=True, source="user"),
                    *existing_mirrors,
                ],
                new_url,
                validate_new_urls=site.site_type == "native",
            )

        if site.api_key and data.api_key is None:
            _refuse_key_for_new_origin(
                [new_url, *derive_available_urls(reconciled or [])],
                known=[stored_url, *(entry.url for entry in existing_mirrors)],
            )

        if site.site_type != "native":
            known = {stored_url, *(entry.url for entry in existing_mirrors)}
            for url in {new_url, *(m.url for m in reconciled or [])} - known:
                _require_torznab_url(url)

        if reconciled is not None:
            site.mirrors = [m.model_dump() for m in reconciled]
            site.available_urls = derive_available_urls(reconciled)

        site.config_revision = (site.config_revision or 1) + 1
        await self.db.commit()
        await self.db.refresh(site)
        invalidate_native_indexer()
        return IndexerSiteRead.model_validate(site)

    async def delete_site(self, site_id: IndexerSiteId) -> None:
        site = await self.db.get(IndexerSite, site_id)
        if not site:
            msg = f"Indexer site {site_id} not found"
            raise ValueError(msg)
        await self.db.delete(site)
        await self.db.commit()
        invalidate_native_indexer()
