"""Stale local evidence is reclassified under a fenced, expiring claim."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.indexers.catalog_reprocess import (
    Claim,
    claim_statement,
    finish_statement,
    process_claims,
)
from miramedia.torrents.release_evidence import RULE_VERSION, PayloadEvidence

NOW = datetime(2026, 12, 26, tzinfo=UTC)


class ClockLedger:
    def __init__(self, count: int = 1) -> None:
        self.rows = {UUID(int=i + 1): 0 for i in range(count)}
        self.leases: dict[UUID, tuple[str, int, datetime]] = {}
        self.versions: dict[UUID, int] = {}
        self.now = NOW

    def claim(self, owner: str) -> list[Claim]:
        batch = []
        for key in list(self.rows):
            if self.versions.get(key) == RULE_VERSION:
                continue
            if key in self.leases and self.leases[key][2] > self.now:
                continue
            self.rows[key] += 1
            self.leases[key] = (owner, self.rows[key], self.now + timedelta(seconds=10))
            batch.append(Claim(key, owner, self.rows[key], None))
        return batch

    async def finish(self, item: Claim, evidence: PayloadEvidence) -> bool:
        if item.id not in self.rows:
            return False
        owner, revision, until = self.leases[item.id]
        if owner != item.owner or revision != item.revision or until <= self.now:
            return False
        assert not evidence.known
        self.versions[item.id] = evidence.rules_version
        del self.leases[item.id]
        return True


@pytest.mark.anyio
async def test_expiry_fences_completion_before_sweep_and_after_reclaim() -> None:
    db = ClockLedger()
    a = db.claim("A")
    db.now += timedelta(seconds=10)
    assert await process_claims(a, db.finish) == 0
    b = db.claim("B")
    assert b[0].revision > a[0].revision
    assert await process_claims(a, db.finish) == 0
    assert await process_claims(b, db.finish) == 1
    assert await process_claims(db.claim("B"), db.finish) == 0


@pytest.mark.anyio
async def test_crash_after_row_37_discards_uncommitted_progress_and_handles_deletion() -> (
    None
):
    db = ClockLedger(100)
    items = db.claim("A")

    async def fail(item: Claim, evidence: PayloadEvidence) -> bool:
        if item is items[37]:
            raise RuntimeError
        return await db.finish(item, evidence)

    with pytest.raises(RuntimeError):
        await process_claims(items, fail)
    db.versions.clear()
    db.now += timedelta(seconds=10)
    batch = db.claim("B")
    del db.rows[batch[40].id]
    assert await process_claims(batch, db.finish) == 99
    assert await process_claims(db.claim("C"), db.finish) == 0
    assert len(db.versions) == 99


def test_claim_and_result_use_database_clock_revision_and_stable_keyset() -> None:
    item = Claim(uuid4(), "A", 3, None)
    claim = claim_statement(item.owner, NOW, after=(NOW, item.id))
    finish = finish_statement(item, None)
    sql = str(
        claim.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    done = str(
        finish.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "LIMIT 100" in sql
    assert "ORDER BY release_observation.last_seen, release_observation.id" in sql
    assert "OFFSET" not in sql
    assert "rules_version <" in sql
    assert "lease_until > clock_timestamp()" in done
    assert "revision = 3" in done
    assert "lease_owner = 'A'" in done
    assert "last_seen=" not in done


class BudgetSession:
    """A small catalog transaction that can pause intake between claim and completion."""

    def __init__(
        self, *, size: int = 0, pause_at: int | None = None, ambiguous: bool = False
    ):
        from types import SimpleNamespace

        self.size = size
        self.locks = 0
        self.pause_at = pause_at
        self.budget = SimpleNamespace(paused=False)
        self.row = SimpleNamespace(
            id=uuid4(),
            revision=1,
            evidence_stage=None,
            name="Sintel",
            year=2010,
            ambiguous=False,
            payload_evidence=None,
        )
        self.ambiguous = ambiguous
        self.claims = 0
        self.writes: list[dict] = []

    def begin(self):
        from contextlib import nullcontext

        return nullcontext(self)

    async def commit(self):
        pass

    async def close(self):
        pass

    async def flush(self):
        pass

    async def scalar(self, stmt):
        sql = str(stmt.compile(dialect=postgresql.dialect()))
        if sql.startswith("SELECT EXISTS"):
            return self.ambiguous
        if "release_catalog_budget.paused" in sql:
            return self.budget.paused
        if sql.startswith("UPDATE release_observation"):
            await self.execute(stmt)
            return self.row.id
        raise AssertionError(sql)

    async def execute(self, stmt):
        from types import SimpleNamespace

        compiled = stmt.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        if "FROM release_catalog_budget" in sql:
            assert "FOR UPDATE" in sql
            self.locks += 1
            if self.pause_at == self.locks:
                self.budget.paused = True
            return SimpleNamespace(scalar_one=lambda: self.budget)
        if "pg_total_relation_size" in sql:
            return SimpleNamespace(one=lambda: (1, self.size))
        if sql.startswith("WITH pending"):
            assert self.locks
            assert not self.budget.paused
            self.claims += 1
            return [self.row]
        if sql.startswith("SELECT release_observation"):
            return SimpleNamespace(first=lambda: self.row)
        assert sql.startswith("UPDATE release_observation")
        assert self.locks
        assert not self.budget.paused
        assert "last_seen=" not in sql
        assert "last_seen >= clock_timestamp()" in sql
        if "evidence_at=" in sql:
            assert "indexer_site.api_key =" in sql
            assert "indexer_site.enabled IS true" in sql
            assert "movie.skipped IS false" in sql
        self.writes.append(compiled.params["payload_evidence"])
        return None


@pytest.mark.anyio
async def test_paused_budget_blocks_evidence_and_reclassification_at_each_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from typing import cast

    from sqlalchemy.ext.asyncio import AsyncSession

    from miramedia.indexers import catalog
    from miramedia.indexers.catalog_reprocess import reprocess_batch
    from miramedia.torrents.evidence_store import _store

    monkeypatch.setattr(catalog, "enabled", lambda: True)
    source = (uuid4(), "movie", uuid4())
    for db in [BudgetSession(pause_at=1), BudgetSession(size=catalog.MAX_BYTES)]:
        await _store(cast(AsyncSession, db), source, "a" * 40, None, "preflight", False)
        assert db.budget.paused
        assert await reprocess_batch(cast(AsyncSession, db)) == 0
        assert not db.claims
        assert not db.writes
    between = BudgetSession(pause_at=2)
    assert await reprocess_batch(cast(AsyncSession, between)) == 0
    assert between.claims == 1
    assert not between.writes
    allowed = BudgetSession()
    assert await reprocess_batch(cast(AsyncSession, allowed)) == 1
    assert allowed.writes[0]["known"] is False


@pytest.mark.anyio
async def test_recheck_binding_and_name_budget_after_the_manifest_is_summarized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path
    from typing import cast

    from sqlalchemy.ext.asyncio import AsyncSession

    from miramedia.indexers import catalog
    from miramedia.torrents.evidence_store import _store
    from miramedia.torrents.inspection import TorrentFile

    monkeypatch.setattr(catalog, "enabled", lambda: True)

    async def allow_names(_db):
        return True

    monkeypatch.setattr(catalog, "file_indexing_enabled", allow_names)
    files = [TorrentFile(Path("Sintel.2010.mkv"), 500_000_000)]
    source = (uuid4(), "movie", uuid4())
    for db in [
        BudgetSession(),
        BudgetSession(ambiguous=True),
        BudgetSession(size=catalog.MAX_BYTES * 9 // 10),
    ]:
        await _store(cast(AsyncSession, db), source, "a" * 40, files, "metadata", False)
        assert len(db.writes) == 1
        data = db.writes[0]
        assert data["binding_conflict"] is db.ambiguous
        assert data["video_basenames"] == (
            [] if db.ambiguous or db.size else ["sintel.2010.mkv"]
        )
