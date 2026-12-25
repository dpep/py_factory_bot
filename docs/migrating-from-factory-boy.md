# Migrating from factory_boy

factory_bot covers what factory_boy does: factories, sequences, traits, associations and callbacks. Both libraries run in one suite, so factories and call sites move one at a time, in any order. Start with the [concept map](#concept-map); the [cheat sheet](https://github.com/dpep/py_factory_bot/blob/main/docs/cheatsheet.md) has the whole API on one page. The samples build on each other.

- [What you get](#what-you-get)
- [Concept map](#concept-map)
- [A factory, translated](#a-factory-translated)
- [Call sites](#call-sites)
- [When factory_boy habits error](#when-factory_boy-habits-error)
- [Recipes](#recipes)
- [Migrating gradually](#migrating-gradually)
- [Not supported yet](#not-supported-yet)


## What you get

- **Typed results.** `@factory(Author)` returns a `Factory[Author]`, so `build(author)` is an `Author`.
- **One value rule instead of declaration classes.** A function is called on every build, with its parameters filled from the attributes of the same name; a container is copied. That covers `LazyAttribute`, `LazyFunction`, `SelfAttribute`, `Faker`, `Dict` and `List`.
- **Callbacks read transients by name.** `def add_groups(user, groups)` gets the `groups` transient.
- **Associations follow the strategy everywhere**, even called from a lambda, a comprehension or a callback; `author_id=7` skips one.
- **The same fake data alone or in the suite.** The plugin reseeds `fake` per test and fixture, and follows [pytest-randomly](https://github.com/pytest-dev/pytest-randomly)'s `--randomly-seed`.
- **SQLAlchemy ids right away.** `persist_with(session)` adds and flushes, never commits.
- **`lint()`** creates every factory and trait, builds those nothing can save, and reports every failure at once.
- **Errors that point at the fix**, naming the factory, the attribute and its line.

Most of that in one sample:

```python
from dataclasses import dataclass, field

from factory_bot import association, build, create, f, factory, fake, lint, transient

saved = []


class Model:
    id = None

    def save(self):  # stands in for your ORM
        saved.append(self)
        self.id = len(saved)


@dataclass
class Author(Model):
    name: str
    email: str
    tags: list


@dataclass
class Book(Model):
    title: str
    author: Author | None = None
    author_id: int | None = None


@dataclass
class Shelf(Model):
    books: list


@factory(Author)
def author():
    f.name = fake.name  # a function: called on every build
    f.email = lambda name: f"{name.split()[-1].lower()}@example.com"  # reads name
    f.tags = []  # a container: copied per build


@factory(Book)
def book():
    f.title = fake.catch_phrase
    f.author = association(author)


@factory(Shelf)
def shelf():
    f.size = transient(2)
    f.books = lambda size: [association(book) for _ in range(size)]


ann = create(author, name="Ann Lee")  # typed as Author
assert ann.email == "lee@example.com" and ann.id

assert build(book).author.id is None  # build builds the association
assert create(book).author.id  # create saves it first
assert build(book, author_id=7).author is None  # author_id= skips it
assert all(b.author.id for b in create(shelf, size=3).books)

lint()
```

A mistyped parameter name fails like this:

<!-- doctest: usrname -->
```
FactoryError: Factory 'user': 'email' depends on 'usrname', which is not defined. Did you mean 'username'? (tests/factories.py:24)
```


## Concept map

| factory_boy | factory_bot |
|---|---|
| `class UserFactory(Factory)` with `Meta.model = User` | `@factory(User)` on `def user():` |
| `Meta.model = "events.EventInterest"`, a string | `@factory(EventInterest)`: import the model, since factory_bot takes the class itself; given the string, it shows the import |
| `DjangoModelFactory` | `@factory(Model)`: `create` inserts with `save(force_insert=True)`, as `objects.create()` did, so a model's `save()` override must accept `force_insert=` |
| `SQLAlchemyModelFactory`, `sqlalchemy_session` | `persist_with(...)` in a fixture, or in a `TestCase`'s `setUp`, matching the persistence below |
| `sqlalchemy_session_persistence = None`, the default | `persist_with(session.add)` |
| `sqlalchemy_session_persistence = "flush"` | `persist_with(session)` |
| `sqlalchemy_session_persistence = "commit"` | `persist_with(lambda o: (session.add(o), session.commit()))` |
| `sqlalchemy_session_factory` | `persist_with(fn)`, where `fn` looks up the session and saves |
| `_create` override | `persist_with(fn)`, shared by every factory. Inside `fn`, `save(obj)` is `super()._create`: it saves the way the enclosing fixture's `persist_with` does, else `obj.save()` |
| `_build` override, custom constructor | the model is any callable: `@factory(make_user)` |
| `_adjust_kwargs` | a lambda per attribute |
| subclass | `@factory(parent=user)`, or `@factory(Admin, parent=user)` |
| `Meta.abstract = True` | a parent factory with `dict` as its model; its callbacks run on the child's model too |
| `Sequence(lambda n: ...)` | `sequence(lambda n: ...)`, counting from 1 |
| `LazyAttributeSequence(lambda o, n: ...)` | `sequence(lambda n, username: ...)` |
| `LazyAttribute(lambda o: o.username)`, `@lazy_attribute` | `lambda username: ...`, or a `def` assigned to `f` |
| `LazyFunction(datetime.now)` | `datetime.now` |
| a function as the value, `formatter = format_name` | `lambda: format_name`: a bare function is called |
| `SelfAttribute("author.name")` | `lambda author: author.name` |
| `SelfAttribute("..language")` inside a `SubFactory` | the parent passes it: `f.author = lambda language: association(author, country=language)` |
| `Faker("name")` | `fake.name` |
| `Faker("email", domain="corp.example")` | `lambda: fake.email(domain="corp.example")` |
| `Faker("name", locale="ja_JP")` | `fake["ja_JP"].name`, seeded with `fake` |
| `fuzzy.FuzzyChoice(xs)`, `fuzzy.FuzzyInteger(1, 9)` | `lambda: fake.random_element(xs)`, `lambda: fake.random_int(1, 9)` |
| `Dict({...})`, `List([...])` | a plain dict or list |
| `List([SubFactory(AddressFactory)])` | `lambda: [association(address)]`: an association inside a container builds only in a function |
| `django.FileField(data=b"...")` | `lambda: ContentFile(b"...", name="example.dat")`. For `file__data=` call sites, `f.file_data = transient(b"...")` and `f.file = lambda file_data: ContentFile(file_data, name="example.dat")`, then pass `file_data=` |
| `class Params` values, `Meta.exclude` | `transient(value)` |
| `Params` with `Trait(...)` | `@trait` |
| `Meta.rename = {"from_": "from"}` | `setattr(f, "from", ...)`. If call sites pass `from_=`, keep the name with `f.from_ = transient(...)` and `setattr(f, "from", lambda from_: from_)` |
| `SubFactory(AuthorFactory, name="Ann")` | `association(author, name="Ann")` |
| `post_generation`, `RelatedFactory`, `RelatedFactoryList`, `Iterator`, `Maybe` | [Recipes](#recipes) |
| `UserFactory()`, `UserFactory.create()` | `create(user)` |
| `PayloadFactory()` on a plain `Factory` or `DictFactory`, which never saves | `build(payload)` |
| `UserFactory.build()` | `build(user)` |
| `UserFactory.stub()`, `factory.build(dict, FACTORY_CLASS=UserFactory)` | `attributes_for(user)` |
| `build_batch`, `create_batch` | `build_list`, `create_list` |
| `generate(strategy)`, `simple_generate(creating)` | call `build` or `create`: `(create if creating else build)(user)` |
| `reset_sequence()` | `reset_sequences()`, which restarts them all |
| `factory.random.reseed_random(n)` | `fake.seed(n)`; under pytest, the plugin seeds for you |
| `django_get_or_create` | [get_or_create](#get_or_create) |
| `mute_signals`, pytest-factoryboy | [Recipes](#recipes) |


## A factory, translated

A typical factory_boy factory:

<!-- skip-doctest -->
```python
import factory


class AccountFactory(factory.Factory):
    class Meta:
        model = Account

    plan = "free"


class UserFactory(factory.Factory):
    class Meta:
        model = User

    class Params:
        domain = "example.com"
        admin = factory.Trait(is_staff=True, is_superuser=True)

    username = factory.Sequence(lambda n: f"user{n}")
    first_name = factory.Faker("first_name")
    email = factory.LazyAttribute(lambda o: f"{o.username}@{o.domain}")
    joined_at = factory.LazyFunction(datetime.now)
    account = factory.SubFactory(AccountFactory)

    @factory.post_generation
    def groups(self, create, extracted, **kwargs):
        if create and extracted:
            self.groups.extend(extracted)


UserFactory(admin=True, domain="corp.example", groups=["editors"])
```

The same in factory_bot:

```python
from datetime import datetime

from factory_bot import after_create, sequence, trait


@dataclass
class Account(Model):
    plan: str


@dataclass
class User(Model):
    username: str
    first_name: str
    email: str
    joined_at: datetime
    account: Account
    is_staff: bool = False
    is_superuser: bool = False
    groups: list = field(default_factory=list)


@factory(Account)
def account():
    f.plan = "free"


@factory(User)
def user():
    f.domain = transient("example.com")
    f.username = sequence(lambda n: f"user{n}")
    f.first_name = fake.first_name
    f.email = lambda username, domain: f"{username}@{domain}"
    f.joined_at = datetime.now
    f.account = association(account)
    f.groups = transient(())

    @trait
    def admin():
        f.is_staff = True
        f.is_superuser = True

    @after_create
    def add_groups(user, groups):
        user.groups.extend(groups)


u = create(user, "admin", domain="corp.example", groups=["editors"])
assert u.email == "user1@corp.example" and u.is_superuser
assert u.groups == ["editors"] and u.account.id
```

`Params` values become transients, the trait is called by name, and `post_generation` becomes an `after_create` callback that takes the transient. A transient can share a field's name: the model never sees it, and the callback sets the field.


## Call sites

Most of a migration is call sites. These change meaning, not just spelling:

| factory_boy | factory_bot | Why |
|---|---|---|
| `UserFactory()` | `create(user)` | Calling a factory_boy class creates. A factory_bot factory isn't callable. |
| `UserFactory(admin=True)` | `create(user, "admin")` | Traits are positional names. `admin=True` is an override, passed to the model. |
| `BookFactory(author__verified=True)`, `verified` a trait of the author | `create(book, author=association(author, "verified"))` | A deep key sets an attribute, as `author__name="Bea"` does unchanged. Passing the whole association replaces the declared one: repeat its keywords, and anything it took from the parent. |
| `PayloadFactory(quote="q")`, a `DictFactory` with no `quote` | declare `f.quote` | A key the factory doesn't declare is an error, where `DictFactory` took any key. |
| `user0`, `user1`, ... | `user1`, `user2`, ... | Sequences count from 1, and an override doesn't use up a number. |
| `UserFactory(first_name=factory.Faker("first_name"))` | `create(user, first_name=fake.first_name)` | A Faker method passed at build time is called, as in a body; any other function is stored. The same holds for an `association()` called in a lambda. |
| `factory.build(dict, FACTORY_CLASS=BookFactory)` | `attributes_for(book)` | Associations are left out unless you pass one. |
| `DjangoModelFactory` saves again after `post_generation` | `create` saves once, before `after_create` | Call `save(obj)` in the callback if it changes saved fields: it saves the way `create` does, under any `persist_with`. |
| `SQLAlchemyModelFactory` only adds by default | `persist_with(session)` flushes | Ids, and constraint errors, appear at `create()`. Match the old persistence ([Concept map](#concept-map)): flushing where it only added, or where it committed, breaks tests that look unrelated (NOT NULL keys, naive datetimes after a reload). |

```python
assert create(user, "admin").is_staff
assert build(book, author__name="Bea").author.name == "Bea"
assert isinstance(build(user, first_name=fake.first_name).first_name, str)
```

### Names that collide

| Trap | What happens | Fix |
|---|---|---|
| `user = create(user)` in a function | `UnboundLocalError`: the local hides the factory in the whole function. | Call through the module, `import factories` and `create(factories.user)`, or by name, `create("user")`. |
| `author = SubFactory(as_factory_boy(author))` in a function | `UnboundLocalError`, for the same reason. In a class body the line works: it reads the module's `author`. | `as_factory_boy("author")`, or `factories.author`. |
| A local or parameter named `build` or `create` | It hides factory_bot's function. | `import factory_bot`, then `factory_bot.create(...)`. |
| A model named like a DSL function, as `Build` | `def build():` names the factory `build`, which hides factory_bot's `build`. | The factory takes the function's name, so pick another: `@factory(Build)` on `def ci_build():`. |
| A pytest fixture named like a factory | The fixture hides the factory in its module. | The same. In a class body, `as_factory_boy("post")`. |
| `post_generation`'s `create` parameter | It hides factory_bot's `create`. | Rename it: `def groups(obj, creating, extracted, **kwargs)`, then `(create if creating else build)(...)`. |
| `import factory` and `from factory_bot import factory` in one module | The later import rebinds `factory`, breaking the old classes or the new decorator. | `import factory as factory_boy` while both live there, and `factory_boy.Factory` in the old classes. |
| `import factory as factory_boy`, then `import factory.fuzzy` | The second import binds `factory` to factory_boy again. | `from factory import fuzzy`, or alias factory_bot instead: `import factory_bot as fb`. |
| A module-level `fake = Faker()` | It hides factory_bot's `fake`. | Delete it: factory_bot's is seeded per test. |

```python
import factory as factory_boy

import factory_bot
from factory_bot import as_factory_boy


@dataclass
class Build(Model):
    status: str


@factory(Build)
def ci_build():
    f.status = "queued"


class BlurbFactory(factory_boy.Factory):
    class Meta:
        model = Book

    title = "Dune"
    author = factory_boy.SubFactory(as_factory_boy(author))  # the module's author


def latest(build=None):  # this build hides factory_bot's
    return factory_bot.build(ci_build)


assert latest().status == "queued"
assert BlurbFactory.build().author.name
```


## When factory_boy habits error

| You wrote | You see | Write instead |
|---|---|---|
| `SubFactory(post)`, `post` a factory_bot factory | `ValueError: A factory= argument must receive either a class or the fully qualified path to a Factory subclass; got <Factory 'post'> instead.` | `SubFactory(as_factory_boy(post))` ([Migrating gradually](#migrating-gradually)) |
| `factory.build(dict, FACTORY_CLASS=post)` | `TypeError: issubclass() arg 1 must be a class` | `attributes_for(post)`, or `FACTORY_CLASS=as_factory_boy(post)` when `post`'s model is a class |
| `class Meta` in a body | `class Meta (...) does nothing inside def post` | `@factory(Post)`, and `persist_with(...)` for saving |
| `class Params` in a body | `class Params (...) does nothing inside def post` | `f.x = transient(default)`, and `@trait` for each `Trait` |
| a `post_generation` def in a body | `def tags (...) is never used inside def post` | `@after_create`, with its input as a transient ([post_generation](#post_generation)) |
| `f.title = factory.Faker("sentence")` | `f.title = factory.Faker('sentence') is a factory_boy declaration` | `f.title = fake.sentence` |
| `post()` | `TypeError: 'Factory' object is not callable` | `create(post)` |
| `post.build()` | `Call build(post), not post.build()` | `build(post)` |

The first two errors are factory_boy's own, raised when it meets a factory_bot factory where it expects a class.


## Recipes

### post_generation

Make the input a transient, and read it in a callback. Instead of checking `create`, pick the callback: `@after_build` runs on both strategies, `@after_create` only after a save. Each `**kwargs` key (`groups__admin=True`) becomes its own transient. [A factory, translated](#a-factory-translated) has the full pattern.

When the keys are open-ended, one transient takes them as a dict: `AuthorFactory(tags__genre="sf")` becomes `create(tagged_author, tag_kwargs={"genre": "sf"})`.

```python
@factory(parent=author)
def tagged_author():
    f.tag_kwargs = transient({})

    @after_create
    def add_tags(tagged_author, tag_kwargs):
        tagged_author.tags.extend(f"{k}={v}" for k, v in tag_kwargs.items())


assert create(tagged_author, tag_kwargs={"genre": "sf"}).tags == ["genre=sf"]
assert create(tagged_author).tags == []
```

### RelatedFactory and RelatedFactoryList

The parent is saved first, then creates its children in `after_create`, with a transient for how many: the guide's [Has-many](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#has-many) recipe.

To turn a related object off per call, as `AuthorFactory(bio=None)` did, make a flag transient and create the object only when it's truthy. The call site keeps `bio=None`:

```python
from factory_bot import save


@dataclass
class Bio(Model):
    author: Author


@factory(parent=author)
def profiled_author():
    f.bio = transient(True)

    @after_create
    def add_bio(profiled_author, bio):
        if bio:
            save(Bio(author=profiled_author))


saved.clear()
create(profiled_author, bio=None)
assert [type(o).__name__ for o in saved] == ["Author"]
create(profiled_author)
assert type(saved[-1]).__name__ == "Bio"
```

`save()` saves a related row with no factory of its own, as `Bio` above, the way `create` does. `after_create` doesn't run on `build`. When the parent holds the list instead, call `association()` in a lambda, as `shelf` does in [What you get](#what-you-get).

### Iterator

Most `Iterator`s spread a field over its valid values. Translate those to `lambda: fake.random_element(xs)`: the plugin seeds `fake` per test, so a test gets the same value alone, in the suite and in parallel. A sequence that cycles, like `Iterator` itself, gives a value that depends on how many builds ran before, so use it only where consecutive builds must differ. For rows from the database, `lambda: fake.random_element(list(Country.objects.all()))` reads them fresh on every build.

```python
from factory_bot import build_list

colors = ["red", "green", "blue"]


@factory(dict)
def widget():
    f.size = lambda: fake.random_element(["S", "M", "L"])
    # Only where consecutive builds must differ:
    f.color = sequence(lambda n: colors[(n - 1) % len(colors)])


assert [w["color"] for w in build_list(widget, 4)] == ["red", "green", "blue", "red"]
sizes = ["S", "M", "L"]
in_order = build_list(widget, 3, size=sequence(lambda n: sizes[n - 1]))
assert [w["size"] for w in in_order] == sizes
```

### Maybe

A transient flag and a lambda. An `association()` in the lambda still follows the strategy:

```python
@factory(Book)
def maybe_anonymous():
    f.title = "Dune"
    f.anonymous = transient(False)
    f.author = lambda anonymous: None if anonymous else association(author)


assert build(maybe_anonymous, anonymous=True).author is None
assert create(maybe_anonymous).author.id
```

### get_or_create

Create the shared row once, in a fixture or at the top of the test, and pass it in: `create(user, account=acme)`. Where a factory must reuse a row, make the model a function that looks it up first. It queries on `build` too:

<!-- doctest: get-or-create -->
```python
from django.contrib.auth.models import Group

from factory_bot import build, create, f, factory


def group_or_existing(**kwargs):
    return Group.objects.filter(name=kwargs["name"]).first() or Group(**kwargs)


@factory(group_or_existing)
def group():
    f.name = "editors"


editors = create(group)
assert build(group).pk == editors.pk  # build finds the saved row
```

### mute_signals

`factory.django.mute_signals` works around factory_bot calls, so keep it while factory_boy is installed. Afterwards, a fixture disconnects the receiver:

<!-- skip-doctest -->
```python
import pytest
from django.db.models.signals import post_save

from myapp.models import User
from myapp.signals import send_welcome_email


@pytest.fixture
def no_welcome_email():
    post_save.disconnect(send_welcome_email, sender=User)
    yield
    post_save.connect(send_welcome_email, sender=User)
```

### Bulk create

Build the objects, then insert them your ORM's way. Pass a saved parent, since built associations aren't saved, and remember `after_create` doesn't run:

<!-- skip-doctest -->
```python
Book.objects.bulk_create(build_list(book, 1000, author=create(author)))  # Django

session.add_all(build_list(book, 1000, author=create(author)))  # SQLAlchemy
session.flush()
```

### pytest-factoryboy fixtures

`register(BookFactory)` generated `book`, `book_factory` and a `book__<attr>` value fixture per attribute, and each `SubFactory` pulled the fixture named after its model. Write those fixtures by hand:

- **Wiring:** each association becomes a parameter, so `book.author` is still the `author` fixture.
- **`book_factory`:** `partial(create, "book")`. Calling a factory_boy class created, so its call sites don't change.
- **Values:** a fixture passed as an override, which a test parametrizes.

<!-- doctest: pytest-fixtures -->
```python
from functools import partial

import pytest

from factory_bot import create


@pytest.fixture
def author_name():
    return "Ann"


@pytest.fixture
def author(author_name):
    return create("author", name=author_name)


@pytest.fixture
def book(author):
    return create("book", author=author)


@pytest.fixture
def book_factory():
    return partial(create, "book")


@pytest.mark.parametrize("author_name", ["Bea"])
def test_by_bea(book, book_factory):
    assert book.author.name == "Bea"
    assert book_factory(title="Dune").id
```

The fixtures share the factories' names, so they call by name ([Names that collide](#names-that-collide)). In a conftest, `create(factories.author, ...)` keeps the types. Until the fixtures are written, `register(as_factory_boy(book))` generates `book` and `book_factory`, wired as `register(BookFactory)` did, but no value fixtures for plain attributes: see [Migrating gradually](#migrating-gradually).


## Migrating gradually

`association()`, `build()`, `create()`, `build_list()` and `create_list()` take a factory_boy class too, so factories and call sites move in any order, one change at a time:

1. Switch a call site: `UserFactory()` becomes `create(UserFactory)`, and `UserFactory.build(admin=True)` becomes `build(UserFactory, "admin")`.
2. Point a factory_bot factory at one that hasn't moved: `f.account = association(AccountFactory)`.
3. Move a factory. Each switched use then changes only its name: `create(UserFactory)` becomes `create(user)`. Run `lint()` as you go.
4. Once the last factory_boy factory is gone, replace `mute_signals` and uninstall factory_boy.

The pytest plugin imports every `factories.py` and `factories/*.py` before any test, factory_boy's included, so any test can call a moved factory by name, and no conftest needs to import factory modules. A module that fails to import on its own fails the run: fix its imports, or narrow `factory_bot_modules` ([Organizing factories](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#organizing-factories)).

Passed a factory_boy class, factory_bot lets factory_boy make the object its own way:

- `create` calls `UserFactory.create()`, so its `SubFactory`s, `django_get_or_create` ([get_or_create](#get_or_create)), session and `post_generation` behave as before, and `persist_with` doesn't apply.
- A trait name turns on that `Params` trait: `"admin"` passes `admin=True`.
- Overrides pass through, `author__name=` included, and a factory_bot factory merges a deep key into its declared association the same way, so call sites survive the move. A Faker method or `association()` passed in is resolved first.
- `attributes_for()` takes only factory_bot factories.
- A class written `Factory[User]` gives `User`-typed results. Import it with `from factory.base import Factory`, since type checkers don't see `factory.Factory` as exported.

In a module that uses both, alias one import: factory_bot's `factory` and factory_boy's package share a name. Mind `import factory.fuzzy` ([Names that collide](#names-that-collide)).

```python
import factory as factory_boy


class AuthorFactory(factory_boy.Factory):
    class Meta:
        model = Author

    name = factory_boy.Faker("name")
    email = "ann@example.com"
    tags = factory_boy.List([])

    class Params:
        retired = factory_boy.Trait(tags=["retired"])


@factory(Book)
def paperback():
    f.title = fake.catch_phrase
    f.author = association(AuthorFactory, "retired")


assert build(paperback).author.tags == ["retired"]
assert build(AuthorFactory, name="Bea").name == "Bea"
assert build(paperback, author_id=7).author is None
```

### as_factory_boy

A factory_boy parent reaches a moved factory through `as_factory_boy()`, which returns a factory_boy class (`BookFactory` for `book`, with `Book` as its model, the same class on every call):

- Its `build` and `create` run factory_bot's, to match the parent, so `create` saves through `persist_with`. When nothing can save the object (no `save()`, not a SQLAlchemy model, and no `persist_with` other than a SQLAlchemy session: [Saving](https://github.com/dpep/py_factory_bot/blob/main/docs/guide.md#saving)), such as a dict, calling the class or its `create` returns it unsaved, as factory_boy's own `Factory` does; its associations are still created. A SQLAlchemy model with no `persist_with` is an error.
- It reads keywords the way factory_boy writes them. A deep key, `book__author__name=`, at any depth, goes into the association the build makes, keeping its traits and keywords, as `build(book, author__name=...)` does, the association a lambda makes included; one naming a trait, `author__famous=True`, turns it on. What `build()` refuses, the class refuses with the same error, such as `author=` with `author__name=`. A trait name with `True` turns that trait on; `False` leaves it off.
- `build_batch` and `create_batch` work. For a factory whose model is a class, `factory.build(dict, FACTORY_CLASS=...)` gives `attributes_for`.

```python
from factory_bot import as_factory_boy


@dataclass
class Review(Model):
    book: Book
    stars: int = 5


class ReviewFactory(factory_boy.Factory):
    class Meta:
        model = Review

    book = factory_boy.SubFactory(as_factory_boy("book"))


review = ReviewFactory.build(book__author__name="Bea")
assert review.book.author.name == "Bea" and review.book.id is None
assert ReviewFactory.create().book.id  # created, and saved, by factory_bot
```

A factory_boy subclass's declaration that reads a plain attribute, `LazyAttribute(lambda o: o.title)`, fails with factory_boy's `AttributeError`, and one that reads an association or a lambda fails with factory_bot's error: move it into the factory_bot factory.

### register() with as_factory_boy

pytest-factoryboy's `register(as_factory_boy(book))` generates `book` and `book_factory`, and `book.author` is the test's `author` fixture.

- **Value fixtures.** The bridged class declares only what a deep key can reach, an association or a lambda, so pytest-factoryboy generates no value fixture for a plain or Faker attribute: no `book__title`, and no `author__name` for a bridged `author`. A test that parametrizes `book__title` and takes it as an argument gets the default title, silently. One that takes it without parametrizing fails collection with `fixture 'book__title' not found`, and one that parametrizes it without taking it, with `function uses no argument 'book__title'`. Pass the value where the object is built, `book_factory(title="Dune")` or `association(book, title="Dune")`, or hand-write the fixture, calling the factory by name since the fixture hides it: `@pytest.fixture def book(book__title): return create("book", title=book__title)`. An association or a lambda does get a value fixture, so a test parametrizes `book__author` with an object.
- **Keywords are dropped.** `register(as_factory_boy("book"), "dune", title="Dune")` drops `title` silently, as pytest-factoryboy drops any keyword its factory doesn't declare: hand-write that fixture too.
- **Which associations are wired.** A bare association, `association(author)` or `association(AuthorFactory)`, uses the fixture named after its target's model, so `author` may be registered, bridged or hand-written. When `author` is registered from a factory_boy class, a test parametrizes `author__name` as before; a bridged `author` ignores it (see Value fixtures above). factory_bot builds the rest itself, unwired, since that fixture would build something else: an association with traits or overrides (`association(author, "famous")`), one to a factory not named after its model's fixture (`association(guest_author)`), one to the factory's own model (a `parent`), and one to a model with no `__name__` (a `functools.partial`).
- **Missing fixture.** With no `author` fixture, collection fails with `fixture 'author' not found`, as pytest-factoryboy fails for an unregistered `SubFactory`: register it, or write the fixture.
- **Strings.** `association("author")` is looked up when `as_factory_boy(book)` first runs, a module-level `BookFactory = as_factory_boy(book)` included, so define or import `author` first; a bare one naming a factory not defined yet is an error saying so.
- **factory_boy parents.** A parent's `SubFactory(as_factory_boy(book))` needs `book`'s fixtures, as for any `SubFactory`, so keep `register(as_factory_boy(book))` until its parents move. To override just the object fixture, define `book` after it.
- **Two factories, one model.** `register()` names the object fixture after the model, so a second factory for `Book` needs its own name, or it replaces `book`: `register(as_factory_boy(paperback), _name="paperback")`.
- **Saving.** The generated object fixtures create, so make the fixture that calls `persist_with` autouse, or it may run after them. Until it runs, a model with no `save()` (a dataclass, pydantic or attrs model) comes back unsaved, as [as_factory_boy](#as_factory_boy) describes.

### Seeding

The two libraries seed separately: the factory_bot plugin doesn't reseed factory_boy's Faker, and `reseed_random` doesn't reach `fake`. Whatever seeds factory_boy today keeps doing so until its last factory goes.


## Not supported yet

| factory_boy | Workaround |
|---|---|
| `django_get_or_create`, `sqlalchemy_get_or_create` | Pass a shared row in, or look it up in a model function: [get_or_create](#get_or_create). Until then, keep that factory in factory_boy: `association(AuthorFactory)` honors it. |
| A deep key naming a trait, `author__verified=True` | `author=association(author, "verified")`. A deep key that sets an attribute, `author__name=`, works, merged into the declared association. |
| A child reading its parent, `SelfAttribute("..x")` | The parent passes the value in a lambda. An association a lambda makes doesn't skip on `author_id=`. |
| `reset_sequence(100)`, per factory | `reset_sequences()` restarts them all; write the offset in: `sequence(lambda n: n + 99)`. |
| A subclass turning a trait on by default | The child factory sets the trait's attributes itself. |
| `Transformer` applied to overrides | A transient plus a lambda: pass `raw=`, and the lambda computes the attribute from it. For `django.Password`, see [Django passwords](guide.md#django-passwords). |
| A create-only constructor, like `_create` calling `create_user` | The model function runs on `build` too; finish in `persist_with(fn)` or `after_create`. |
| Per-factory sessions | One `persist_with(fn)`, which can pick the session per object. |
| `stub()` | `attributes_for`, or a child factory with `SimpleNamespace` as its model. |
| `FileField` and `ImageField` helpers | `f.avatar = lambda: SimpleUploadedFile("a.jpg", b"...")` |
| `LazyFixture` | Hand-written fixtures: [pytest-factoryboy fixtures](#pytest-factoryboy-fixtures). |
