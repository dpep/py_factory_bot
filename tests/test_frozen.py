"""A clock or random call in a body runs once, so every build would share its value."""

import datetime as dt
import linecache
import random
import secrets
import subprocess
import sys
import time
import types
import uuid
import warnings
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from factory_bot import FactoryWarning, build, f, factory, trait

NOW = datetime(2024, 1, 1)


def module(name, **attributes):
    m = types.ModuleType(name)
    m.__dict__.update(attributes)
    return m


timezone = module("django.utils.timezone", now=lambda: NOW)


def test_a_clock_call_in_a_body_warns_with_the_fix():
    with pytest.warns(FactoryWarning) as record:

        @factory(dict)
        def event():
            f.created = datetime.now()

    assert str(record[0].message) == (
        "Factory 'event': f.created = datetime.now() runs once, when the factory is defined,"
        " so every build gets the same value. Pass the function instead: f.created = datetime.now."
        " To use one fixed value on purpose, compute it outside the body:"
        " CREATED = datetime.now(), then f.created = CREATED"
    )
    line = linecache.getline(record[0].filename, record[0].lineno)
    assert line.strip() == "f.created = datetime.now()"


def test_a_call_with_arguments_is_wrapped_in_a_lambda():
    with pytest.warns(FactoryWarning) as record:

        @factory(dict)
        def user():
            f.token = secrets.token_hex(8)

    assert str(record[0].message) == (
        "Factory 'user': f.token = secrets.token_hex(8) runs once, when the factory is defined,"
        " so every build gets the same value. Wrap it in a lambda: f.token = lambda: secrets.token_hex(8)."
        " To use one fixed value on purpose, compute it outside the body:"
        " TOKEN = secrets.token_hex(8), then f.token = TOKEN"
    )


def test_a_call_inside_a_larger_expression_warns_with_the_lambda():
    with pytest.warns(FactoryWarning) as record:

        @factory(dict)
        def account():
            f.expires = datetime.now() + timedelta(days=30)

    assert str(record[0].message) == (
        "Factory 'account': datetime.now() runs once, when the factory is defined,"
        " so every build shares its result. Wrap the expression in a lambda:"
        " f.expires = lambda: datetime.now() + timedelta(days=30)."
        " To use one fixed value on purpose, compute it outside the body."
    )
    line = linecache.getline(record[0].filename, record[0].lineno)
    assert line.strip() == "f.expires = datetime.now() + timedelta(days=30)"


def lambda_default():
    f.value = lambda x=random.random(): x  # noqa: B008


def walrus():
    f.value = (t := datetime.now())
    f.copy = t


@pytest.mark.parametrize("body", [lambda_default, walrus], ids=lambda fn: fn.__name__)
def test_an_expression_a_lambda_cannot_wrap_gets_no_rewrite(body):
    with pytest.warns(FactoryWarning, match="f.name = lambda: <expression>") as record:
        factory(dict)(body)
    assert "f.value = lambda:" not in str(record[0].message)


def test_a_call_that_decides_something_else_warns():
    with pytest.warns(FactoryWarning) as record:

        @factory(dict)
        def coin():
            if random.random() < 2:
                f.heads = True

    assert str(record[0].message) == (
        "Factory 'coin': random.random() runs once, when the factory is defined,"
        " so every build shares its result. Move what uses it into a lambda,"
        " f.name = lambda: <expression>, so it runs per build."
        " To use one fixed value on purpose, compute it outside the body."
    )


def define(call, **names):
    """Define factory 'thing' whose body is f.x = call, compiled with no source file."""
    namespace = {"f": f, "dt": dt, "UTC": UTC, "date": date, "datetime": datetime}
    namespace |= {"random": random, "secrets": secrets, "time": time}
    namespace |= {"timezone": timezone, "uuid": uuid, "uuid4": uuid4}
    namespace |= {"rnd": random, "when": datetime, "randint": random.randint}
    namespace |= names
    code = compile(f"def thing():\n    f.x = {call}\n", "<string>", "exec")
    exec(code, namespace)  # noqa: S102
    return factory(dict)(namespace["thing"])


@pytest.mark.parametrize(
    "call",
    [
        "datetime.today()",
        "dt.datetime.now(tz=UTC)",
        "datetime.now(dt.timezone.utc)",
        "date.today()",
        "time.time()",
        "timezone.now()",
        "uuid.uuid4()",
        "uuid4()",
        "random.randint(1, 10)",
        "secrets.choice('abc')",
        "rnd.randint(1, 9)",
        "when.now()",
        "randint(1, 9)",
    ],
)
def test_known_clock_and_random_calls_warn(call, monkeypatch):
    monkeypatch.setitem(sys.modules, "django.utils.timezone", timezone)
    with pytest.warns(FactoryWarning, match=r"^Factory 'thing': f\.x = "):
        define(call)


@pytest.mark.parametrize(
    "call",
    [
        "str(uuid4())",
        "uuid.uuid4().hex",
        "date.today().year",
        "[random.random() for _ in range(2)]",
        "{'n': random.randint(1, 9)}",
        "list(random.random() for _ in range(2))",
    ],
)
def test_a_known_call_anywhere_in_the_expression_warns(call):
    with pytest.warns(FactoryWarning, match=r"^Factory 'thing': .* runs once"):
        define(call)


def test_a_trait_body_gets_the_same_check():
    with pytest.warns(
        FactoryWarning, match=r"^Factory 'event': f\.created = datetime\.now\(\)"
    ):

        @factory(dict)
        def event():
            @trait
            def recent():
                f.created = datetime.now()


def test_without_source_the_message_shows_the_call_by_name():
    with pytest.warns(
        FactoryWarning, match=r"Pass the function instead: f\.x = datetime\.now\."
    ):
        define("datetime.now()")


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("call", ["dict(**{'plan': 'free'})", "max(*[1, 2], key=abs)"])
def test_a_star_call_defines_quietly(call):
    assert define(call)


def api_key():
    return "sk-test"


api_key.__module__ = "myapp.secrets"


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    ("call", "names"),
    [
        ("api_key()", {"api_key": api_key}),
        ("random.pick()", {"random": module("myapp.random", pick=api_key)}),
        ("time.time()", {"time": module("myapp.time", time=api_key)}),
        ("timezone.now()", {}),  # Django isn't loaded, so this isn't its timezone
        ("random.setstate(random.getstate())", {}),  # makes no value
        ("secrets.compare_digest('a', 'a')", {}),
    ],
)
def test_a_lookalike_of_a_clock_or_random_call_passes_quietly(call, names):
    assert define(call, **names)


@pytest.mark.filterwarnings("error")
def test_values_that_are_not_frozen_calls_pass_quietly():
    clock = types.SimpleNamespace(now=datetime.now)

    @factory(dict)
    def event():
        f.created = NOW
        f.fixed = datetime(2024, 1, 1)
        f.later = lambda: datetime.now()
        f.other = clock.now()
        f.stamp = datetime.now

        def stamp_id():
            return uuid4()

        f.id = stamp_id

    @factory(dict)
    def shadowed():
        datetime = clock
        f.at = datetime.now()  # a local, not the datetime class

    assert build(event)["created"] == NOW


class LazyProxy:
    """Evaluates itself when anything reads its __class__, as Django's settings do."""

    @property
    def __class__(self):
        raise RuntimeError("proxy evaluated at definition")

    def __call__(self):
        return "called"

    def __eq__(self, other):
        raise RuntimeError("proxy compared at definition")

    __hash__ = None  # type: ignore[assignment]

    def label(self):
        return "label"


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("call", ["proxy.label()", "proxy()"])
def test_a_lazy_proxy_is_never_evaluated_by_the_check(call):
    assert define(call, proxy=LazyProxy())


@pytest.mark.filterwarnings("error")
def test_a_call_it_cannot_resolve_passes_quietly(monkeypatch):
    def broken(*args):
        raise RuntimeError("unexpected")

    monkeypatch.setattr("inspect.getattr_static", broken)
    assert define("datetime.now()")


def test_a_script_with_no_loader_gets_only_the_factory_warning():
    with warnings.catch_warnings(record=True) as record:
        warnings.simplefilter("always")
        define("datetime.now()", __spec__=None, __name__="__main__")
    assert [w.category for w in record] == [FactoryWarning]


@pytest.mark.parametrize(
    "run", [["pkg/mod.py"], ["-m", "pkg.mod"]], ids=["script", "-m"]
)
def test_a_script_gets_the_warning_with_its_source_line(tmp_path, run):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").touch()
    (tmp_path / "pkg" / "mod.py").write_text(
        "import datetime\n"
        "from factory_bot import f, factory\n"
        "@factory(dict)\n"
        "def thing():\n"
        "    f.x = datetime.datetime.now()\n"
    )
    result = subprocess.run(
        [sys.executable, "-W", "error::DeprecationWarning", *run],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "mod.py:5: FactoryWarning: Factory 'thing'" in result.stderr
    assert "\n  f.x = datetime.datetime.now()\n" in result.stderr
