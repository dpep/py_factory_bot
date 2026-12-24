from typing import TYPE_CHECKING

from ._core import (
    Factory,
    FactoryError,
    FactoryWarning,
    LintError,
    _missing_module_name,
    as_factory_boy,
    association,
    attributes_for,
    build,
    build_list,
    clear_factories,
    create,
    create_list,
    lint,
    persist_with,
    reset_sequences,
    save,
    sequence,
    transient,
)
from ._discover import discover
from ._dsl import after_build, after_create, f, factory, trait
from ._fake import fake
from ._unittest import FactoryBotMixin

__author__ = "dpepper"
__version__ = "0.3.1"

__all__ = [
    "Factory",
    "FactoryBotMixin",
    "FactoryError",
    "FactoryWarning",
    "LintError",
    "after_build",
    "after_create",
    "as_factory_boy",
    "association",
    "attributes_for",
    "build",
    "build_list",
    "clear_factories",
    "create",
    "create_list",
    "discover",
    "f",
    "factory",
    "fake",
    "lint",
    "persist_with",
    "reset_sequences",
    "save",
    "sequence",
    "trait",
    "transient",
]


if not TYPE_CHECKING:  # a missing name stays a type error

    def __getattr__(name):
        raise _missing_module_name(name)
