import pytest


@pytest.mark.parametrize("module_name", ["service", "router"])
def test_prune_resolves_session_factory_after_database_startup(
    monkeypatch, module_name
):
    import importlib

    from miramedia import database

    module = importlib.import_module(f"miramedia.prune.{module_name}")
    factory = object()
    monkeypatch.setattr(database, "SessionLocalBackground", factory)

    assert module._sessionmaker() is factory


@pytest.mark.parametrize("module_name", ["service", "router"])
def test_prune_requires_initialized_database(monkeypatch, module_name):
    import importlib

    from miramedia import database

    module = importlib.import_module(f"miramedia.prune.{module_name}")
    monkeypatch.setattr(database, "SessionLocalBackground", None)

    with pytest.raises(RuntimeError, match="not initialized"):
        module._sessionmaker()
