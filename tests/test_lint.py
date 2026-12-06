from dataclasses import dataclass
from pathlib import Path

import pytest

from factory_bot import (
    FactoryError,
    LintError,
    after_create,
    build,
    f,
    factory,
    lint,
    persist_with,
    sequence,
    trait,
)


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

    assert lint() == ["build('user')", "build('user', 'admin')"]
    persist_with(lambda obj: None)
    assert lint(user, strategy="create") == [
        "create('user')",
        "create('user', 'admin')",
    ]


def test_lint_reports_every_failing_build_as_a_call_to_reproduce():
    @factory(User)
    def user():
        f.name = "Ann"

        @trait
        def broken():
            f.nmae = "x"

    @factory(parent=user)
    def guest():
        f.email = lambda frist: frist

    @factory(dict)
    def post():
        f.title = "t"

    with pytest.raises(LintError) as info:
        lint()
    assert isinstance(info.value, FactoryError)
    assert str(info.value) == (
        "lint: 3 of 5 builds failed:\n"
        "  build('user', 'broken'): TypeError: User.__init__() got an unexpected keyword argument 'nmae'\n"
        "  build('guest'): FactoryError: Factory 'guest': 'email' depends on 'frist', which is not defined. (test_lint.py:54)\n"
        "  build('guest', 'broken'): FactoryError: Factory 'guest': 'email' depends on 'frist', which is not defined. (test_lint.py:54)"
    )
    group = info.value.__cause__
    assert isinstance(group, ExceptionGroup)
    assert [e.__notes__[-1] for e in group.exceptions] == [
        "factory_bot.lint: build('user', 'broken')",
        "factory_bot.lint: build('guest')",
        "factory_bot.lint: build('guest', 'broken')",
    ]


def test_lint_failures_say_which_call_failed_and_where():
    def line_of(marker):
        lines = Path(__file__).read_text().splitlines()
        return f"{__file__}:{next(i for i, s in enumerate(lines, 1) if s.endswith(marker))}"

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
        ("create('post')", "post", (), ZeroDivisionError, line_of("# post.title")),
        ("create('guest')", "guest", (), FactoryError, line_of("# guest.email")),
        ("create('member')", "member", (), RuntimeError, line_of("# member.welcome")),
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
        FactoryError, match=r"^lint: 1 of 2 builds failed:\n  build\('user', 'broken'\)"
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
    assert build("post") == {"n": 2}
