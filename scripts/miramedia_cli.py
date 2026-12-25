#!/usr/bin/env python3
"""Small command-line client for a MiraMedia server.

One file, Python 3.11 or later, no other packages. It uses the HTTP API with a
personal API token. See web/content/docs/advanced-features/command-line.mdx.

The token never comes from an argument, because other users of the computer can
read the arguments of a process.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from typing import Any, NoReturn

EXIT_OK, EXIT_USAGE, EXIT_AUTH, EXIT_API = 0, 2, 3, 4
SERVICE, ACCOUNT = "miramedia", "api-token"
# An indexer search can use the full time limit of the server (300 seconds).
SEARCH_TIMEOUT, TIMEOUT = 330, 30
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class CliError(Exception):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could send the token to another server."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


def _keychain_commands() -> tuple[list[str], list[str]]:
    """The commands that read and store the token in the keychain of the system."""
    if sys.platform == "darwin":
        entry = ["-s", SERVICE, "-a", ACCOUNT]
        # "-w" as the last word makes the tool ask for the value.
        return (
            ["security", "find-generic-password", *entry, "-w"],
            ["security", "add-generic-password", "-U", *entry, "-w"],
        )
    attributes = ["service", SERVICE, "account", ACCOUNT]
    return (
        ["secret-tool", "lookup", *attributes],
        ["secret-tool", "store", "--label=MiraMedia API token", *attributes],
    )


def read_token(token_fd: int | None) -> str | None:
    if token_fd is not None:
        try:
            with os.fdopen(token_fd, encoding="utf-8") as source:
                return source.read().strip()
        except (OSError, ValueError) as exc:
            msg = f"Cannot read the token from file descriptor {token_fd}."
            raise CliError(msg, EXIT_USAGE) from exc
    if token := os.environ.get("MIRAMEDIA_TOKEN", "").strip():
        return token
    command, _ = _keychain_commands()
    if shutil.which(command[0]) is None:
        return None
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 -- fixed command
    return result.stdout.strip() or None


def login() -> None:
    _, command = _keychain_commands()
    if shutil.which(command[0]) is None:
        msg = f"This needs the program {command[0]}. Use MIRAMEDIA_TOKEN or --token-fd."
        raise CliError(msg, EXIT_USAGE)
    print("Paste the API token when the system asks for the password.", file=sys.stderr)
    if subprocess.run(command, check=False).returncode != 0:  # noqa: S603 -- fixed command
        msg = "The token was not stored."
        raise CliError(msg, EXIT_API)
    print("Stored in the keychain.", file=sys.stderr)


class Client:
    def __init__(self, url: str, token: str | None) -> None:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            msg = "The address must start with http:// or https://."
            raise CliError(msg, EXIT_USAGE)
        if token and parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
            print("Warning: http sends the token without encryption.", file=sys.stderr)
        self._base = url.rstrip("/") + "/api/v1"
        self._token = token
        self._opener = urllib.request.build_opener(_NoRedirect)

    def call(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        timeout: float = TIMEOUT,
    ) -> Any:  # noqa: ANN401 -- JSON
        url = self._base + path
        if query := {k: v for k, v in (query or {}).items() if v is not None}:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Accept": "application/json", "User-Agent": "miramedia-cli"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data, headers, method=method)  # noqa: S310 -- http(s) only
        try:
            with self._opener.open(request, timeout=timeout) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            raise _http_error(exc) from exc
        except (OSError, ValueError) as exc:
            reason = getattr(exc, "reason", None) or exc
            msg = f"No valid answer from {self._base}: {reason}"
            raise CliError(msg, EXIT_API) from exc


def _http_error(exc: urllib.error.HTTPError) -> CliError:
    if 300 <= exc.code < 400:
        msg = "The server sent a redirect. Use the final address of the server."
        return CliError(msg, EXIT_API)
    try:
        detail = json.loads(exc.read()).get("detail")
    except (OSError, ValueError, AttributeError):
        detail = None
    if exc.code == 401:
        return CliError("The token is missing, wrong, or expired.", EXIT_AUTH)
    text = detail if isinstance(detail, str) else json.dumps(detail or exc.reason)
    code = EXIT_AUTH if exc.code == 403 else EXIT_API
    return CliError(f"The server refused the request ({exc.code}): {text}", code)


def _plain(value: object) -> str:
    """Text without control characters: a release name must not change the terminal."""
    return "".join(c for c in str(value) if c.isprintable())


def _print_rows(rows: Iterable[tuple[object, ...]]) -> None:
    for row in rows:
        print("\t".join("" if value is None else _plain(value) for value in row))


def _health(client: Client, args: argparse.Namespace) -> Any:  # noqa: ANN401 -- JSON
    result = client.call("GET", "/health/details" if args.details else "/health")
    if not args.json:
        _print_rows(
            (key, json.dumps(value) if isinstance(value, dict | list) else value)
            for key, value in result.items()
        )
    return result


def _search(client: Client, args: argparse.Namespace) -> Any:  # noqa: ANN401 -- JSON
    query = {"q": args.query, "limit": args.limit}
    result = [
        {"type": kind, **title}
        for kind in ("movie", "show")
        for title in client.call("GET", f"/{kind}s", query=query)
    ]
    if not args.json:
        _print_rows((t["type"], t["id"], t["name"], t.get("year")) for t in result)
    return result


def _releases(client: Client, args: argparse.Namespace) -> Any:  # noqa: ANN401 -- JSON
    result = client.call(
        "GET",
        "/torrents/search",
        query={
            "media_type": args.type,
            "media_id": args.media_id,
            "season_number": args.season,
            "episode_number": args.episode,
        },
        timeout=SEARCH_TIMEOUT,
    )
    if not args.json:
        _print_rows(
            (r["id"], r["score"], r["seeders"], r["size"], r["indexer"], r["title"])
            for r in result
        )
    return result


def _download(client: Client, args: argparse.Namespace) -> Any:  # noqa: ANN401 -- JSON
    body = {
        "media_type": args.type,
        "media_id": args.media_id,
        "indexer_result_id": args.release_id,
    }
    result = client.call(
        "POST", "/torrents/download", body=body, timeout=SEARCH_TIMEOUT
    )
    if not args.json:
        _print_rows([(result["id"], result["title"])])
    return result


def _scan(client: Client, args: argparse.Namespace) -> Any:  # noqa: ANN401 -- JSON
    result = client.call("POST", "/imports/scan")
    if not args.json:
        _print_rows([(result["state"], result.get("detail"))])
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="miramedia", description=__doc__)
    parser.add_argument(
        "--url",
        default=os.environ.get("MIRAMEDIA_URL", "http://localhost:8000"),
        help="address of the server; default: MIRAMEDIA_URL or http://localhost:8000",
    )
    parser.add_argument(
        "--token-fd",
        type=int,
        help="read the token from this file descriptor; the default is "
        "MIRAMEDIA_TOKEN, then the keychain of the system",
    )
    parser.add_argument("--json", action="store_true", help="print the JSON answer")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("login", help="store the token in the keychain of the system")
    health = commands.add_parser("health", help="show the state of the server")
    health.add_argument("--details", action="store_true", help="needs ops:read")
    health.set_defaults(run=_health)
    search = commands.add_parser(
        "search", help="find titles in the library (needs library:read)"
    )
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=20)
    search.set_defaults(run=_search)

    releases = commands.add_parser(
        "releases", help="search the indexers for a title (needs downloads:write)"
    )
    download = commands.add_parser(
        "download", help="download a release (needs downloads:write)"
    )
    for command in (releases, download):
        command.add_argument("type", choices=["movie", "show"])
        command.add_argument("media_id", help="ID from the command search")
    releases.add_argument("--season", type=int)
    releases.add_argument("--episode", type=int)
    releases.set_defaults(run=_releases)
    download.add_argument("release_id", help="ID from the command releases")
    download.set_defaults(run=_download)

    scan = commands.add_parser(
        "scan", help="scan the library for new files (needs downloads:write)"
    )
    scan.set_defaults(run=_scan)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "login":
            login()
            return EXIT_OK
        result = args.run(Client(args.url, read_token(args.token_fd)), args)
        if args.json:
            print(json.dumps(result, indent=2))
    except CliError as exc:
        print(_plain(exc), file=sys.stderr)
        return exc.code
    return EXIT_OK


def run() -> NoReturn:
    sys.exit(main())


if __name__ == "__main__":
    run()
