import importlib
import importlib.util
import re
import sys

import pytest
from support.models import User

from factory_bot import (
    FactoryError,
    association,
    build,
    f,
    factory,
    transient,
)


def test_builds_the_model_from_static_attributes():
    @factory(User)
    def user():
        f.first_name = "John"
        f.last_name = "Doe"

    assert build("user") == User(first_name="John", last_name="Doe")


def test_any_callable_taking_kwargs_is_a_model():
    @factory(dict)
    def point():
        f.x = 1
        f.y = 2

    assert build("point") == {"x": 1, "y": 2}


def test_a_function_of_one_parameter_is_a_model_unless_the_parameter_is_f():
    def make_point(x):
        return ("point", x)

    @factory(make_point)
    def point():
        f.x = 1

    assert build("point") == ("point", 1)


def test_a_falsy_callable_is_still_the_model_and_a_child_inherits_it():
    class Registry(list):
        def __call__(self, **attributes):
            return ("made", attributes)

    @factory(Registry())
    def point():
        f.x = 1

    @factory(parent=point)
    def origin():
        f.x = 0

    assert (build(point), build(origin)) == (("made", {"x": 1}), ("made", {"x": 0}))


def test_a_plain_function_is_a_model_too():
    def make_point(**kwargs):
        return kwargs

    @factory(make_point)
    def point():
        f.x = 1

    assert build("point") == {"x": 1}


def test_overrides_win_and_reach_a_model_other_than_dict_undeclared():
    def point_model(**attributes):
        return attributes

    @factory(point_model)
    def point():
        f.x = 1

    assert build("point", x=5, z=3) == {"x": 5, "z": 3}


def test_an_attribute_called_name_can_be_overridden():
    @factory(dict)
    def person():
        f.name = "Ann"

    assert build("person", name="Bea") == {"name": "Bea"}


def test_other_objects_are_shared_so_use_a_lambda_for_a_fresh_one():
    class Client:
        pass

    client = Client()

    @factory(dict)
    def user():
        f.client = client
        f.fresh = lambda: Client()

    first, second = build("user"), build("user")
    assert first["client"] is second["client"] is client
    assert first["fresh"] is not second["fresh"]


def test_unknown_factory_suggests_the_closest_name():
    @factory(User)
    def user():
        pass

    with pytest.raises(
        FactoryError, match=r"^No factory named 'usr'\. Did you mean 'user'\?$"
    ):
        build("usr")


def test_bare_decorator_names_the_fix():
    with pytest.raises(
        FactoryError, match=r"@factory needs a model.*@factory\(User\).*def user"
    ):

        @factory
        def user():
            pass


def test_a_module_imported_under_two_names_says_so(tmp_path):
    path = tmp_path / "factories.py"
    path.write_text(
        "from factory_bot import factory\n\n@factory(dict)\ndef user():\n    pass\n"
    )

    def load(name):
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec and spec.loader
        spec.loader.exec_module(importlib.util.module_from_spec(spec))

    load("factories")
    message = (
        f"Factory 'user' is already defined ({path}:3): the same file was imported twice,"
        " as 'factories' and as 'tests.factories'. Import it under one name."
    )
    with pytest.raises(FactoryError, match=f"^{re.escape(message)}$"):
        load("tests.factories")


def _import_factories(tmp_path, monkeypatch, source, name="reloaded_factories"):
    (tmp_path / f"{name}.py").write_text(source)
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.setattr(
        sys, "dont_write_bytecode", True
    )  # a stale .pyc would hide edits
    monkeypatch.delitem(sys.modules, name, raising=False)
    module = importlib.import_module(name)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def test_a_reloaded_module_redefines_its_factories(tmp_path, monkeypatch):
    module = _import_factories(
        tmp_path,
        monkeypatch,
        "from factory_bot import f, factory\n\n@factory(dict)\ndef user():\n    f.name = 'Ann'\n",
    )

    @factory(parent="user")
    def guest():
        f.role = "guest"

    (tmp_path / "reloaded_factories.py").write_text(
        "from factory_bot import f, factory\n\n# moved down a line\n"
        "@factory(dict)\ndef user():\n    f.name = 'Bea'\n"
    )
    importlib.reload(module)

    assert build("user") == {"name": "Bea"}
    assert build(guest) == {
        "name": "Bea",
        "role": "guest",
    }  # its module wasn't reloaded


def test_two_modules_defining_a_name_is_an_error(tmp_path, monkeypatch):
    source = (
        "from factory_bot import factory\n\n@factory(dict)\ndef user():\n    pass\n"
    )
    _import_factories(tmp_path, monkeypatch, source, name="first_factories")
    with pytest.raises(
        FactoryError,
        match=r"first_factories\.py:3\), and again \(.*second_factories\.py:3\)\. Give one another name",
    ):
        _import_factories(tmp_path, monkeypatch, source, name="second_factories")


def test_two_files_imported_under_one_name_is_an_error(tmp_path, monkeypatch):
    # pytest's default import mode loads each rootless conftest.py as module "conftest".
    source = (
        "from factory_bot import factory\n\n@factory(dict)\ndef user():\n    pass\n"
    )
    (tmp_path / "unit").mkdir()
    (tmp_path / "integration").mkdir()
    _import_factories(tmp_path / "unit", monkeypatch, source, name="conftest")
    with pytest.raises(FactoryError) as excinfo:
        _import_factories(
            tmp_path / "integration", monkeypatch, source, name="conftest"
        )
    assert str(excinfo.value).startswith(
        f"Factory 'user' is already defined ({tmp_path / 'unit' / 'conftest.py'}:3),"
        f" and again ({tmp_path / 'integration' / 'conftest.py'}:3)."
        " Give one another name, or define it once and import it where it's used."
    )


def test_a_module_defining_a_name_twice_is_an_error(tmp_path, monkeypatch):
    source = (
        "from factory_bot import factory\n\n"
        "@factory(dict)\ndef user():\n    pass\n\n"
        "@factory(dict)\ndef user():\n    pass\n"
    )
    with pytest.raises(
        FactoryError,
        match=r"^Factory 'user' is already defined \(.*:3\), and again \(.*:7\)\.",
    ):
        _import_factories(tmp_path, monkeypatch, source)


def test_model_must_be_callable():
    with pytest.raises(FactoryError, match=r"Factory 'user': model 42 is not callable"):

        @factory(42)
        def user():
            pass


def test_duplicate_factory_names_are_rejected():
    @factory(User)
    def user():
        pass

    with pytest.raises(
        FactoryError,
        match=r"^Factory 'user' is already defined \(tests/test_build\.py:\d+\),"
        r" and again \(tests/test_build\.py:\d+\)\."
        r" To redefine it, e\.g\. in a REPL, call clear_factories\(\) first\.",
    ):

        @factory(User)
        def user():
            pass


def test_a_marker_inside_a_container_is_an_error():
    @factory(dict)
    def author():
        f.name = "Ann"

    @factory(dict)
    def post():
        f.authors = [association("author")]

    with pytest.raises(FactoryError) as excinfo:
        build("post")
    assert str(excinfo.value) == (
        "Factory 'post': <association 'author'> is inside a container, which never evaluates it:"
        " build the container in a function, where association() builds right away:"
        " lambda: [association('author')]."
    )
    assert excinfo.value.__notes__ == [
        "while building factory 'post', attribute 'authors'"
    ]

    message = (
        "Factory 'author': <transient 1> is inside a container, which never evaluates it:"
        " declare it as an attribute of its own, transient() if the model shouldn't get it,"
        " and take that attribute as a parameter."
    )
    with pytest.raises(FactoryError, match=f"^{re.escape(message)}\n"):
        build("author", name={"first": transient(1)})
