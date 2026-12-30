"""Synthetic payloads only. File names in a manifest are never paths to open."""

from pathlib import Path

import pytest

from miramedia.torrents.inspection import TorrentFile
from miramedia.torrents.release_evidence import (
    RULE_VERSION,
    reclassify,
    summarize,
    with_public_names,
)

VIDEO = 800_000_000


@pytest.mark.parametrize(
    ("program", "clip"),
    [
        ("Setup.exe", "sample.mp4"),
        ("Film.mkv.scr", "README.mkv"),
        ("Launch.MSI", "Episode.avi"),
    ],
)
def test_three_programs_with_decoys(program: str, clip: str) -> None:
    evidence = summarize(
        [
            TorrentFile(Path(program), 1_500_000_000),
            TorrentFile(Path(clip), 900_000),
        ]
    )
    assert evidence.known
    assert evidence.count == 2
    assert evidence.suspicious_count == 1
    assert not evidence.meaningful_video
    assert evidence.category == "executable"
    assert evidence.video_bytes == 900_000
    assert evidence.total_bytes == 1_500_900_000
    assert "no_meaningful_video" in evidence.reason_codes
    assert evidence.rules_version == RULE_VERSION


def test_archive_without_video_is_distinct() -> None:
    evidence = summarize([TorrentFile(Path("Demo.rar"), VIDEO)])
    assert evidence.category == "archive"
    assert evidence.suspicious_count == 0
    assert not evidence.meaningful_video


def test_movie_with_sample_and_side_program_keeps_screening_policy() -> None:
    evidence = summarize(
        [
            TorrentFile(Path("Sintel.2010.mkv"), VIDEO),
            TorrentFile(Path("sample.mp4"), 100_000),
            TorrentFile(Path("player.exe"), 10_000),
        ]
    )
    assert evidence.category == "movie"
    assert evidence.meaningful_video
    assert "suspicious_side_file" in evidence.reason_codes
    assert not evidence.video_basenames
    assert "Sintel" not in evidence.model_dump_json()


def test_episode_pack_and_conflicting_years() -> None:
    pack = summarize(
        [TorrentFile(Path(f"Demo.S01E{i:02d}.mkv"), VIDEO) for i in range(1, 4)]
    )
    assert pack.category == "episode_pack"
    remakes = summarize(
        [TorrentFile(Path(f"Demo.{year}.mkv"), VIDEO) for year in (1980, 2020)]
    )
    assert "conflicting_years" in remakes.reason_codes
    assert remakes.review


def test_disguised_file_requires_a_trusted_disk_verdict(tmp_path: Path) -> None:
    file = tmp_path / "Sintel.2010.mkv"
    file.write_bytes(b"\x7fELF")
    files = [TorrentFile(file, VIDEO)]
    assert summarize(files).meaningful_video
    assert not summarize(files, disguised=True).meaningful_video
    assert "disguised_file" in summarize(files, disguised=True).reason_codes


def test_unknown_and_old_missing_evidence_never_become_positive() -> None:
    for evidence in (
        summarize(None),
        summarize([]),
        reclassify(None),
        reclassify({"meaningful_video": True}),
    ):
        assert not evidence.known
        assert not evidence.meaningful_video
        assert evidence.confidence == "unknown"
    good = summarize([TorrentFile(Path("Sintel.2010.mkv"), VIDEO)])
    data = good.model_dump(mode="json")
    data.update(category="archive", rules_version=0)
    assert reclassify(data) == good


def test_name_enrichment_is_bounded_and_refuses_conflicts_and_secrets() -> None:
    files = [
        TorrentFile(Path(f"Folder/Sintel.2010.1080p.{i}.mkv"), VIDEO) for i in range(22)
    ]
    unsafe = [
        TorrentFile(Path(name), VIDEO)
        for name in (
            "../Sintel.2010.mkv",
            "https://example.invalid/Sintel.2010.mkv",
            "Sintel.2010.apiKey=secret.mkv",
            "Sintel.2010.\u202e.mkv",
            "Sintel.2010." + "a" * 160 + ".mkv",
        )
    ]
    for extra in unsafe:
        rows = [files[0], extra]
        record = with_public_names(
            summarize(rows),
            rows,
            name="Sintel",
            year=2010,
            media_type="movie",
            retain=True,
        )
        assert all(
            "secret" not in s and "/" not in s and "\u202e" not in s
            for s in record.video_basenames
        )
        assert len(record.video_basenames) <= 1
    record = with_public_names(
        summarize(files), files, name="Sintel", year=2010, media_type="movie"
    )
    assert record.video_basenames == []
    record = with_public_names(
        summarize(files),
        files,
        name="Sintel",
        year=2010,
        media_type="movie",
        retain=True,
    )
    assert len(record.video_basenames) == 20
    assert all("folder" not in s and len(s) <= 128 for s in record.video_basenames)
    for name, year in (("Different", 2010), ("Sintel", 2020)):
        review = with_public_names(
            summarize(files), files, name=name, year=year, media_type="movie"
        )
        assert review.review
        assert not review.video_basenames


def test_syndication_does_not_assign_failure_to_every_observer() -> None:
    from miramedia.torrents.evidence_store import SourceFact, summarize_sources

    selected = SourceFact("a" * 40, "First", blocked=True, selected=True, rejected=True)
    report = summarize_sources(
        [
            selected,
            selected,
            SourceFact(
                "a" * 40, "Second", blocked=True, selected=False, rejected=False
            ),
            SourceFact("b" * 40, "First", blocked=False, selected=True, rejected=False),
        ]
    )
    assert report.window_days == 7
    assert report.blocks[0].observed_on == ["First", "Second"]
    assert report.blocks[0].selected_from == ["First"]
    assert [(row.source, row.failures, row.selected) for row in report.sources] == [
        ("First", 1, 2)
    ]


def test_candidate_evidence_excludes_paths_and_hashes() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from miramedia.indexers.scoring_observer import GateStage, ScoringDecisionObserver
    from miramedia.torrents.evidence_store import evidence_summary

    observer = ScoringDecisionObserver()
    observer.bind(1, [("Demo.2010", "First")])
    observer.record_identity(0, id_matched=True, site_id=uuid4(), info_hash="b" * 40)
    observer.record_gate(0, stage=GateStage.relevance, final_score=0)
    row = observer.report().candidates[0]
    data = summarize([TorrentFile(Path("Demo.rar"), VIDEO)]).model_dump(mode="json")
    data["video_basenames"] = ["private.mkv"]
    row.evidence = evidence_summary(
        "metadata", datetime.now(UTC), data, block_reason="no_video_files"
    )
    assert row.match_basis == "id"
    assert row.evidence.rejection == "archive_without_video"
    assert "private" not in row.model_dump_json()
    assert "b" * 40 not in row.model_dump_json()
    manual = evidence_summary(
        "metadata", datetime.now(UTC), data, block_reason="user_blocked"
    )
    assert manual.rejection == "blocked"
