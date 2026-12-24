# ruff: noqa: INP001  (a standalone script, not a package)
"""Check specs/ against the repository. Read-only.

Usage (from the repository root):
    python3 specs/check_specs.py                 # check all specs, coverage included
    python3 specs/check_specs.py specs/x.md ...  # check only these files (no coverage)
    python3 specs/check_specs.py --inventory     # print what coverage expects
    python3 specs/check_specs.py --routes shows  # print OpenAPI paths for one prefix

Exit code 1 when an ERROR exists.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "specs"

EXPECTED_FILES = [
    "README.md",
    "product.md",
    "roadmap.md",
    "architecture.md",
    "data-model.md",
    "background-jobs.md",
    "api.md",
    "configuration.md",
    "security.md",
    "frontend.md",
    "quality-and-release.md",
    "domains/library.md",
    "domains/metadata.md",
    "domains/indexers.md",
    "domains/downloads.md",
    "domains/feeds.md",
    "domains/imports.md",
    "domains/streaming-and-playback.md",
    "domains/subtitles.md",
    "domains/encode.md",
    "domains/prune.md",
    "domains/watchlists.md",
    "domains/requests.md",
    "domains/viewing-sync.md",
    "domains/notifications-and-events.md",
    "domains/auth.md",
    "domains/system.md",
]

DOMAIN_HEADINGS = [
    "Purpose",
    "Scope and ownership",
    "Concepts",
    "Data model",
    "Behavior",
    "API",
    "Background tasks",
    "Configuration",
    "User interface",
    "Failure handling and invariants",
    "Security",
    "Tests",
    "Known gaps",
    "Future direction",
]

ROOT_FILES = [
    "Dockerfile",
    "docker-compose.yaml",
    "docker-compose.dev.yaml",
    "docker-compose.synology.yaml",
    "config.example.toml",
    "Makefile",
    "pyproject.toml",
    "alembic.ini",
    ".env.example",
]

PATH_PREFIXES = (
    "miramedia/",
    "web/",
    "tests/",
    "alembic/",
    "scripts/",
    ".github/",
    "specs/",
)
LOCAL_ONLY_PREFIXES = ("plans/", ".ai/", "docs/superpowers/", "evidence/")

BANNED = [
    "etc.",
    "simply",
    "seamless",
    "robust",
    "leverage",
    "utilize",
    "crucial",
    "comprehensive",
    "delve",
    "pivotal",
    "showcase",
]


def out(text: str) -> None:
    sys.stdout.write(text + "\n")


def inventory() -> dict[str, list[str]]:
    inv: dict[str, list[str]] = {}
    pkg = ROOT / "miramedia"
    inv["modules"] = sorted(
        f"miramedia/{p.name}/"
        for p in pkg.iterdir()
        if p.is_dir() and p.name != "__pycache__" and any(p.glob("*.py"))
    )
    inv["top_level_files"] = sorted(
        f"miramedia/{p.name}" for p in pkg.glob("*.py") if p.name != "__init__.py"
    )
    tables: set[str] = set()
    for py in pkg.rglob("*.py"):
        tables.update(
            re.findall(r'__tablename__\s*=\s*"(\w+)"', py.read_text(encoding="utf-8"))
        )
    inv["tables"] = sorted(tables)
    api = json.loads((ROOT / "web/public/openapi.json").read_text(encoding="utf-8"))
    inv["routes"] = sorted(api["paths"])
    inv["tasks"] = sorted(
        set(
            re.findall(
                r"^async def (\w+_task)\(",
                (pkg / "scheduler.py").read_text(encoding="utf-8"),
                flags=re.MULTILINE,
            )
        )
    )
    sections: list[str] = []
    for line in (ROOT / "config.example.toml").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\[+([\w.]+)\]+", line)
        if m and m.group(1) not in sections:
            sections.append(m.group(1))
    inv["config_sections"] = sections
    web_routes = []
    for page in sorted((ROOT / "web/src/app").rglob("page.tsx")):
        rel = page.relative_to(ROOT / "web/src/app").parent.as_posix()
        parts = [p for p in rel.split("/") if p and p != "." and not p.startswith("(")]
        web_routes.append("/" + "/".join(parts))
    inv["web_routes"] = sorted(set(web_routes))
    inv["workflows"] = sorted(
        f".github/workflows/{p.name}"
        for p in (ROOT / ".github/workflows").glob("*.yml")
    )
    inv["root_files"] = [f for f in ROOT_FILES if (ROOT / f).exists()]
    return inv


def is_covered(kind: str, item: str, text: str) -> bool:
    if kind == "config_sections":
        if f"[{item}]" in text:
            return True
        return "." in item and item in text
    if kind == "modules":
        return item in text or item.rstrip("/") + "`" in text
    if kind == "web_routes":
        if item == "/":
            return "`/`" in text
        return item in text
    if kind == "routes":
        return re.search(re.escape(item) + r"(?![\w/{])", text) is not None
    return item in text


def spec_files(args: list[str]) -> list[Path]:
    if args:
        return [(ROOT / a).resolve() for a in args]
    return sorted(SPECS.rglob("*.md"))


def strip_code_blocks(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def check_file(path: Path, errors: list[str], warnings: list[str], ids: dict) -> None:
    rel = path.relative_to(ROOT).as_posix()
    if not path.exists():
        errors.append(f"{rel}: file does not exist")
        return
    raw = path.read_text(encoding="utf-8")
    text = strip_code_blocks(raw)

    for span in set(re.findall(r"`([^`\n]+)`", text)):
        cand = span.strip()
        cand = re.split(r"(::|#| \()", cand)[0].strip()
        if re.search(r"[*<>{}…$ ]", cand) or cand.startswith("/"):
            continue
        cand = re.sub(r":\d+(-\d+)?$", "", cand)
        if cand.startswith(LOCAL_ONLY_PREFIXES):
            errors.append(
                f"{rel}: local-only path in backticks (Git ignores it): {cand}"
            )
            continue
        if cand.startswith(PATH_PREFIXES) or cand in ROOT_FILES:
            if not (ROOT / cand).exists():
                errors.append(f"{rel}: cited path does not exist: {cand}")

    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"^(https?:|mailto:|#)", target):
            continue
        file_part = target.split("#")[0]
        if file_part and not (path.parent / file_part).resolve().exists():
            errors.append(f"{rel}: broken link: {target}")

    for line in text.splitlines():
        m = re.match(r"^\|\s*\**((?:REQ|FUT)-[A-Z]+-\d+)\**\s*\|", line)
        if m:
            ids[m.group(1)].append(rel)

    h1 = re.findall(r"^# .+$", text, flags=re.MULTILINE)
    if len(h1) != 1:
        errors.append(f"{rel}: expected one '#' heading, found {len(h1)}")

    if "/domains/" in "/" + rel:
        headings = re.findall(r"^## (.+?)\s*$", text, flags=re.MULTILINE)
        missing = [h for h in DOMAIN_HEADINGS if h not in headings]
        if missing:
            errors.append(f"{rel}: missing sections: {', '.join(missing)}")
    elif path.name != "README.md":
        errors.extend(
            f"{rel}: missing section: {h}"
            for h in ("Known gaps", "Future direction")
            if not re.search(rf"^## {h}\s*$", text, flags=re.MULTILINE)
        )

    if path.name != "README.md" and not re.search(
        r"^\|\s*\**(REQ|FUT)-", text, flags=re.MULTILINE
    ):
        warnings.append(f"{rel}: no REQ or FUT table rows")

    for n, line in enumerate(raw.splitlines(), 1):
        if "\u2014" in line or "\u2013" in line:
            warnings.append(f"{rel}:{n}: dash character")
        low = line.lower()
        warnings.extend(
            f"{rel}:{n}: banned word '{word}'"
            for word in BANNED
            if re.search(r"(?<![\w`])" + re.escape(word) + r"(?![\w`])", low)
        )


def main() -> int:
    args = sys.argv[1:]
    inv = inventory()

    if args and args[0] == "--inventory":
        for kind, items in inv.items():
            out(f"## {kind} ({len(items)})")
            for item in items:
                out(item)
        return 0

    if args and args[0] == "--routes":
        api = json.loads((ROOT / "web/public/openapi.json").read_text(encoding="utf-8"))
        want = args[1] if len(args) > 1 else ""
        for p in sorted(api["paths"]):
            if want and f"/{want}" not in p:
                continue
            methods = [
                m.upper()
                for m in api["paths"][p]
                if m in ("get", "post", "put", "patch", "delete")
            ]
            for m in methods:
                op = api["paths"][p][m.lower()]
                out(f"{m:6} {p}  # {op.get('summary', '')}")
        return 0

    errors: list[str] = []
    warnings: list[str] = []
    ids: dict[str, list[str]] = defaultdict(list)
    files = spec_files(args)
    for f in files:
        check_file(f, errors, warnings, ids)

    for rid, where in sorted(ids.items()):
        if len(where) > 1:
            errors.append(f"duplicate ID {rid}: {', '.join(where)}")

    full_run = not args
    if full_run:
        errors.extend(
            f"specs/{name}: expected file is missing"
            for name in EXPECTED_FILES
            if not (SPECS / name).exists()
        )
        corpus = "\n".join(f.read_text(encoding="utf-8") for f in files if f.exists())
        total = covered = 0
        for kind, items in inv.items():
            miss = [i for i in items if not is_covered(kind, i, corpus)]
            total += len(items)
            covered += len(items) - len(miss)
            out(f"coverage {kind}: {len(items) - len(miss)}/{len(items)}")
            errors.extend(f"coverage: {kind} item not in any spec: {i}" for i in miss)
        out(f"coverage total: {covered}/{total}")

    req = sum(1 for i in ids if i.startswith("REQ-"))
    fut = sum(1 for i in ids if i.startswith("FUT-"))
    out(f"files checked: {len(files)}  REQ ids: {req}  FUT ids: {fut}")
    for w in warnings:
        out(f"WARN  {w}")
    for e in errors:
        out(f"ERROR {e}")
    out(f"{len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
