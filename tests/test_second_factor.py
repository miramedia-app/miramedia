"""Time-based codes against the test values of RFC 6238, appendix B."""

import base64
from urllib.parse import parse_qs, urlsplit

import pytest

from miramedia.auth.second_factor import matching_step, setup_uri, totp

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


@pytest.mark.parametrize(
    ("now", "code"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_codes_are_the_codes_of_the_standard(now: int, code: str) -> None:
    assert totp(RFC_SECRET, now // 30) == code


def test_a_code_works_one_step_early_or_late_but_not_two() -> None:
    now = 1111111109
    code = totp(RFC_SECRET, now // 30)
    assert matching_step(RFC_SECRET, code, now + 30) == now // 30
    assert matching_step(RFC_SECRET, code, now - 30) == now // 30
    assert matching_step(RFC_SECRET, code, now + 60) is None
    assert matching_step(RFC_SECRET, "", now) is None


def test_the_setup_address_keeps_special_characters_of_the_email() -> None:
    uri = urlsplit(setup_uri(RFC_SECRET, "a+b&c=d@example.com"))
    assert (uri.scheme, uri.netloc) == ("otpauth", "totp")
    assert uri.path == "/MiraMedia%3Aa%2Bb%26c%3Dd%40example.com"
    assert parse_qs(uri.query)["secret"] == [RFC_SECRET]
