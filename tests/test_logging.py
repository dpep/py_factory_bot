import logging
import re
from dataclasses import dataclass

import pytest

from factory_bot import (
    _core,
    association,
    attributes_for,
    build,
    build_list,
    create,
    f,
    factory,
    persist_with,
    sequence,
    trait,
)


@dataclass
class Account:
    name: str

    def save(self):
        pass


@dataclass
class User:
    email: str
    account: Account
    admin: bool = False

    def save(self):
        pass


@pytest.fixture
def user():
    @factory(Account)
    def account():
        f.name = "Acme"

    @factory(User)
    def user():
        f.email = sequence(lambda n: f"user{n}@example.com")
        f.account = association(account)

        @trait
        def admin():
            f.admin = True

    return user


@pytest.fixture
def lines(caplog):
    caplog.set_level(logging.DEBUG, logger="factory_bot")

    def lines():
        return [r.getMessage() for r in caplog.records if r.name == "factory_bot"]

    return lines


def test_one_line_per_object_with_associations_indented_under_their_parent(user, lines):
    build_list(user, 2)
    assert [re.sub(r" [\d.]+ms", " Tms", line) for line in lines()] == [
        "build user sequences=[email=1] Tms",
        "  build account Tms",
        "build user sequences=[email=2] Tms",
        "  build account Tms",
    ]


def test_shows_traits_overrides_and_what_saved_it(user, lines):
    persist_with(lambda obj: None)
    create(user, "admin", email="secret@example.com")
    line = lines()[0]
    assert line.startswith("create user ['admin'] overrides=[email] ")
    assert re.search(
        r"saved by persist_with\(<lambda>\) \(test_logging\.py:\d+\)$", line
    )
    assert "secret" not in "\n".join(lines())


def test_obj_save_and_attributes_for(user, lines):
    create(user)
    attributes_for(user, email="x")
    assert lines()[0].endswith("saved by obj.save()")
    assert lines()[2].startswith("attributes_for user overrides=[email] ")


def test_nothing_at_info(user, caplog):
    caplog.set_level(logging.INFO, logger="factory_bot")
    create(user)
    assert caplog.records == []


def test_disabled_does_no_timing_work(user, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="factory_bot")

    def clock():
        raise AssertionError("timed a build with logging off")

    monkeypatch.setattr(_core, "perf_counter", clock)
    build(user)
