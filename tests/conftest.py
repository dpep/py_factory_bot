import pytest

from factory_bot import _core, clear_factories, reset_sequences


@pytest.fixture(autouse=True)
def clean_registry():
    clear_factories()
    reset_sequences()


@pytest.fixture(autouse=True)
def plugin_state(monkeypatch):
    # An in-process pytester run's pytest_unconfigure clears these for this session too.
    for name in ("_import_hint", "_on_miss", "_root"):
        monkeypatch.setattr(_core, name, getattr(_core, name))
