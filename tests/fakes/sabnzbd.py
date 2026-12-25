"""Read what the SABnzbd client sends."""

from urllib.parse import parse_qsl

import httpx2


def form(request: httpx2.Request) -> dict[str, str]:
    """The parameters. The URL must stay free of the key."""
    assert request.method == "POST"
    assert not request.url.query
    return dict(parse_qsl(request.content.decode(), keep_blank_values=True))
