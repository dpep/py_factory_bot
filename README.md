# factory_bot

Generate realistic test data with ease.

**Writing tests with factory_bot, or a coding agent doing it for you? Start with the [cheat sheet](https://github.com/dpep/py_factory_bot/blob/main/docs/cheatsheet.md):** the whole API on one page, with links to the details.

Describe your test data once, and each test asks only for the fields it cares about: `build(user)`, `create(user, "admin", first_name="Jane")`, `build_list(post, 3)`. The factory fills in the rest, with fake values from [Faker](https://faker.readthedocs.io) where you want them. It works with anything that takes keyword arguments: classes, dataclasses, dicts, Django and SQLAlchemy models. Under pytest, or `python -m unittest` and Django's `manage.py test` with `FactoryBotMixin`, a test gets the same fake data alone, in the suite, or in any order.

Early development: the API is still settling.


## Install

```
pip install factory_bot
```


## Quick start

```python
from dataclasses import dataclass

from factory_bot import build, create, f, factory, fake, sequence, trait


@dataclass
class User:
    first_name: str
    last_name: str
    email: str
    username: str
    admin: bool = False

    def save(self):
        pass  # your ORM's save(); create() calls it


@factory(User)
def user():
    f.first_name = fake.first_name  # no parens: a fresh name on every build
    f.last_name = fake.last_name
    f.email = lambda first_name, last_name: f"{first_name}.{last_name}@example.com"
    f.username = sequence(lambda n: f"user{n}")

    @trait
    def admin():
        f.admin = True


build(user)
# User(first_name='Diane', last_name='Butler', email='Diane.Butler@example.com', username='user1', admin=False)

create(user, "admin", first_name="Jane")
# User(first_name='Jane', last_name='Turner', email='Jane.Turner@example.com', username='user2', admin=True)
```

A factory is a plain function that assigns attributes to `f`. A function value, like `email`'s lambda, is called on every build, with its parameters filled from the attributes of the same name, so `email` follows the `first_name="Jane"` override. Overrides beat traits, and later traits beat earlier ones.

`@factory` returns the factory, so `build(user)` is typed as a `User`. Its name works too: `build("user")`.

Put factories in a package, one module per model: `tests/factories/users.py`, with an `__init__.py` in `tests/` and `tests/factories/`. Then tests, seed scripts and Django management commands call `build("user")` without importing anything: under pytest the plugin imports every factory module before any test runs, and elsewhere the first lookup of a name imports the module that defines it. The `__init__.py` files give each module one name, so a lookup works even while pytest collects, as in `parametrize`. Details: [Organizing factories](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#organizing-factories).


## Associations

```python
from factory_bot import association


@factory(dict)
def author():
    f.name = "Ann"


@factory(dict)
def book():
    f.title = "Dune"
    f.author = association(author, name="Frank")


assert build(book) == {"title": "Dune", "author": {"name": "Frank"}}
assert build(book, author_id=7) == {"title": "Dune", "author_id": 7}
```

An association follows the parent: `build` builds it, and `create` creates it first. Pass your own with `author=`, or `author_id=` to skip making one.


## Saving

`create` builds, then calls `obj.save()`, so a Django model needs nothing more. For SQLAlchemy, hand `persist_with` the test's session; each created object is added and flushed, never committed:

<!-- doctest: sqlalchemy-conftest -->
```python
# tests/conftest.py
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from factory_bot import persist_with
from myapp.models import Base  # your declarative base


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        persist_with(session)  # undone when the fixture ends (by the pytest plugin)
        yield session
    engine.dispose()
```

For anything else, `persist_with(fn)` saves with your function. A plain dataclass or class with no `save()` needs one before `create` works: call `persist_with(...)` at the top of `tests/conftest.py`. See [Saving](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#saving) for the rest, and [SQLAlchemy fixtures](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#sqlalchemy-fixtures) for a fixture that rolls back.


## Reproducible data

The pytest plugin is on once factory_bot is installed. It reseeds `fake` for every test and fixture, so a test that fails in the suite fails with the same data alone, in another order, or under pytest-xdist. The seed is in the header (`factory_bot: seed=0, reset_sequences=off`), and follows [pytest-randomly](https://github.com/pytest-dev/pytest-randomly)'s `--randomly-seed`. factory_bot leaves stdlib `random` alone: if your factories or tests call it, add pytest-randomly, which reseeds `random` (and numpy) per test from the same seed. Sequences keep counting across tests, so don't assert on a sequence value. Details: [Test isolation](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#test-isolation).


## Logging

To see what a test built, run `pytest --log-level=DEBUG`: factory_bot logs one line per object. Details: [Logging](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#logging).


## Learn more

- [Cheat sheet](https://github.com/dpep/py_factory_bot/blob/main/docs/cheatsheet.md): the whole API on one page.
- [Guide](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md): the manual, with recipes for Django, SQLAlchemy and checking every factory.
- [Migrating from factory_boy](https://github.com/dpep/py_factory_bot/blob/main/docs/migrating-from-factory-boy.md): a concept map, and how to move one factory at a time.

Inspired by thoughtbot's [factory_bot](https://github.com/thoughtbot/factory_bot) for Ruby.

----
[![installs](https://img.shields.io/pypi/dm/factory_bot?label=installs)](https://pypi.org/project/factory_bot)
