# factory_bot cheat sheet

The whole API on one page, by example. Each section links to the [guide](guide.md) for the details. Coming from factory_boy? See the [migration guide](migrating-from-factory-boy.md). The samples run in order, top to bottom.


## Define

```python
from dataclasses import dataclass

from factory_bot import build, f, factory, fake


@dataclass
class User:
    name: str
    email: str
    admin: bool = False

    def save(self):  # create() calls it
        pass


@factory(User)
def user():
    f.name = fake.name  # no parens: a fresh name per build
    f.email = lambda name: f"{name.split()[0].lower()}@example.com"  # reads name


assert build(user, name="Ann Lee").email == "ann@example.com"
```

A factory is a function that assigns to `f`. Its body runs once, at definition; each build works out every attribute and calls the model with them as keyword arguments. The model is anything that takes keyword arguments: a class, dataclass, `dict`, Django or SQLAlchemy model, or a function. `@factory` returns a typed `Factory[User]`; its name, `"user"`, works too, and names are global. Details: [How a factory works](guide.md#how-a-factory-works).

**The value rule.** A function (def, lambda, method, `datetime.now`) is called on every build, each parameter filled from the attribute of that name; anything else is stored, and lists, dicts and sets written in the body are copied per build. A value passed at build time is used as given, except a Faker method, which is called. Details: [The value rule](guide.md#the-value-rule).


## Traits, sequences, transients, callbacks

```python
from factory_bot import after_build, after_create, sequence, trait, transient


@factory(dict)
def account():
    f.login = sequence(lambda n: f"user{n}")  # 1, 2, 3...; the counter comes first
    f.plan = "free"
    f.shout = transient(False)  # an input the model never sees

    @trait
    def pro():
        f.plan = "pro"

    @after_build  # also @after_create, which runs after the save
    def maybe_shout(account, shout):  # the object, then any attributes by name
        if shout:
            account["plan"] = account["plan"].upper()


assert build(account, "pro", shout=True) == {"login": "user1", "plan": "PRO"}
```

Precedence: overrides, then traits (the last listed wins), then a child factory, then its parent. Callbacks run parent first, then the child, then each trait. Details: [Declaring attributes](guide.md#declaring-attributes).


## Child factories

```python
@factory(parent=account)  # @factory(OtherModel, parent=account) switches the model
def admin_account():
    f.plan = "admin"


assert build(admin_account)["plan"] == "admin"
```

A child inherits the model, attributes, traits, sequences and callbacks. `parent="account"` names the parent instead, looked up when the child is first used, so its module can load after the child's. Details: [Child factories](guide.md#child-factories).


## Associations

```python
from factory_bot import association


@factory(dict)
def author():
    f.name = "Ann"


@factory(dict)
def book():
    f.title = "Dune"
    f.author = association(author, name="Frank")  # factory, *traits, **overrides


assert build(book)["author"] == {"name": "Frank"}
# a deep key: into the declared one
assert build(book, author__name="Bea")["author"]["name"] == "Bea"
assert build(book, author_id=7) == {"title": "Dune", "author_id": 7}  # makes none
```

An association follows the parent's strategy: `build` builds it, `create` creates it first, `attributes_for` leaves it out unless you pass it or a deep key reaches it. `association.create(author)` creates it even when the parent is only built, for form data or a payload made from saved rows; for its saved id, see [Associations](guide.md#associations). A deep key, `author__name="Bea"`, sets an attribute of the association the factory makes, keeping its traits, keywords and anything it took from other attributes, even when a lambda makes it; nest for deeper levels. To replace it instead: an object (`author=ann`), another association (`author=association(author, "famous")`), `author_id=7`, or `author=None`. An object passed whole skips the declaration's keywords and what a lambda derives; a deep key keeps them. Two siblings that share a parent: `f.template = lambda campaign: association(template, company=campaign.company)`. Details: [Associations](guide.md#associations).

**Has-many.** When each child holds the key to its parent, as `book["author"]` does, create the children after the parent is saved, and pass the parent in:

```python
from factory_bot import create_list


@factory(dict)
def novelist():
    f.name = "Ursula"
    f.book_count = transient(0)

    @after_create  # create() only: a built novelist has no books
    def add_books(novelist, book_count):
        create_list(book, book_count, author=novelist)
```

`create(novelist, book_count=3)` saves the novelist, then three books that point at it. When the parent holds the list instead, make it in a lambda: `f.n = transient(2)`, then `f.books = lambda n: [association(book) for _ in range(n)]`. Called during a build, `association()` makes its object right away with the parent's strategy, and each book makes its own new author, so this form is wrong when the child points back at the parent. Details: [Has-many](guide.md#has-many).


## Strategies and overrides

```python
from factory_bot import attributes_for, build_list, create, create_list

ann = create(user, name="Ann Lee")  # build, then save; associations are created
users = build_list(user, 3, admin=True)  # same traits and overrides for each
saved = create_list(user, 2)
assert attributes_for(user, name="Bo") == {"name": "Bo", "email": "bo@example.com"}
```

Every strategy takes `(factory, *traits, **overrides)`; the list forms take `(factory, n, *traits, **overrides)`. `attributes_for` returns a dict of Python objects, without transients, and without associations, declared or made and returned by a lambda, unless you pass one or a deep key reaches it. Callbacks: `build` runs `after_build`, `create` runs both, `attributes_for` neither. Details: [Strategies](guide.md#strategies).


## Saving

```python
from factory_bot import persist_with, save

rows = []
persist_with(rows.append)  # create() now calls rows.append(obj)
create(author)
save({"name": "extra"})  # saves the way create() would
assert len(rows) == 2
persist_with(None)  # back to obj.save()
```

`create` calls `obj.save()`; a new Django row gets `save(force_insert=True)`, as `objects.create()` does. `persist_with(session)` adds each SQLAlchemy model to the session and flushes, never commits. Nothing can save an object with no `save()` that isn't a SQLAlchemy model unless `persist_with` is set to something other than a SQLAlchemy session, so `create` of a plain dataclass needs one first: put it in `tests/conftest.py`. Under pytest, a `persist_with` lasts until the test or fixture that set it ends; one made at import applies to every test. Details: [Saving](guide.md#saving), [SQLAlchemy fixtures](guide.md#sqlalchemy-fixtures).


## Fake data and seeding

```python
@factory(dict)
def profile():
    f.name = fake.name  # called per build
    f.age = lambda: fake.random_int(min=18, max=90)  # arguments need a lambda
    f.city = fake["ja_JP"].city  # another locale, seeded with fake


fake.seed(1234)
first = build(profile)
fake.seed(1234)
assert build(profile) == first
```

`fake` is a shared `Faker`. Under pytest, the plugin seeds it for you; under other runners, `FactoryBotMixin` does. Prefer `fake.random_element(...)` to `random.choice(...)`, which nothing seeds. Details: [Faker](guide.md#faker).


## Checking every factory

```python
from factory_bot import lint

checked = lint()  # every factory, then each trait
assert "create('user')" in checked
assert "build('account', 'pro')" in checked  # a dict: nothing saves it
```

`lint()` creates each one, or builds one nothing can save, and raises one `LintError` listing every failure, each naming the factory it happened in; its `failures` hold them as data. A database catches a NOT NULL column with no default, but Django fills an unset `CharField` with `''`. It saves rows, so run it in a test inside your rollback, or pass `strategy="build"` to check without a database. Details: [Checking every factory](guide.md#checking-every-factory).


## factory_boy, while you migrate

```python
import factory as factory_boy

from factory_bot import as_factory_boy


class ShelfFactory(factory_boy.Factory):
    class Meta:
        model = dict

    book = factory_boy.SubFactory(as_factory_boy(book))  # or register() it


assert ShelfFactory.build(book__title="Emma")["book"]["title"] == "Emma"
```

`build`, `create`, `association` and the list forms also take a factory_boy class. Details: [Migrating gradually](migrating-from-factory-boy.md#migrating-gradually).


## The pytest plugin

It's on once factory_bot is installed. It reseeds `fake` for every test and fixture, so a test gets the same data alone, in the suite, in any order, and under pytest-xdist; with pytest-randomly, `--randomly-seed=N` replays a run. It ends each `persist_with` with the test or fixture that set it. Sequences keep counting across tests unless you set `factory_bot_reset_sequences = true` in `[tool.pytest.ini_options]`, so don't assert on a sequence value. `reset_sequences()` restarts them by hand. `pytest -p no:factory_bot` turns the plugin off. Details: [Test isolation](guide.md#test-isolation).

Once the tests are collected, it imports every `factories.py` and `factories/*.py` under the rootdir, under the name your tests would import it by, so tests call factories by name without importing them (while collecting, in `parametrize` or a class body, only factories in a module inside a package; import any other in conftest.py); set `factory_bot_modules` to other globs, or to nothing to turn it off. It never changes `sys.path`: a module no `sys.path` entry reaches is left out, and the error for a missing factory names the `pythonpath` line to add. Two modules that would import under one name, such as each app's `tests/factories.py`, fail the run, listing the `__init__.py` files that give each a package path of its own. Outside pytest, in a script or a shell, a factory called by name needs no setup: a lookup that misses imports only the modules among those, under the nearest directory above that holds `.git`, `pyproject.toml` or `manage.py`, whose source has a top-level `def` of that name, or all of them if none has; `discover(root=...)` imports them all up front. Details: [Organizing factories](guide.md#organizing-factories).

`pytest --factories` lists every registered factory, with its file:line; `-v` adds attributes, traits and callbacks. Details: [Organizing factories](guide.md#organizing-factories).

To see every object a test built, run `pytest --log-level=DEBUG`: the `factory_bot` logger writes one line per object. Details: [Logging](guide.md#logging).


## unittest and Django runners

```python
import unittest

from factory_bot import FactoryBotMixin


@factory(dict)
def member():
    f.name = fake.name


class MemberTests(FactoryBotMixin, unittest.TestCase):  # or django.test.TestCase
    def test_build(self):
        self.assertTrue(build(member)["name"])
```

Under `python -m unittest` or `manage.py test`, list `FactoryBotMixin` before `TestCase` among a test case's bases, for what the plugin does: each test reseeds `fake` from its id, `setUpClass` and `setUpTestData` get a seed of their own, and each `persist_with` ends with the test or class that set it. A factory called by name is imported when first used, as in any script. Details: [Without pytest](guide.md#without-pytest).


## Mistakes it refuses

Each raises at definition or build, with a message that shows the fix. A clock or random call anywhere in a body, outside a lambda or def, warns with `FactoryWarning` instead: the body runs once, so every build shares the result. Details: [Gotchas](guide.md#gotchas), [Error messages](guide.md#error-messages).

| Mistake | Write instead |
|---|---|
| `f.name = fake.name()` | `f.name = fake.name`, or `lambda: fake.name(...)` |
| `f.created = datetime.now()` or `f.id = str(uuid4())` | `f.created = datetime.now`, or `f.id = lambda: str(uuid4())` |
| `f.author = build(author)` in a body | `f.author = association(author)` |
| `f.author_id = association.create(author)`, which would store the object | `f.author = transient(association.create(author))` and `f.author_id = lambda author: author.id` |
| `f.email = f.name + "@x.com"` | `f.email = lambda name: name + "@x.com"` |
| `build(book, author__name="Bea")` where `author` is no association, or a lambda that doesn't return the one `association()` it makes | `author=...`, the whole value; or give each other association its own attribute |
| `build(book, author__famous=True)`, where `famous` is a trait of `author` | `author=association(author, "famous")`, repeating the keywords its declaration passes |
| `build(user, admin=True)`, where `admin` is a trait | `build(user, "admin")` |
| `f.tags = [sequence(...)]` (a marker in a container) | its own attribute, `transient()` if the model shouldn't get it, and a lambda that takes it |
| `lambda name="x": ...` | `lambda name: ...` |
| `sequence(lambda title: ...)` | `sequence(lambda n, title: ...)` |
| A body that returns, or an unused `def` in it | `f.x = ...`, `@trait`, `@after_build` or `@after_create` |
| `user.build()` or `user.create_batch(3)` | `build(user)` or `create_list(user, 3)` |
| `build(user, nmae="Ann")` on a `dict` model | the declared name; to add a key, `{**build(user), "extra": 1}` |
| `factory.Faker("name")` and other factory_boy declarations | `fake.name`; see the [concept map](migrating-from-factory-boy.md#concept-map) |
| Defining a factory name twice, other than by reloading its module | another name, or `clear_factories()` first in a REPL |

No hint: calling a factory, `user()`, raises a bare `TypeError: 'Factory' object is not callable`. Write `create(user)` (factory_boy's `UserFactory()` created) or `build(user)`.
