# factory_bot guide

The manual. For the whole API on one page, read the [cheat sheet](https://github.com/dpep/py_factory_bot/blob/main/docs/cheatsheet.md) first; coming from factory_boy, the [migration guide](https://github.com/dpep/py_factory_bot/blob/main/docs/migrating-from-factory-boy.md). The samples build on each other, so earlier imports and models aren't repeated.

- [How a factory works](#how-a-factory-works)
- [The value rule](#the-value-rule)
- [Declaring attributes](#declaring-attributes)
- [Child factories](#child-factories)
- [Associations](#associations)
- [Strategies](#strategies)
- [Saving](#saving)
- [Faker](#faker)
- [Gotchas](#gotchas)
- [Organizing factories](#organizing-factories)
- [Test isolation](#test-isolation)
- [unittest and Django test runners](#unittest-and-django-test-runners)
- [Type checkers](#type-checkers)
- [Recipes](#recipes)
- [Logging](#logging)
- [Error messages](#error-messages)


## How a factory works

A factory body is a recipe card, not a meal. It runs once, at the `@factory` line, and writes down what each attribute should be. Every `build` cooks a fresh object from the card: it works out each attribute, then calls the model with them as keyword arguments.

```python
from factory_bot import build, f, factory, sequence


@factory(dict)
def user():
    f.name = "Ann"
    f.username = sequence(lambda n: f"user{n}")


assert build(user) == {"name": "Ann", "username": "user1"}
assert build("user", name="Bea") == {"name": "Bea", "username": "user2"}
```

The model is anything that takes keyword arguments: a class, a dataclass, `dict`, a Django or SQLAlchemy model, a function. `@factory` returns the factory; its name works anywhere the factory does, and names are global.

When several places set the same attribute, the most specific wins: overrides, then traits (the last listed wins), then a child factory, then its parent.

### Unknown overrides

A `dict` model takes only overrides the factory, its parents or its traits declare, since nothing else would catch a typo. To add another key, add it to the result: `{**build(user), "extra": 1}`. A `TypedDict` also takes its own keys.

Other models get every override, and reject what they don't take. Where nothing would reject a typo, in `attributes_for` and on a model that takes only `**kwargs`, an override one typo from a declared name (`frist_name` for `first_name`) is an error unless the model declares it as a field. To pass it anyway, declare it, or add it to `attributes_for`'s result.


## The value rule

A function is called on every build, with its parameters filled from the attributes of the same name; anything else is stored, and containers written in a body are copied. The rest is fine print.

- **Calling:** functions (defs, lambdas, methods, builtins like `datetime.now`, `functools.partial`) are called on every build, with each parameter that has no default filled from the attribute of the same name; a default on a parameter that names an attribute, in a def or lambda from the factory's module, is an error, since it would never be filled. Every other object is stored, classes, `Mock()` and callable instances included.
- **Copying:** lists, dicts, sets and tuples written in a body, their subclasses included, plus deques and bytearrays, are copied per build, nested ones too. Anything passed at build time is used as given, and called only if it's a Faker method like `fake.name`.
- **Markers:** a `sequence()`, `association()` or `transient()`, in a body or as an override, works only as an attribute's whole value, never inside a container or returned from a function. An `association()` called during a build isn't a marker: it builds right away.
- **factory_boy declarations:** `factory.Faker`, `SubFactory`, `LazyAttribute`, `post_generation`, `Trait` and the rest are an error wherever factory_bot takes a value, naming the factory_bot form to write instead. A factory_boy factory passed to `association()` still gets them, since factory_boy evaluates its own.

```python
from enum import Enum
from unittest.mock import Mock

from factory_bot import fake


class Status(Enum):
    ACTIVE = 1


client = Mock()


@factory(dict)
def person():
    f.first_name = fake.first_name  # a method: called per build
    f.email = lambda first_name: f"{first_name}@example.com".lower()
    f.username = lambda first_name: first_name.lower()  # sees the same first_name
    f.status = Status  # a class: stored
    f.client = client  # not a function: stored
    f.tags = ["new"]  # copied per build


someone = build(person)
assert someone["email"] == f"{someone['username']}@example.com"
assert someone["status"] is Status and someone["client"] is client
```

Each attribute is worked out at most once per build, so everything that depends on it sees the same value.


## Declaring attributes

**Sequences** count from 1, one step per build. The function gets the number first, then any attributes it names; a first parameter named after another attribute is an error, since it would get the number. Each sequence keeps its own count, an override doesn't use one up, and `reset_sequences()` restarts them all.

```python
@factory(dict)
def page():
    f.title = "Hello World"
    f.slug = sequence(lambda n, title: f"{title.lower().replace(' ', '-')}-{n}")


assert build(page)["slug"] == "hello-world-1"
assert build(page, title="About")["slug"] == "about-2"
```

**Traits** are named bundles of attributes, applied in the order listed.

```python
from datetime import datetime

from factory_bot import trait


@factory(dict)
def post():
    f.status = "draft"

    @trait
    def published():
        f.status = "published"
        f.published_at = datetime.now

    @trait
    def pinned():
        f.pinned = True


assert build(post, "published", "pinned")["status"] == "published"
assert build(post, "published", status="archived")["status"] == "archived"
```

**Transients** are inputs the model never sees. **Callbacks** get the object first, then any attributes they name, transients included. `@after_build` runs after the model is built; `@after_create` after it's saved.

```python
from factory_bot import after_build, transient


@factory(dict)
def badge():
    f.label = "new"
    f.loud = transient(False)

    @after_build
    def maybe_shout(badge, loud):
        if loud:
            badge["label"] = badge["label"].upper()


assert build(badge) == {"label": "new"}
assert build(badge, loud=True) == {"label": "NEW"}
```

Callbacks run parent first, then the child, then each trait in the order listed.


## Child factories

A child inherits its parent's model, attributes, traits, sequences and callbacks, and changes what it needs; it shares the sequences' counters, so building either one advances them. Declare it with `parent=`:

```python
@factory(dict)
def member():
    f.name = "Ann"
    f.role = "member"


@factory(parent=member)
def moderator():
    f.role = "moderator"


assert build(moderator) == {"name": "Ann", "role": "moderator"}
```

`@factory(OtherModel, parent=member)` switches model too.

`parent=` also takes a name, `@factory(parent="member")`, looked up when the child is first used. That's how a child in another module refers to its parent: see [Refer to factories by name](#refer-to-factories-by-name).


## Associations

`association(factory, *traits, **overrides)` makes another factory's object with the parent's strategy: `create` creates it first, so it's saved before the row that points at it, `build` builds it, and `attributes_for` leaves it out.

Each association makes its own objects, so two siblings that should share a parent get one each. To share it, derive one association from the other in a lambda: `f.task = lambda account: association(task, account=account)` below, or `f.template = lambda campaign: association(template, company=campaign.company)` to reach through one.

```python
from dataclasses import dataclass

from factory_bot import association, create


@dataclass
class Account:
    plan: str
    id: int | None = None

    def save(self):
        self.id = 1  # as a database would


@dataclass
class Task:
    title: str
    account: Account

    def save(self):
        pass


@factory(Account)
def account():
    f.plan = "free"


@factory(Task)
def task():
    f.title = "Write docs"
    f.account = association(account)


@dataclass
class Workspace:
    account: Account
    task: Task
    items: list

    def save(self):
        pass


@factory(Workspace)
def workspace():
    f.account = association(account, plan="pro")
    f.task = lambda account: association(task, account=account)
    f.item_count = transient(2)
    f.items = lambda item_count: [association(task) for _ in range(item_count)]


w = create(workspace)
assert w.task.account is w.account
assert len(w.items) == 2
shipped = create(workspace, task__title="Ship it")
assert shipped.task.title == "Ship it"
assert shipped.task.account is shipped.account
whole = create(workspace, task=create(task, title="Ship it"))
assert whole.task.account is not whole.account  # passed whole: its own account
```

`association()` called during a build, from a lambda or a callback, builds or creates right away with the parent's strategy. That's how an association takes overrides from other attributes (`task` above), and how the parent gets a list of them (`items`). Each child in such a list makes its own associations, so a child that points back at its parent gets a new one: use [Has-many](#has-many) there. Its overrides are used as given, as `build()`'s are: `name=fake.first_name` gives a name, but any other function is stored.

A deep key, `task__title="Ship it"`, sets an attribute of the association `task` makes: `f.task = association(...)`, or a lambda that returns the one `association(...)` it makes. Its traits and keywords stay, and so does what a lambda passed it, so the task above still gets the workspace's account. Deep keys nest to any depth, follow the parent's strategy like the association itself, and make `attributes_for` include the association. Anything else is an error saying what to write instead, most often the whole value, `task=...`.

A factory that is only built but needs saved rows, such as form data or an API payload made from ids, declares `association.create(...)`: it takes the same arguments, and creates the association whatever the parent's strategy. Deep keys and `<name>_id` work as for any association, and `attributes_for` leaves it out.

```python
@factory(dict)
def task_form():
    f.title = "Write docs"
    # created, though the form is only built
    f.account = association.create(account, plan="pro")


form = build(task_form, account__plan="free")
assert form["account"].plan == "free"
```

For its id rather than the object, declare the association transient and read the id in a lambda. Deep keys still reach it:

```python
@factory(dict)
def task_payload():
    f.title = "Write docs"
    f.account = transient(association.create(account))
    f.account_id = lambda account: account.id


payload = build(task_payload, account__plan="pro")
assert payload == {"title": "Write docs", "account_id": 1}
```

`f.account_id = association.create(account)` would store the `Account` itself. When the model has an `id` or `pk`, that's an error that shows this recipe, raised when the factory is defined, or at its first build if `account` is defined after it.

To replace one at build time:

- `account=acme` uses your object.
- `account=association(account, "enterprise")` makes one your way, from scratch: the declared traits and keywords don't apply.
- `account_id=7` skips the association and passes `account_id=7` to the model; anything that depends on `account` then raises. This works only for an attribute declared as `association(...)`, and assumes the foreign key is named `<association>_id`: always true in Django, a convention in SQLAlchemy.
- `account=None` makes none.

An object you pass whole skips the declaration, its keywords and what a lambda derives: `create(workspace, task=create(task, title="Ship it"))` gives the task an account of its own, not the workspace's. Ruby factory_bot users reach for this form; to change one attribute and keep the rest, use the deep key, `task__title="Ship it"`.


## Strategies

| | returns | `after_build` | saved | `after_create` | associations |
|---|---|---|---|---|---|
| `build` | the object | runs | no | no | built |
| `create` | the object | runs | yes | runs | created |
| `attributes_for` | a dict | no | no | no | left out unless you pass one or a deep key reaches it |

Every strategy takes `(factory, *traits, **overrides)`. `build_list(factory, n, ...)` and `create_list(factory, n, ...)` make `n` with the same traits and overrides. Transients never appear in a result.

`attributes_for` leaves out every association you don't pass or reach with a deep key, whether declared with `association(...)` or made and returned by a lambda. An attribute that reads one still gets it, built and never saved, or created for `association.create`. It returns Python objects (a `date` stays a `date`), so it suits a form or a constructor, not JSON.


## Saving

`create` saves with `obj.save()`, unless you call `persist_with`. A new Django row is saved with `save(force_insert=True)`, as `objects.create()` does, so a primary key already taken raises `IntegrityError`, and a `save()` override must accept `force_insert=` and pass it to one `super().save()` only. To save another way:

- `persist_with(fn)` calls `fn(obj)`.
- `persist_with(session)` adds each object to a SQLAlchemy `Session` or `scoped_session` and flushes, never commits. A SQLAlchemy session saves only SQLAlchemy models; another object with `add` and `flush`, such as a test double, gets every object. A callable object whose class doesn't define `add` and `flush`, such as a `Mock()`, is called as a function instead.
- `persist_with(None)` goes back to `obj.save()`.

Nothing can save an object with no `save()` that isn't a SQLAlchemy model, unless `persist_with` is set to something other than a SQLAlchemy session. `create` of one, such as a plain dataclass or a dict, is an error suggesting `build`. To create a plain dataclass, call `persist_with(fn)` at the top of `tests/conftest.py`, or in the fixture that owns your storage.

The most recent call wins. Under pytest, a `persist_with` lasts until the test or fixture that set it ends; one made at import, such as at the top of `conftest.py`, applies to every test. A class or an `async def` is an error, since calling it would save nothing. When a save fails, the error names the `persist_with` call that set it.

```python
from factory_bot import persist_with

saved = []
persist_with(saved.append)


@factory(dict)
def event():
    f.name = "launch"


create(event)
assert saved == [{"name": "launch"}]
persist_with(None)
```

`save(obj)` saves an object the way `create` would, so a callback can save a related object it made without a factory:

```python
from factory_bot import after_create, save


@factory(parent=event)
def launch():
    @after_create
    def announce(obj):
        save({"announced": obj["name"]})


persist_with(saved.append)
create(launch)
assert saved[-1] == {"announced": "launch"}
persist_with(None)
```

Inside a `persist_with` function, `save(obj)` saves with the `persist_with` of the next test or fixture out, else `obj.save()`. So a test or fixture can wrap the saving it inherits, like `super()`:

<!-- doctest: stamped -->
```python
# tests/test_events.py
import pytest

from factory_bot import create, persist_with, save


@pytest.fixture
def saved():  # stands in for your session fixture, which calls persist_with(session)
    rows = []
    persist_with(rows.append)
    return rows


@pytest.fixture
def stamped(saved):
    persist_with(lambda obj: (obj.update(stamped=True), save(obj)))


def test_stamped(saved, stamped):
    create("event")
    assert saved == [{"name": "launch", "stamped": True}]
```

Within one test or fixture, a later `persist_with` replaces the earlier one, so write a wrapper there as one function.


## Faker

`fake` is a shared [Faker](https://faker.readthedocs.io) instance. Assign a method without calling it for a new value every build; for arguments, use a lambda. Calling one in a body is an error, since it would freeze one value for every build.

```python
@factory(dict)
def profile():
    f.name = fake.name
    f.age = lambda: fake.random_int(min=18, max=90)


fake.seed(1234)
first = build(profile)
fake.seed(1234)
assert build(profile) == first
```

Under pytest, the plugin seeds `fake` for you. Outside pytest, `fake.seed(value)` makes the data reproducible; it also clears `fake.unique`. The plugin seeds only `fake`, so prefer `fake.random_element(...)` to `random.choice(...)`. `Faker.seed()`, on the class, seeds Faker's shared generator, not `fake`.

Calling `fake.seed()` in a test or function-scoped fixture keeps that seed for the rest of the test. In a module- or session-scoped fixture, the seed covers that fixture only, so whichever test sets it up gets the same data alone and in the suite. Reseeding resets the stream, so `fake.unique` values drawn in such a fixture may repeat in its tests.

`fake` speaks `en_US`. For another locale, ask by name: `fake["ja_JP"]` draws from `fake`'s seeded stream and shares `fake.unique`'s values, so seeding `fake` seeds it too. It's made once and kept, so a provider added to it stays.

```python
@factory(dict)
def customer():
    f.name = fake["ja_JP"].name
    f.address = fake["ja_JP"].address


fake.seed(1234)
first = build(customer)
fake.seed(1234)
assert build(customer) == first
```


## Gotchas

- **A body runs once.** `f.at = datetime.now()` is frozen at import; `f.at = datetime.now` is called per build. Calling `fake.x()`, `build()` or `create()` in a body is an error for this reason, and calling a clock or random function anywhere in a body outside a lambda or def, as in `f.at = datetime.now()`, `f.id = str(uuid4())` or `if random.random() < 0.5:`, warns with `FactoryWarning`. For one fixed value on purpose, compute it outside the body: `AT = datetime.now()`, then `f.at = AT`.
- **A body only declares.** Each `def` or `class` in it must be decorated (`@trait`, `@after_build`, `@after_create`), assigned (`f.email = email`), or used by the body or a lambda; anything else is an error naming it and its line, since it would be dropped. So is a body that returns a value.
- **`f` is write-only.** To use another attribute, take it as a parameter: `f.email = lambda first_name: ...`, not `f.first_name + ...`.
- **Objects are shared.** Only containers written in a body are copied. A model instance in a body is the same object in every build; build it in a lambda for a fresh one.
- **Keyword names.** `setattr(f, "from", "ann@example.com")` declares an attribute named like a Python keyword, but no lambda can take it as a parameter.


## Organizing factories

Give factories modules of their own, inside packages, and have them refer to each other by name. Then pytest, scripts and Django commands all find them with no setup.

### Where they go

One module per model, in a `factories` package inside a `tests` package:

```
pyproject.toml
myapp/
├── __init__.py
└── models.py
tests/
├── __init__.py
├── conftest.py
├── factories/
│   ├── __init__.py
│   ├── posts.py
│   └── users.py
└── test_users.py
```

In a project with several apps, give each app its own: `blog/tests/factories/posts.py`, with an `__init__.py` in `blog/`, `blog/tests/` and `blog/tests/factories/`.

The `__init__.py` files do the work. They give each module one name, `tests.factories.users` or `blog.tests.factories.posts`, whatever imports it: pytest, a script or a shell. So a factory looked up while pytest collects, in `parametrize` or a class body, is found, and two apps' `factories/posts.py` can't collide.

<!-- doctest: factories-module -->
```python
# tests/factories/users.py
from factory_bot import f, factory, fake, sequence, trait
from myapp.models import User


@factory(User)
def user():
    f.name = fake.name
    f.email = sequence(lambda n: f"user{n}@example.com")

    @trait
    def admin():
        f.is_admin = True
```

### Refer to factories by name

A factory uses another module's factory by name, `association("user")` or `@factory(parent="user")`, so factory modules never import each other and load in any order:

<!-- doctest: factories-posts -->
```python
# tests/factories/posts.py
from factory_bot import association, f, factory, fake
from myapp.models import Post


@factory(Post)
def post():
    f.title = fake.catch_phrase
    f.author = association("user")
```

A name is looked up when it's used: an association's when the post is built, a parent's when the child is first used. A name nothing defines is an error then, naming the factory that asked.

Tests call factories by name too: `create("post")`. Import a factory function for its type, since `build(user)` is typed as a `User` and `build("user")` as `Any`: `from tests.factories.users import user`.

### Under pytest

The plugin imports every `factories.py`, and every module in a `factories/` directory, under the rootdir, in every pytest-xdist worker. It skips what git ignores, so virtualenvs and scratch directories stay out (outside a git repo, it skips virtualenvs). A module that fails to import fails the run, naming the file; one that skips itself, with `pytest.importorskip`, is left out.

To choose the modules, list globs relative to the rootdir; an empty value turns discovery off:

<!-- skip-doctest -->
```toml
[tool.pytest.ini_options]
factory_bot_modules = ["**/tests/factories.py", "**/tests/factories/*.py"]
```

It runs once the tests are collected, and gives each module the name your tests would import it by: a module a test already imported keeps its name, and any other in a package gets its package path. A factory looked up while collecting is imported on the spot when its module is in a package Python can already import, and no `sys.path` entry lies inside that package.

Other layouts work, with limits. A module outside a package, such as `tests/factories.py` with no `tests/__init__.py`, is named by its path from the nearest directory on `sys.path`: with `tests/` there, as pytest's default import mode puts it for `tests/conftest.py`, it is `factories`, and `tests/factories/users.py` is `factories.users`. Its name isn't settled until collection finishes, since a directory pytest adds later could change it, so a lookup while collecting fails with an error naming the fix: the `__init__.py` files to create, or a conftest.py line importing the module under the name your tests use, such as `import factories`. Calling the factory inside a test or fixture also works. Discovery never changes `sys.path`, so a module no `sys.path` entry reaches is left out, and a lookup of one of its factories is an error naming the `pythonpath` line to add, such as `pythonpath = ["tests"]` under `--import-mode=importlib`. For a subset of tests to reach the same modules as the whole suite, keep `tests/` on `sys.path` either way: set `pythonpath = ["tests"]`, or under the default import mode keep a `tests/conftest.py`. Two modules that would get one name, such as two apps' `tests/factories.py`, fail the run, listing the `__init__.py` files that give each a name of its own.

`pytest --factories` lists every factory registered once the tests are collected, then exits without running them. Each line gives a factory, its parent if it has one, and where it's defined, relative to the rootdir. With `-v`, each factory's own attributes, traits and callbacks are indented under it: attributes on one line in declaration order, marked `name (transient)`, `name (association to factory)` or `name (association.create to factory)`. A child shows only what it adds to its parent. For the layout above, `pytest --factories -v` prints:

<!-- doctest: factories-listing -->
```text
post  tests/factories/posts.py:6
    title, author (association to user)
user  tests/factories/users.py:6
    name, email
    trait admin  tests/factories/users.py:11
        is_admin
```

A factory defined inside a fixture or test registers only when that code runs, so it isn't listed. The listing is for reading and grepping; its format may change.

### In scripts and commands

Outside pytest, in a seed script, a Django management command, a shell or `manage.py test`, `create("user")` needs no setup. The first lookup of a name that isn't registered reads the factory modules' source under the project's directory, without importing them, and imports each with a top-level `def user` under a decorator, so two modules that define it are an error, as under pytest. The factory's associations and parent load the same way when they're used. If no file defines the name that way, every one is imported, skipping any that fails to import, and a factory still missing is an error naming what was searched and each module skipped, with why. The factory modules are the ones the plugin imports: `factories.py` and `factories/*.py`, or the globs `factory_bot_modules` sets in a pytest config file in the project's directory; empty turns the lookup off.

The project's directory is found from the working directory as pytest finds its rootdir: the nearest directory at or above it holding a pytest config file with a pytest section, else the nearest holding `.git`, `pyproject.toml` or `manage.py`. Run scripts and commands from inside the project: a script run from elsewhere gets a lookup error that names the directory to run it from. The project's directory must be on `sys.path` for the package names to resolve. `python manage.py` and `python -m`, run from it, put it there. `python scripts/seed.py` doesn't: it puts `scripts/` there instead, and every lookup fails, saying to run `python -m scripts.seed` from the project's directory, or to put that directory on `sys.path`, as `PYTHONPATH=.` does.

A seed script:

<!-- skip-doctest -->
```python
# scripts/seed.py: from the project's directory, python -m scripts.seed
from factory_bot import create, create_list

ann = create("user", name="Ann")
create_list("post", 3, author=ann)
print(f"Created {ann.name} and 3 posts")
```

A Django management command, in the multi-app layout:

<!-- skip-doctest -->
```python
# blog/management/commands/seed.py: python manage.py seed
from django.core.management.base import BaseCommand

from blog.models import Author
from factory_bot import create_list


class Command(BaseCommand):
    help = "Fill the dev database with sample posts."

    def handle(self, *args, **options):
        Author.objects.all().delete()  # and their posts; sequences restart at 1 each run
        posts = create_list("post", 5)
        self.stdout.write(f"Created {len(posts)} posts")
```

Sequences restart at 1 in every process, so rerunning a seed against a database that kept the last run's rows collides on any unique column a `sequence()` fills: `author1@example.com` again. Delete those rows first, as the command does, or fill unique columns with fake values, `f.email = fake.unique.email`, which outside pytest differ from run to run. With SQLAlchemy, call `persist_with(session)` first and commit at the end, since `create` only flushes.

A factory module that a lookup or `discover()` imports draws its import-time `fake` values, at module level or in a class body, from a stream seeded by its path from the project's directory, or `discover()`'s root, and a module it imports, such as a helper, draws from that same stream. So a factory module's values match pytest's when the rootdir is that directory; a helper's don't, since under pytest it has a stream of its own.

To import every factory module at once, as `lint()` and other checks over the whole registry need, or modules outside the default globs, call `discover(root=BASE_DIR)`, or `discover("shop/tests/factories.py", root=BASE_DIR)`. It returns their names, and importing them again does nothing.

### Defining and reloading

Define factories at module level, not in tests or fixtures: names are global, and defining one twice is an error. To redefine one in a REPL, call `clear_factories()` first. Reloading a module, with `importlib.reload()` or IPython's autoreload, redefines its factories, and a child in a module that wasn't reloaded uses the reloaded parent. A reload also restarts the module's sequences at 1, so a `create` in a shell after autoreload can hit a unique constraint on a row saved before the reload.


## Test isolation

The pytest plugin:

- **Reseeds `fake`** for every test and every fixture, at any scope, from the run's seed and its id (which depends on pytest's rootdir: with no `pyproject.toml` or `pytest.ini`, it moves with the directory you run from). Each gets the same fake data alone, in the suite, in any order or under pytest-xdist, except sequence numbers, which keep counting. With pytest-randomly, each run picks a new seed, and `--randomly-seed=N` replays it. Values a module of your project makes while it's imported, at module level, in a class body or in `parametrize`, come from a stream seeded by its path relative to the rootdir, whoever imports it first: discovery, a conftest.py, a test module, another plugin's hook such as pytest-django's `django.setup()`, or an xdist worker. A factory module gets the same values in a script that looks a factory up by name or calls `discover()` (see [In scripts and commands](#in-scripts-and-commands)). They don't change with the seed, since conftest.py files are imported before pytest-randomly picks it. A module imported while pytest loads plugins, such as by a plugin passed with `-p`, is imported before this starts, and its values aren't seeded.
- **Leaves sequences counting** across tests, unless you ask. Restarting them makes two tests both create `user1`, which collides when rows survive between tests. If every test rolls back, and no module or session fixture creates rows, turn it on:

  ```toml
  [tool.pytest.ini_options]
  factory_bot_reset_sequences = true
  ```

  The header shows the setting: `factory_bot: seed=0, reset_sequences=off`. Either way, don't assert on a sequence value; pass the value you assert on as an override.
- **Ends each `persist_with`** with the test or fixture that set it.

Database rows are your test framework's job: Django's `TestCase` and the SQLAlchemy fixture below roll back.

`pytest -p no:factory_bot` turns the plugin off, and all three go with it: `fake` isn't reseeded, and a fixture's `persist_with` outlives the fixture, so later tests save through it. Without the plugin, undo it in the fixture's teardown with `persist_with(None)`.


## unittest and Django test runners

Under `python -m unittest` or Django's `manage.py test`, list `FactoryBotMixin` before `TestCase` among a test case's bases. It gives the plugin's guarantees: each test reseeds `fake` from its id, so it gets the same data alone, in the suite and in any order; `setUpClass`, and with it Django's `setUpTestData`, gets a seed of its own; and a `persist_with` ends with the test, or the class, that set it.

<!-- doctest: unittest-mixin -->
```python
import unittest

from factory_bot import FactoryBotMixin, create, f, factory, fake, persist_with


@factory(dict)
def event():
    f.name = fake.catch_phrase


class EventTests(FactoryBotMixin, unittest.TestCase):
    def setUp(self):
        self.saved = []
        persist_with(self.saved.append)  # ends with the test

    def test_create(self):
        self.assertIn(create(event), self.saved)
```

With Django, it goes before Django's `TestCase`:

<!-- doctest: django-mixin -->
```python
from blog.models import Author
from django.test import TestCase

from factory_bot import FactoryBotMixin, create, f, factory, fake


@factory(Author)
def author():
    f.name = fake.name


class AuthorTests(FactoryBotMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = create(author)  # the same name alone or in the suite

    def test_saved(self):
        self.assertEqual(Author.objects.get().name, self.author.name)
```

Listing it after `TestCase` is an error, since `TestCase` would run the tests without it. Under pytest it does the same, so a test gets the same data under either runner; its seed is the test's id, so `--randomly-seed` doesn't change it. Sequences keep counting across tests, as under pytest.

A factory called by name is imported the first time a test uses it, as in a script (see [In scripts and commands](#in-scripts-and-commands)), and its module's import-time fake values come from a stream seeded by its path, so they don't depend on which test was first.


## Type checkers

`@factory(User)` returns a `Factory[User]`, so `build(user)`, `create(user)` and `build_list(user, 3)` are typed. A name gives `Any`.

```python
@dataclass
class Member:
    name: str


@factory(Member)
def typed_member():
    f.name = "Ann"


m: Member = build(typed_member)
```

- Use a name where no handle is in reach: a factory in another factory module, or defined later in the file.
- A pytest fixture named `user` shadows an imported `user` factory. Import the module, `from tests.factories import users`, and write `build(users.user)`.
- Overrides and injected parameters aren't type-checked: `build(typed_member, name=3)` and a lambda returning the wrong type pass the checker, and the model gets what it's given.
- mypy `--strict` wants annotations on bodies, traits and callbacks: `def user() -> None:`, and each callback parameter typed.
- pyright strict reports a lambda's injected parameters as untyped. Where that matters, use an annotated `def`, injected the same way:

```python
from typing import Any


@factory(dict)
def contact() -> None:
    f.first_name = "Ann"

    def email(first_name: str) -> str:
        return f"{first_name.lower()}@example.com"

    f.email = email

    @after_build
    def stamp(contact: dict[str, Any], first_name: str) -> None:
        contact["greeting"] = f"Hi {first_name}"


assert build(contact)["email"] == "ann@example.com"
```


## Recipes

### Has-many

When each child row holds the key to its parent, the parent must be saved first. A transient count and an `after_create` callback create the children afterwards:

```python
from dataclasses import field

from factory_bot import after_create, create_list


@dataclass
class Author:
    name: str
    books: list = field(default_factory=list)

    def save(self):
        pass


@dataclass
class Book:
    title: str
    author: Author

    def save(self):
        self.author.books.append(self)  # stands in for the ORM's back-reference


@factory(Book)
def book():
    f.title = fake.catch_phrase
    f.author = association("author")


@factory(Author)
def author():
    f.name = fake.name
    f.book_count = transient(0)

    @after_create
    def add_books(author, book_count):
        create_list(book, book_count, author=author)

    @trait
    def prolific():
        f.book_count = 10


assert len(create(author, book_count=3).books) == 3
assert len(create(author, "prolific").books) == 10
```

`after_create` doesn't run on `build`, so a built author has no books. When the parent holds the list instead, call `association()` in a lambda, as `items` does in [Associations](#associations).

### Django many-to-many

Django won't take a many-to-many field in the constructor, or set one before the row has a primary key. Make it a transient, and set it after the save:

<!-- doctest: django-m2m -->
```python
from blog.models import Article, Tag

from factory_bot import after_create, create, f, factory, sequence, transient


@factory(Tag)
def tag():
    f.name = sequence(lambda n: f"tag{n}")


@factory(Article)
def article():
    f.title = "Hello"
    f.tags = transient(())

    @after_create
    def add_tags(article, tags):
        article.tags.set(tags)


article_ = create(article, tags=[create(tag), create(tag)])
assert article_.tags.count() == 2
```

### Django passwords

Set the plain password and hash it with `set_password` in an `after_build`, which runs before `create` saves. Callers pass `password=`, and `user._password` holds the plain password, as Django's own `set_password` leaves it, on `build` too.

<!-- doctest: django-passwords -->
```python
from django.contrib.auth.models import User

from factory_bot import after_build, build, create, f, factory, sequence


@factory(User)
def user():
    f.username = sequence(lambda n: f"user{n}")
    f.password = "correct horse battery staple"

    @after_build
    def hash_password(user):
        user.set_password(user.password)


assert build(user, password="hunter2")._password == "hunter2"
saved = create(user, password="hunter2")
assert User.objects.get(pk=saved.pk).check_password("hunter2")
```

Django's hashers are slow on purpose. In test settings, use a fast one: `PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]`.

### Django auto_now_add and auto_now

Django overwrites a `created_at` declared `auto_now_add` (or `auto_now`) on save, whatever you pass. Take it as a transient, and write it with an `update()` after the save, which skips them:

<!-- doctest: django-auto-now -->
```python
from datetime import UTC, datetime

from blog.models import Note

from factory_bot import after_create, create, f, factory, transient


@factory(Note)
def note():
    f.body = "Hello"
    f.created_at = transient(None)

    @after_create
    def backdate(note, created_at):
        if created_at is not None:
            type(note).objects.filter(pk=note.pk).update(created_at=created_at)
            note.created_at = created_at


old = create(note, created_at=datetime(2020, 1, 1, tzinfo=UTC))
assert Note.objects.get(pk=old.pk).created_at.year == 2020
```

### SQLAlchemy fixtures

This fixture joins the test's session to an outer transaction that's rolled back, SQLAlchemy's own recipe plus one `persist_with` line. A test that calls `session.commit()` is rolled back too. On SQLite, that takes SQLAlchemy's [pysqlite savepoint workaround](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#serializable-isolation-savepoints-transactional-ddl), `sqlite_savepoints` below; other databases skip it.

<!-- doctest: sqlalchemy-fixtures -->
```python
# tests/conftest.py
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from factory_bot import persist_with
from myapp.models import Base


@pytest.fixture(scope="session")
def engine():
    engine = create_engine("sqlite://")  # your test database
    if engine.dialect.name == "sqlite":
        sqlite_savepoints(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def sqlite_savepoints(engine):
    @event.listens_for(engine, "connect")
    def no_implicit_begin(dbapi_connection, connection_record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def explicit_begin(connection):
        connection.exec_driver_sql("BEGIN")


@pytest.fixture
def session(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        persist_with(session)  # undone when the fixture ends (by the pytest plugin)
        yield session
        session.close()
        transaction.rollback()
```

With `MappedAsDataclass` models, a field declared `init=False` isn't a constructor argument, so set it in an `after_build` callback.

### Checking every factory

`lint()` creates every factory once, then once with each of its traits, and returns the calls it made: `["create('user')", "create('user', 'admin')", ...]`. A factory whose object nothing can save ([Saving](#saving)), such as a dict, is checked with `build` instead and listed, or reported when it fails, as `build('payload')`.

Creating catches what only the database sees: a check constraint, a `save()` override or signal that raises, a NOT NULL column left unset that has no default, and a unique column that two rows share, once lint has created a second. Django fills an unset `CharField` with `''`, so leaving one out passes until a unique constraint meets the second `''`. Django's test teardown then checks deferred foreign keys, naming the table and row. If any fail, it raises one `LintError` listing them:

<!-- doctest: lint-error -->
```
LintError: lint: 3 of 5 builds failed:
  create('guest', 'vip'): ZeroDivisionError: division by zero (while building factory 'guest', attribute 'discount' (tests/factories.py:14))
  create('ghost'): FactoryError: Factory 'ghost': 'name' depends on 'nmae', which is not defined. Did you mean 'name'? (tests/factories.py:20)
  create('ghost', 'vip'): FactoryError: Factory 'ghost': 'name' depends on 'nmae', which is not defined. Did you mean 'name'? (tests/factories.py:20)
```

Each line names the factory the error happened in, so a unique collision reached through `loan` says `while saving factory 'book'`. When the column is one the factory gives the same value every build, the line ends with the fix, as `create()`'s error does: `Factory 'book': attribute 'isbn' (tests/factories.py:9) is the same for every book, and another row already has it, so the unique constraint on library_book.isbn refuses it. Make it unique per object: f.isbn = sequence(lambda n: f"978{n}")`. Each call runs in a savepoint of the test's open transaction, so a row the database rejects fails that call alone. A SQLAlchemy session's transaction counts once the session has begun, or from the start with the [fixture above](#sqlalchemy-fixtures). When every call fails as a `create`, none with a `FactoryError`, and there is no open test transaction, the message ends by suggesting `lint(strategy="build")`, for a test with no database.

A script can act on its `failures` instead of the text. Each has the `call`, its `factory` and `traits`, the `error`, and the `location`: the `file:line` of the attribute or callback that failed, or `None` when the model rejected the call.

A typo in a lambda or callback surfaces only when something runs it: one in a trait nobody applies never does, and one in an `after_create` callback waits for the first `create`. `lint()` runs them all, so keep it in a test. With no factories registered, it raises rather than check nothing.

Its builds are real: they save rows and use up sequence numbers. Run it inside your rollback, or pass `strategy="build"` to check without a database:

<!-- doctest: lint-tests -->
```python
# tests/test_factories.py
from factory_bot import lint


def test_factories(session):
    lint()
```

With pytest-django, the `django_db` mark gives it the database:

<!-- skip-doctest -->
```python
# tests/test_factories.py
import pytest

from factory_bot import lint


@pytest.mark.django_db
def test_factories():
    lint()
```


## Logging

To see what a test built, turn on DEBUG logging:

```
pytest --log-level=DEBUG                         # in a failing test's "Captured log" section
pytest -o log_cli=true --log-cli-level=DEBUG     # live, for every test
```

The `factory_bot` logger writes one line per object built, with associations indented under their parent:

<!-- skip-doctest -->
```
create user ['admin'] overrides=[email] 60µs saved by persist_with(session) (tests/conftest.py:12)
  create account 9µs saved by persist_with(session) (tests/conftest.py:12)
```

Each line gives the strategy, the factory, its traits, the names of overridden attributes (never their values), any sequence numbers, the time taken, and for `create`, what saved it: the `persist_with` call site, or `obj.save()`. A build that raises logs nothing; the exception's notes carry that context instead. It's standard `logging`, with no flag of its own, so `--log-level=DEBUG` shows other libraries' DEBUG lines too; add a logging filter if they get in the way.


## Error messages

Every `FactoryError` names the factory it happened in, and most say how to fix it. An exception from your model or your functions keeps its type and gains notes naming the factory, the attribute and its line.

Some point at a section here:

| You see | Read |
|---|---|
| `'tags' is a many-to-many field: declare it transient(()) and set it in @after_create` | [Django many-to-many](#django-many-to-many) |
| A Django `created_at` holds the save time, not the value you passed | [Django auto_now_add and auto_now](#django-auto_now_add-and-auto_now) |
| `def helper (...) is never used inside def user`, or `def user returned ...` | [Gotchas](#gotchas): a body only declares |
| `f.created = datetime.now() runs once, when the factory is defined` | [Gotchas](#gotchas): a body runs once |
| `'frist_name' is not an attribute of this factory. Did you mean 'first_name'?` | [Unknown overrides](#unknown-overrides) |
| `... is a factory_boy declaration, which factory_bot would store as the value` | [Migrating from factory_boy](https://github.com/dpep/py_factory_bot/blob/main/docs/migrating-from-factory-boy.md#when-factory_boy-habits-error) |

