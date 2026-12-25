import pytest

from miramedia.encode.config import EncodeConfig
from miramedia.encode.policy import file_matches_policy, normalize_container
from miramedia.torrents.mediainfo import MediaFileInfo


def test_default_policy_matches_only_target_profile() -> None:
    cfg = EncodeConfig()
    assert file_matches_policy(
        MediaFileInfo(
            video_codec="AVC", audio_codec="AAC", container="MPEG-4", height=1080
        ),
        cfg,
    ) == (True, "")
    assert (
        file_matches_policy(
            MediaFileInfo(
                video_codec="HEVC", audio_codec="AAC", container="Matroska", height=1080
            ),
            cfg,
        )[0]
        is False
    )


def test_policy_skips_hdr_and_checks_height() -> None:
    cfg = EncodeConfig()
    assert (
        file_matches_policy(
            MediaFileInfo(
                video_codec="h264",
                audio_codec="aac",
                container="mp4",
                height=1080,
                hdr=True,
            ),
            cfg,
        )[1]
        == "hdr"
    )
    cfg = EncodeConfig(max_height=1080)
    assert (
        file_matches_policy(
            MediaFileInfo(
                video_codec="h264", audio_codec="aac", container="mp4", height=2160
            ),
            cfg,
        )[1]
        == "height"
    )
    assert (
        file_matches_policy(
            MediaFileInfo(video_codec="h264", audio_codec="aac", container="mp4"),
            cfg,
        )[1]
        == "height"
    )


@pytest.mark.parametrize(
    ("target", "cfg_options", "reason"),
    [
        (
            MediaFileInfo(
                video_codec="hevc",
                audio_codec="aac",
                container="matroska",
                height=1080,
                hdr=True,
            ),
            {},
            "codec",
        ),
        (
            MediaFileInfo(
                video_codec="h264",
                audio_codec="dts",
                container="mp4",
                height=1080,
                hdr=True,
            ),
            {},
            "audio",
        ),
        (
            MediaFileInfo(
                video_codec="h264",
                audio_codec="aac",
                container="matroska",
                height=1080,
                hdr=True,
            ),
            {},
            "container",
        ),
        (
            MediaFileInfo(
                video_codec="h264",
                audio_codec="aac",
                container="mp4",
                height=2160,
                hdr=True,
            ),
            {"max_height": 1080},
            "height",
        ),
    ],
)
def test_hdr_is_protected_before_profile_mismatch(
    target: MediaFileInfo, cfg_options: dict, reason: str
) -> None:
    protected = EncodeConfig(**cfg_options)
    allowed = EncodeConfig(reencode_hdr=True, **cfg_options)

    assert file_matches_policy(target, protected) == (False, "hdr")
    assert file_matches_policy(target, allowed) == (False, reason)


def test_copy_audio_and_keep_container_do_not_require_matches() -> None:
    cfg = EncodeConfig(target_audio_codec="copy", target_container="keep")
    assert file_matches_policy(
        MediaFileInfo(
            video_codec="h264", audio_codec="DTS", container="Matroska", height=1080
        ),
        cfg,
    ) == (True, "")
    assert normalize_container(" MPEG-4 ") == "mp4"


def test_a_file_without_audio_matches_the_audio_target() -> None:
    info = MediaFileInfo(video_codec="h264", container="mp4", height=1080)
    assert file_matches_policy(info, EncodeConfig()) == (True, "")
