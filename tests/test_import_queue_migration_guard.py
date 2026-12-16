"""Migrations that purge import_queue_item must also clear import_queue_bootstrap."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

_REPO = Path(__file__).resolve().parents[1]
_VERSIONS = _REPO / "alembic" / "versions"
_MARKER_REVISION = "f4a5b6c7d8e9"

_QUEUE_TABLE = "import_queue_item"
_BOOTSTRAP_TABLE = "import_queue_bootstrap"

_ORM_TABLE_NAMES = {
    "ImportQueueItem": _QUEUE_TABLE,
    "ImportQueueBootstrap": _BOOTSTRAP_TABLE,
}

_SQL_QUEUE_PURGE = re.compile(
    r"\b(?:delete\s+from|truncate(?:\s+table)?)\s+import_queue_item\b",
    re.IGNORECASE,
)
_SQL_BOOTSTRAP_CLEAR = re.compile(
    r"\b(?:delete\s+from|truncate(?:\s+table)?)\s+import_queue_bootstrap\b",
    re.IGNORECASE,
)


def _script_directory() -> ScriptDirectory:
    cfg = Config(str(_REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO / "alembic"))
    return ScriptDirectory.from_config(cfg)


def _revision_at_or_after_marker(revision_id: str) -> bool:
    script = _script_directory()
    rev = script.get_revision(revision_id)
    while rev is not None:
        if rev.revision == _MARKER_REVISION:
            return True
        down = rev.down_revision
        if down is None:
            return False
        if isinstance(down, tuple):
            return any(_revision_at_or_after_marker(d) for d in down)
        rev = script.get_revision(down)
    return False


def _const_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _call_dotted_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts: list[str] = []
        current: ast.AST = func
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if isinstance(current, ast.Name):
            parts.append(current.id)
            return ".".join(reversed(parts))
    return None


def _resolve_table_ref(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return _ORM_TABLE_NAMES.get(node.id)
    if isinstance(node, ast.Call):
        callee = _call_dotted_name(node)
        if callee in {"sa.table", "table"} and node.args:
            return _const_str(node.args[0])
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return _ORM_TABLE_NAMES.get(node.value.id)
    return None


def _sql_literals_from_execute(call: ast.Call) -> list[str]:
    literals: list[str] = []
    for arg in call.args:
        direct = _const_str(arg)
        if direct is not None:
            literals.append(direct)
            continue
        if isinstance(arg, ast.Call):
            callee = _call_dotted_name(arg)
            if callee in {"sa.text", "text"} and arg.args:
                nested = _const_str(arg.args[0])
                if nested is not None:
                    literals.append(nested)
    return literals


def _call_purges_queue(call: ast.Call) -> bool:
    name = _call_dotted_name(call) or ""
    if name == "op.drop_table" and call.args:
        return _const_str(call.args[0]) == _QUEUE_TABLE
    if name == "op.execute":
        return any(
            _SQL_QUEUE_PURGE.search(sql) for sql in _sql_literals_from_execute(call)
        )
    if name in {"delete", "sa.delete"} or name.endswith(".delete"):
        if not call.args:
            return False
        return _resolve_table_ref(call.args[0]) == _QUEUE_TABLE
    return False


def _call_clears_bootstrap(call: ast.Call) -> bool:
    name = _call_dotted_name(call) or ""
    if name == "op.drop_table" and call.args:
        return _const_str(call.args[0]) == _BOOTSTRAP_TABLE
    if name == "op.execute":
        return any(
            _SQL_BOOTSTRAP_CLEAR.search(sql) for sql in _sql_literals_from_execute(call)
        )
    if name in {"delete", "sa.delete"} or name.endswith(".delete"):
        if not call.args:
            return False
        return _resolve_table_ref(call.args[0]) == _BOOTSTRAP_TABLE
    return False


def _analyze_migration_function(func: ast.FunctionDef) -> tuple[bool, bool]:
    purges = False
    clears = False
    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        if _call_purges_queue(node):
            purges = True
        if _call_clears_bootstrap(node):
            clears = True
    return purges, clears


def _function_def(source: str, func_name: str) -> ast.FunctionDef:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            return node
    msg = f"{func_name} not found"
    raise AssertionError(msg)


def _migration_revision(path: Path) -> str:
    source = path.read_text(encoding="utf-8")
    match = re.search(
        r'^revision(?:\s*:\s*str)?\s*=\s*["\']([^"\']+)["\']', source, re.MULTILINE
    )
    assert match is not None, f"revision missing in {path.name}"
    return match.group(1)


def _load_function_def(path: Path, func_name: str) -> ast.FunctionDef | None:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            return node
    return None


def test_table_based_delete_without_executable_marker_cleanup() -> None:
    source = """
def upgrade() -> None:
    op.execute(sa.delete(sa.table("import_queue_item")))
    # DELETE FROM import_queue_bootstrap
"""
    purges, clears = _analyze_migration_function(_function_def(source, "upgrade"))
    assert purges
    assert not clears


def test_table_based_delete_with_executable_marker_cleanup() -> None:
    source = """
def upgrade() -> None:
    op.execute(sa.delete(sa.table("import_queue_item")))
    op.execute("DELETE FROM import_queue_bootstrap")
"""
    purges, clears = _analyze_migration_function(_function_def(source, "upgrade"))
    assert purges
    assert clears


def test_comment_only_marker_cleanup_does_not_satisfy_guard() -> None:
    source = """
def upgrade() -> None:
    op.execute("DELETE FROM import_queue_item")
    # DELETE FROM import_queue_bootstrap
"""
    purges, clears = _analyze_migration_function(_function_def(source, "upgrade"))
    assert purges
    assert not clears


@pytest.mark.parametrize("path", sorted(_VERSIONS.glob("*.py")), ids=lambda p: p.name)
def test_queue_purge_migrations_also_clear_bootstrap_marker(path: Path) -> None:
    revision = _migration_revision(path)
    if not _revision_at_or_after_marker(revision):
        return

    for func_name in ("upgrade", "downgrade"):
        func = _load_function_def(path, func_name)
        if func is None:
            continue
        purges, clears = _analyze_migration_function(func)
        if not purges:
            continue
        assert clears, (
            f"{path.name}::{func_name} purges import_queue_item but does not "
            "delete or drop import_queue_bootstrap in the same function"
        )
