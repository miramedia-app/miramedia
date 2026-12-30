"""Replays cannot select arbitrary input, create files or contact a source."""

import json

import pytest

from scripts import indexer_replay as replay


def test_case_identity_is_bound_to_the_read_and_revision():
    expected = ("yts", "movie", 1)
    assert replay.compare_case(expected, expected) == "matched"
    for actual in [("yts", "latest", 1), ("yts", "movie", 2), ("eztv", "movie", 1)]:
        assert replay.compare_case(expected, actual) == "wrong_case"


@pytest.mark.parametrize(
    ("site", "case", "count"),
    [
        ("yts", "movie", 1),
        ("yts", "empty", 0),
        ("nyaa", "table", 1),
        ("therarbg", "movie", 1),
        ("internetarchive", "movie", 1),
        ("bitsearch", "movie", 1),
        ("animetosho", "tv", 3),
        ("bangumi", "tv", 2),
    ],
)
def test_cli_uses_production_adapters_with_no_network(site, case, count, capsys):
    assert replay.main(["--site", site, "--case", case]) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["actual_count"] == record["baseline_count"] == count
    assert record["network_operations"] == 0
    assert record["status"] == "matched"


def test_candidate_replay_rejects_new_id_even_when_counts_match(
    tmp_path, monkeypatch, capsys
):
    name = "therarbg-movie.json"
    data = (replay.ROOT / name).read_text().replace("a" * 40, "f" * 40)
    (tmp_path / name).write_text(data)
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    assert replay.main(["--site", "therarbg", "--case", "movie"]) == 1
    output = capsys.readouterr().out
    assert "f" * 40 not in output
    record = json.loads(output)
    assert record["baseline_count"] == record["actual_count"] == 1
    assert record["status"] == "mismatch"


def test_candidate_replay_rejects_untrusted_xml_origin_without_leaking_it(
    tmp_path, monkeypatch, capsys
):
    name = "animetosho-tv.json"
    data = (
        (replay.ROOT / name)
        .read_text()
        .replace("storage.animetosho.net", "secret.example")
    )
    (tmp_path / name).write_text(data)
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    assert replay.main(["--site", "animetosho", "--case", "tv"]) == 1
    output = capsys.readouterr().out
    assert "secret" not in output
    assert json.loads(output)["network_operations"] == 0


def test_candidate_replay_does_not_update_mirror_health(monkeypatch):
    from miramedia.indexers.sites import base

    def real_update(*_args):
        pytest.fail("Replay changed mirror health")

    monkeypatch.setattr(base.mirror_health, "record_success", real_update)
    monkeypatch.setattr(base.mirror_health, "record_failure", real_update)
    assert replay.main(["--site", "internetarchive", "--case", "movie"]) == 0


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("site", "nyaa"),
        ("operation", "latest"),
        ("format_version", 2),
        ("parser_revision", 77),
        ("category", "tv"),
        ("origin", "https://external.invalid/?secret"),
    ],
)
def test_forged_identity_or_unexpected_origin_stops(
    tmp_path, monkeypatch, capsys, key, value
):
    data = json.loads((replay.ROOT / "yts-movie.json").read_text())
    data[key] = value
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    (tmp_path / "yts-movie.json").write_text(json.dumps(data))
    assert replay.main(["--site", "yts", "--case", "movie"]) != 0
    assert "secret" not in capsys.readouterr().out


def test_replay_blocks_symlinks_and_traversal(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.write_text("{}")
    root = tmp_path / "root"
    root.mkdir()
    (root / "yts-movie.json").symlink_to(outside)
    monkeypatch.setattr(replay, "ROOT", root)
    for case in ("movie", "../outside"):
        assert replay.main(["--site", "yts", "--case", case]) != 0


def test_unique_repair_requires_adjacent_fields_and_consistent_type():
    rows = [{"hash": "a" * 40, "size_bytes": 2000, "token": "raw-secret"}] * 2
    proposal = replay.suggest_size(rows)
    assert proposal is not None
    assert "size_bytes" in proposal["suggestion"]
    assert "assert " in proposal["regression"]
    assert "secret" not in str(proposal)
    assert replay.suggest_size([*rows, {"size_bytes": 77}]) is None
    assert replay.suggest_size([dict(row, bytes=10) for row in rows]) is None
    assert replay.suggest_size([dict(row, size_bytes="2000") for row in rows]) is None


def test_html_rebuild_drops_hidden_content_links_and_instructions():
    page = """<table class="torrent-list" data-private="secret"><tbody>
        <tr onclick="secret()"><td>Film</td>
        <td><input type=hidden value="secret"><a href="https://external.invalid/q?key=secret">Raw</a></td>
        <td><img src="https://external.invalid/secret"></td><td>12 MB</td><td></td><td>3</td><td></td></tr>
        </tbody></table><script>secret()</script>"""
    clean = replay.synthetic_table(page)
    assert clean is not None
    for token in ("secret", "external", "script", "Raw", "input", "onclick", "img"):
        assert token not in clean
    assert replay.synthetic_table(page + page) is None
    assert "torrent-list" in clean


def test_unreviewed_revision_fails_even_when_rows_are_identical(monkeypatch, capsys):
    monkeypatch.setattr(replay, "PARSER_REVISION", 2)
    args = ["--site", "yts", "--case", "movie"]
    assert replay.main(args) != 0
    capsys.readouterr()
    assert replay.main([*args, "--compare-revision", "2"]) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["parser_revision"] == 2
    assert record["baseline_revision"] == 1


def test_replay_proposes_only_one_fabricated_size_regression(
    tmp_path, monkeypatch, capsys
):
    name = "yts-movie.json"
    data = json.loads((replay.ROOT / name).read_text())
    entry = data["body"]["data"]["movies"][0]["torrents"][0]
    entry["bytes"] = entry.pop("size_bytes")
    entry["secret"] = "never-reproduce"
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    (tmp_path / name).write_text(json.dumps(data))
    args = ["--site", "yts", "--case", "movie"]
    assert replay.main(args) == 1
    out = capsys.readouterr().out
    assert "never-reproduce" not in out
    assert "5000000000" not in out
    report = json.loads(out)
    assert report["actual_count"] == 0
    assert report["network_operations"] == 0
    assert "Review bytes" in report["suggestion"]
    assert "YtsSite" in report["regression"]
    assert "1024" in report["regression"]
    entry["filesize"] = 1024
    (tmp_path / name).write_text(json.dumps(data))
    assert replay.main(args) == 1
    assert "suggestion" not in json.loads(capsys.readouterr().out)
    assert list(tmp_path.iterdir()) == [tmp_path / name]


def test_replay_rejects_type_confusion_and_zero_revision(tmp_path, monkeypatch, capsys):
    name = "yts-movie.json"
    data = json.loads((replay.ROOT / name).read_text())
    args = ["--site", "yts", "--case", "movie"]
    assert replay.main([*args, "--compare-revision", "0"]) != 0
    capsys.readouterr()
    data["format_version"] = True
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    (tmp_path / name).write_text(json.dumps(data))
    assert replay.main(args) != 0
