from dataclasses import dataclass
from pathlib import Path

import pytest

from factory_bot import (
    FactoryError,
    LintError,
    _core,
    after_build,
    after_create,
    association,
    build,
    clear_factories,
    create,
    f,
    factory,
    lint,
    persist_with,
    sequence,
    trait,
    transient,
)


def line_of(marker):
    """The line in this file ending with marker, so a test needn't pin line numbers."""
    lines = Path(__file__).read_text().splitlines()
    return next(i for i, s in enumerate(lines, 1) if s.endswith(marker))


@dataclass
class User:
    name: str
    admin: bool = False


def test_lint_returns_the_calls_it_checked():
    @factory(User)
    def user():
        f.name = "Ann"

        @trait
        def admin():
            f.admin = True

    persist_with(lambda obj: None)
    assert lint() == ["create('user')", "create('user', 'admin')"]
    assert lint(user, strategy="build") == ["build('user')", "build('user', 'admin')"]


def test_lint_reports_every_failing_build_as_a_call_to_reproduce():
    @factory(User)
    def user():
        f.name = "Ann"

        @trait
        def broken():
            f.nmae = "x"

    @factory(parent=user)
    def guest():
        f.email = lambda frist: frist  # guest(parent=user).email

    @factory(dict)
    def post():
        f.title = "t"

    with pytest.raises(LintError) as info:
        lint()
    assert isinstance(info.value, FactoryError)
    where = f"tests/test_lint.py:{line_of('# guest(parent=user).email')}"
    assert str(info.value) == (
        "lint: 3 of 5 builds failed:\n"
        "  build('user', 'broken'): TypeError: User.__init__() got an unexpected keyword argument 'nmae' (while building factory 'user')\n"
        f"  build('guest'): FactoryError: Factory 'guest': 'email' depends on 'frist', which is not defined. ({where})\n"
        f"  build('guest', 'broken'): FactoryError: Factory 'guest': 'email' depends on 'frist', which is not defined. ({where})"
    )
    group = info.value.__cause__
    assert isinstance(group, ExceptionGroup)
    assert [e.__notes__[-1] for e in group.exceptions] == [
        "factory_bot.lint: build('user', 'broken')",
        "factory_bot.lint: build('guest')",
        "factory_bot.lint: build('guest', 'broken')",
    ]


def test_lint_failures_say_which_call_failed_and_where():
    def at(marker):
        return f"tests/test_lint.py:{line_of(marker)}"

    @factory(User)
    def user():
        f.name = "Ann"

        @trait
        def broken():
            f.nmae = "x"

    @factory(dict)
    def post():
        f.title = lambda: 1 / 0  # post.title

    @factory(dict)
    def guest():
        f.email = lambda frist: frist  # guest.email

    @factory(dict)
    def member():
        f.name = "Bo"

        @after_create  # member.welcome
        def welcome(obj):
            raise RuntimeError("smtp down")

    persist_with(lambda obj: None)
    with pytest.raises(LintError) as info:
        lint(user, post, guest, member, strategy="create")
    failures = info.value.failures
    assert [
        (x.call, x.factory, x.traits, type(x.error), x.location) for x in failures
    ] == [
        # The model rejected it: there's no line of yours to point at.
        ("create('user', 'broken')", "user", ("broken",), TypeError, None),
        ("create('post')", "post", (), ZeroDivisionError, at("# post.title")),
        ("create('guest')", "guest", (), FactoryError, at("# guest.email")),
        ("create('member')", "member", (), RuntimeError, at("# member.welcome")),
    ]
    assert [x.error for x in failures] == list(info.value.__cause__.exceptions)


def test_lint_for_some_factories_covers_only_those_and_their_traits():
    @factory(User)
    def user():
        f.name = "Ann"

        @trait
        def broken():
            f.nmae = "x"

    @factory(dict)
    def post():
        f.title = lambda missing: missing

    with pytest.raises(
        FactoryError,
        match=r"^lint: 1 of 2 builds failed:\n  build\('user', 'broken'\)",
    ):
        lint(user)
    with pytest.raises(TypeError, match="traits"):
        lint(user, traits=False)  # pyright: ignore[reportCallIssue]


def test_lint_create_saves_through_the_hook():
    saved = []
    persist_with(saved.append)

    @factory(dict)
    def post():
        f.title = "t"

    lint(strategy="create")
    assert saved == [{"title": "t"}]


def test_lint_takes_build_or_create_only():
    with pytest.raises(
        FactoryError,
        match=r"^lint\(\) takes strategy='build' or 'create', not 'attributes_for'$",
    ):
        lint(strategy="attributes_for")  # pyright: ignore[reportArgumentType]


def test_lint_uses_up_sequence_numbers_like_any_build():
    @factory(dict)
    def post():
        f.n = sequence(lambda n: n)

    lint()
    assert build("post")["n"] == 2


def test_lint_with_nothing_registered_says_to_import_the_factories(monkeypatch):
    monkeypatch.setattr(_core._cleared, "names", set())  # never cleared
    with pytest.raises(FactoryError) as excinfo:
        lint()
    assert str(excinfo.value) == (
        "lint() found no factories to check: none are registered."
        " Import the module that defines them, or name it factories.py so the pytest plugin finds it."
    )


def test_lint_after_clear_factories_says_where_they_were_removed():
    @factory(dict)
    def post():
        pass

    clear_factories()  # cleared here
    clear_factories()  # an autouse fixture clears again, with nothing left
    with pytest.raises(FactoryError) as excinfo:
        lint()
    assert str(excinfo.value) == (
        "lint() found no factories to check: clear_factories()"
        f" (tests/test_lint.py:{line_of('# cleared here')}) removed them."
        " Define factories at module level, so every test sees them."
    )


def test_lint_of_a_model_names_every_factory_for_it():
    @factory(User)
    def user():
        f.name = "Ann"

    @factory(User)
    def admin():
        f.name = "Root"

    with pytest.raises(FactoryError) as excinfo:
        lint(User)  # type: ignore[arg-type]
    assert str(excinfo.value) == "User is a model, not a factory: lint(user, admin)."


@dataclass
class Customer:
    name: str


@dataclass
class Order:
    customer: Customer

    def save(self):
        pass


def test_lint_reports_a_saved_factory_whose_association_nothing_saves():
    @factory(Customer)
    def customer():
        f.name = "Ann"

    @factory(Order)
    def order():
        f.customer = association(customer)

    @factory(Order)
    def order_lambda():
        f.customer = lambda: create(customer)

    with pytest.raises(LintError) as info:
        lint(order, order_lambda)
    failures = info.value.failures
    assert [x.call for x in failures] == ["create('order')", "create('order_lambda')"]
    assert all("can't create this Customer" in str(x.error) for x in failures)


def test_lint_builds_a_factory_nothing_saves_with_its_associations():
    sent = []

    @factory(dict)
    def line():
        f.sku = "A1"

    @factory(dict)
    def order_payload():
        f.line = association(line)

        @after_create
        def mail(obj):
            sent.append(obj)

    checked = lint(order_payload)
    assert sent == []  # a built object gets no after_create
    assert checked == ["build('order_payload')"]


def test_lint_reports_the_build_of_a_factory_nothing_saves_when_it_fails():
    @dataclass
    class Account:
        id: int | None = None

        def save(self):
            self.id = 1

    @factory(Account)
    def account():
        pass

    @factory(dict)
    def payload():
        f.account = transient(association(account))
        f.ref = lambda account: account.id + 1  # a built account has no id

    with pytest.raises(LintError) as info:
        lint(payload)
    [failure] = info.value.failures
    assert failure.call == "build('payload')"
    assert isinstance(failure.error, TypeError)
    assert "Every call failed" not in str(info.value)  # a build needs no database


def test_lint_lines_name_the_factory_whose_save_failed():
    @factory(Customer)
    def customer():
        f.name = "Ann"

    @factory(Order)
    def order():
        f.customer = association(customer)

    def save(obj):
        if type(obj).__name__ == "Customer":
            raise RuntimeError("duplicate name")

    persist_with(save)
    with pytest.raises(LintError) as info:
        lint(order)
    assert str(info.value).splitlines()[1] == (
        "  create('order'): RuntimeError: duplicate name"
        f" (while saving factory 'customer' with persist_with(save) (tests/test_lint.py:{line_of('persist_with(save)')}))"
    )


def test_lint_suggests_build_when_every_call_fails():
    @factory(Customer)
    def customer():
        f.name = "Ann"

    def no_database(obj):
        raise RuntimeError("Database access not allowed")

    persist_with(no_database)
    with pytest.raises(LintError) as info:
        lint()
    assert str(info.value).endswith(
        '\nEvery call failed. With no database, lint(strategy="build") checks without one.'
    )


def test_lint_suggests_no_database_fix_for_its_own_errors():
    @factory(Customer)
    def customer():
        f.name = lambda nmae: nmae

    with pytest.raises(LintError) as info:
        lint()
    assert "Every call failed" not in str(info.value)


def test_lint_builds_a_dict_factory_once():
    calls = []

    @factory(dict)
    def event():
        f.kind = "signup"

        @after_build
        def _(obj):
            calls.append(obj)

    assert lint() == ["build('event')"]
    assert len(calls) == 1
