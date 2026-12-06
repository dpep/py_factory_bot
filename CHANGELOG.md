# Changelog

## Unreleased

### What you must do

- Declare the key in the factory, or add it to the result: `{**build(payload), "extra": 1}`. Applies if you pass an override the factory doesn't declare to a factory whose model is `dict`, or a subclass such as a `TypedDict`: it went into the dict silently, typos included, and is now an error suggesting the attribute you probably meant.
- `factory_bot.seed(x)` becomes `fake.seed(x)`. It seeds `fake`, clears `fake.unique`, and seeds every `fake["ja_JP"]` with it, since they share one stream; so does `fake["ja_JP"].seed(x)`. `Faker.seed()`, on the class, still seeds only Faker's shared generator.
- Translate or remove a `class Meta`, `class Params`, `_create` or undecorated def left in a factory or trait body: the model goes in `@factory(Model)`, saving in `persist_with(...)`, `Params` values become `f.x = transient(default)` and `@trait`s, and a `post_generation` hook becomes `@after_create`. Applies if a body defines a class or def that nothing uses: factory_bot dropped it silently, and it's now an error naming it and its line. A helper the body calls, or a lambda uses, is fine.
- Remove the `return` from a factory or trait body, and declare with `f.name = value`. Applies if a body returns something other than `None`: the value was dropped silently, and is now an error.
- Call `fake.seed()` in the test, or in a function-scoped fixture, if the test's own data should follow it. Applies if a module- or session-scoped fixture calls `fake.seed()`: the seed now covers that fixture only, so the test that happens to set it up gets the same data alone and in the suite.
- Write factory_bot's form of a factory_boy declaration: `f.name = fake.name` for `factory.Faker("name")`, `association(F)` for `SubFactory(F)`, `@after_create` for `post_generation`, and so on. Applies if a body, an override or an `association()` to a factory_bot factory holds a factory_boy declaration: it was stored as the value, and is now an error naming the replacement.
- Fix the typo, or declare the attribute to pass it anyway. Applies if you pass an override one typo from a declared attribute or transient (`frist_name` for `first_name`) to `attributes_for`, or to a factory whose model takes only `**kwargs` (Django, SQLAlchemy and dataclass models check their own): it reached the result silently, and is now an error suggesting the name you meant.
- Drop the default from a parameter named after an attribute: `lambda first_name: ...`. Applies if a def or lambda gives such a parameter a default: the default was always used, never the attribute, and it is now an error.
- Put a sequence's counter first: `sequence(lambda n, title: ...)`. Applies if a sequence's first parameter is named after another attribute: it got the number, and is now an error.
- Pass `persist_with` a function that saves, `persist_with(lambda obj: ...)`. Applies if you passed it a class or an `async def`: `create()` saved nothing, and that is now an error.

### Added

- `save(obj)` saves an object the way `create` would, so an `after_create` callback can save a related object it made by hand under any `persist_with`. Inside a `persist_with` function, it saves with the `persist_with` of the next test or fixture out, else `obj.save()`, so a fixture can wrap the saving it inherits: `persist_with(lambda obj: (stamp(obj), save(obj)))`.
- `lint()` returns the calls it checked, `["build('user')", "build('user', 'admin')"]`. It raises `LintError`, a `FactoryError`, whose `failures` holds each failing call as data: `call`, `factory`, `traits`, the `error`, and the `location` (`file:line`) of the attribute or callback that failed.
- `as_factory_boy(post)` is a factory_boy class, `PostFactory`, that builds and creates through factory_bot's `post`, so a factory_boy parent can write `SubFactory(as_factory_boy(post))` and pytest-factoryboy's `register()` names its fixtures after the model. It takes factory_boy's keywords: `author__name=` overrides the `author` association at any depth, and `admin=True` turns on the `admin` trait; when the factory also declares an `admin` attribute, `admin=True` or `admin=False` sets it too. An association named like a member of factory_boy's `Factory`, such as `build` or `_meta`, is an error asking you to rename it. `as_factory_boy(post).build()` type-checks as `post`'s model.
- `association()`, `build()`, `create()`, `build_list()` and `create_list()` take a factory_boy factory class, so a suite can move factories and call sites to factory_bot in any order. factory_boy makes the object its own way, `F.build()` or `F.create()` to match the strategy, so its `SubFactory`s, `django_get_or_create`, session and `post_generation` behave as before, and `persist_with` doesn't apply. A trait name passes `name=True`, turning on that `Params` trait; overrides pass through, `author__name=` included. factory_bot never imports factory_boy.
- `fake["ja_JP"]`, or any other locale Faker knows, is a Faker for that locale. It draws from `fake`'s seeded stream and shares `fake.unique`'s values, so `fake.seed()` and the pytest plugin make its data reproducible per test and per fixture, and a call in a body is the same error, naming `fake["ja_JP"].name`. It's kept, so a provider added to it stays.

### Changed

- `Faker.seed()` never seeds `fake`, even before the first `fake.seed()`.
- A Faker method passed at build time is called, as in a body: `build(author, name=fake.name)` gives a name, and so do `fake["ja_JP"].name`, `fake.unique.name`, a provider you added, or another `Faker()`'s method, in `build()`'s overrides and in those of an `association()` called during a build. Any other function you pass is still stored.
- A factory_boy-style deep override, `author__name="Bea"` where `author` is an association, is an error suggesting `author=association("author", name=...)`, whatever the model, instead of reaching it. A model's `TypeError` about some other keyword no longer gains that hint.
- A deep override, `author__name=`, of an association declared only in a trait you didn't apply names the override to write, instead of reaching the model.
- A `TypedDict` model takes its own keys as overrides, `NotRequired` ones included.
- `association(AuthorFactory, name=lambda: ...)` in a body calls the function, as it does for a factory_bot factory, instead of handing factory_boy the function. One that takes parameters is an error: there are no factory_boy attributes to fill them from.
- Errors say what to write instead: an unknown factory lists the registered ones, says when none are (import the factories module), or names the `clear_factories()` call that removed it; an association to an unregistered factory asks whether its module is imported; `build_list(user, "admin", 3)` says the count comes first; a rejected `count=` suggests `build_list`; `user.build()` and `factory_bot.create_batch` name factory_bot's function; `build(User)` names the model's factory; a parameter declared only in another trait, or named like factory_boy's `o` or `create`, says why it isn't filled; a model rejecting a declared attribute names its `f.x =` line; a Django many-to-many in a body points at the recipe; a failed save names the `persist_with` call.

## 0.1.0 - 2026-10-19

### What you must do

- Rewrite factory and trait bodies without the `f` parameter: `from factory_bot import f`, `def user():`, and `@trait` instead of `@f.trait`. Applies if you wrote factories for 0.0.1. An old-style body raises an error showing the new form.
- Write `lambda: SomeClass()` where you want a class, or another callable object that isn't a function, called per build. Applies if you assigned one as a value: only functions (defs, lambdas, methods, builtins like `datetime.now`, `functools.partial`) are called now, and every other object is stored, so `f.status = Status` gives the `Enum` class and `f.client = Mock()` gives that `Mock`.
- Drop the parentheses from `fake` calls in bodies (`f.name = fake.first_name`), or wrap a call that needs arguments in a lambda. Applies if a body calls `fake.x()`, `fake.random.x()`, `fake.parse()` or `fake.format()`: that gave every build the same value, and is now an error.
- Replace `build(...)` or `attributes_for(...)` called directly in a body with `association(...)`, or wrap it in a lambda. Applies if a body calls one: it ran once, at import, so every build shared one object. It's now an error, and so is `create(...)`.
- Rename or remove one of the two. Applies if a factory defines two traits with the same name: the second used to replace the first silently, and is now an error.
- Remove a `seed()` call made once for the whole run, or disable the plugin with `-p no:factory_bot`. Applies if you seed `fake` in a conftest: the new pytest plugin reseeds before every test.
- Upgrade Faker to 23.2 or later. Applies if your project pins an older one: factory_bot now requires it, since before 23.2 `fake["en_US"]` hands back Faker's generator, which the body-call check can't see.
- Install Django or SQLAlchemy yourself. Applies if you installed `factory_bot[django]` or `factory_bot[sqlalchemy]`: the extras are gone, since factory_bot never imports either.

### Added

- `create` builds, then saves: `obj.save()` by default. `persist_with(fn)` saves with a function instead, and `persist_with(session)` adds and flushes to a SQLAlchemy `Session` or `scoped_session`, never committing, so the test's transaction still decides. `persist_with(None)` restores `obj.save()`. The most recent call wins, and under pytest one set by a test or fixture lasts until that test or fixture ends. An `AsyncSession` or `async_sessionmaker` is an error naming the fix: its `sync_session`, with `create()` called inside `await session.run_sync(...)`.
- `build_list` and `create_list`.
- `association(factory, *traits, **overrides)` makes another factory's object with the parent's strategy: built for `build`, created first for `create`. Called during a build, from a lambda or a callback, it makes the object right away, for associations that depend on other attributes or come in lists. `attributes_for` leaves associations out unless you pass them. Overrides written in a body work like the other factory's own attributes: `association(author, name=fake.name)` gives each author a fresh name, and a function's parameters are filled from that factory's attributes; passed at build time, or to an `association()` called during a build, they are used as given. Passing `<name>_id=` skips association `<name>` and still reaches the model, so `create("book", author_id=a.id)` makes no spare author. It applies only to an attribute declared as `association(...)` or `transient(association(...))`.
- `transient(value)` declares an input other attributes and callbacks can use, which never reaches the model or `attributes_for`.
- Child factories: `@factory(parent=user)` defines a child that inherits its parent's model, attributes, traits, sequences and callbacks, typed `Factory[User]`; `@factory(Admin, parent=user)` switches model.
- `@after_build` and `@after_create` callbacks get the object first, then other attributes by name, transients included. They run parent first, then child, then traits.
- `@factory(User)` returns a `Factory[User]`. Pass it wherever a name goes, as in `build(user)` or `association(user)`, and a type checker knows the result is a `User`. Names still work and give `Any`. Assigning one as a value, `f.author = user`, is an error suggesting `association(user)`.
- A sequence's function gets the counter first, then other attributes by name: `sequence(lambda n, title: f"{slugify(title)}-{n}")`.
- `lint()` builds every factory once, then once with each trait, and raises one error listing every call that failed, ready to paste into a test.
- A pytest plugin, on by default. It seeds `fake` before collection, so fake values in `parametrize` give stable test ids, reseeds it before each test from the test's id, and for each fixture from its name, where it's defined, its param and the test, module or session it belongs to, so every test and fixture gets the same fake data alone, in the suite, in any order or under pytest-xdist; with pytest-randomly, `--randomly-seed` drives it. A fixture that calls `seed()` keeps that seed. It ends a `persist_with` with the test or fixture that set it. `factory_bot_reset_sequences = true` restarts sequences per test. The report header shows the seed and whether sequences reset: `factory_bot: seed=0, reset_sequences=off`. Disable it with `-p no:factory_bot`.

### Changed

- Every list, dict, set and tuple written in a body, their subclasses included (`defaultdict`, `Counter`, `OrderedDict`, a namedtuple), plus deques and bytearrays, nested ones too, is copied per build with its type, `default_factory` and order kept, so `f.settings = {"roles": []}` no longer leaks between tests. A cyclic value is copied with its cycle. Anything you pass at build time is used exactly as given.
- A `sequence` passed as an override is evaluated, not passed to the model as a raw object; so are the new `association` and `transient`. A `sequence` inside a container, or returned from a lambda, is an error naming the attribute, instead of reaching the model unevaluated.
- An `async def` or a generator function as an attribute, a sequence's function or a callback is an error, and so is a function that returns a coroutine, instead of handing the model an un-awaited coroutine or an unrun generator.
- `seed()` also clears `fake.unique`, so the same seed gives the same data whatever ran before. `fake.seed(...)` is an error pointing at `factory_bot.seed(...)`, instead of Faker's pointing at `Faker.seed()`, which doesn't seed `fake`.
- A lazy attribute's positional-only parameters are injected like the others.
- On Python 3.14+, a function whose annotations name a type imported only under `if TYPE_CHECKING:` works as a lazy attribute, a sequence's function or a callback, instead of raising `NameError`: factory_bot reads its parameters without evaluating annotations.
- Errors say where they happened. A `FactoryError` names the factory, the innermost when builds nest. An exception from a model, lambda or callback keeps its type and gains notes naming the factory and attribute with its file:line. A model's unknown-keyword `TypeError` suggests the attribute you probably meant.
- "Factory 'user' is already defined" shows the first definition's full path and suggests `clear_factories()` for a REPL or a reload; when that path is the line being defined, it says the file was imported under two module names.
- Reading `f.x` raises an `AttributeError` too, so `hasattr(f, ...)`, `inspect.unwrap` and doctest work.
- A one-parameter function, `def make_point(x)`, can be a model; only a lone parameter named `f` is read as an old-style body.

## 0.0.1 - 2026-10-18

- Define factories with `@factory(Model)` and build them with `build` / `attributes_for`: static, lazy (dependencies injected by parameter name) and `sequence` attributes, traits, and a shared seedable `fake`. Faker is now a dependency.
