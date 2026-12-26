# Changelog

## Unreleased

### Changed

- Outside pytest, a lookup by name for a script run from outside its project, such as `python ../proj/manage.py`, fails with the directory to run it from.
- A pytest config file that can't be parsed, at or above the working directory, is a `FactoryError` naming the file.

## 0.4.2 - 2026-12-25

### What you must do

- Create the `__init__.py` files the error lists, so each factory module has a package path of its own, such as `blog.tests.factories` and `shop.tests.factories`, and add the `pythonpath` line it names. Applies if two factory modules under the rootdir would import under one name, such as `apps/blog/tests/factories.py` and `apps/shop/tests/factories.py` with `__init__.py` in each `tests/` under `--import-mode=importlib`, or `tests/myapp/factories.py` with no `tests/myapp/__init__.py` and `src/myapp/factories.py` when only `tests/` is on `sys.path`: discovery imported one and silently left out the other's factories, and now fails the run.
- Delete a copy of a package that sits under the rootdir, such as `build/lib/`, or set `factory_bot_modules` to globs that leave it out. Applies if git doesn't ignore the copy, or the project isn't a git repo: the copy's factory modules would import under the original's names, which now fails the run.
- Run a script that calls `discover(root=...)` from the project's directory, or put the directory that names your factory modules on `sys.path`. Applies if the working directory, or another `sys.path` entry, sits above `root` and is the only one that reaches a factory module outside a package: the module was named by its path from there, such as `home.me.proj.tests.factories`, and is now left out, as the "No factory named" error reports.

### Added

- Outside pytest, in a seed script, a Django management command or shell, or `manage.py test`, a factory called by name needs no setup. The first lookup of a name that isn't registered reads the factory modules under the project's directory without importing them, `factories.py` and `factories/*.py` or the globs `factory_bot_modules` sets in the project's pytest config, and imports each with a top-level `def` of that name under a decorator, so a name two modules define is the error pytest gives; the factory's associations and parent load the same way when used. The project's directory is found from the working directory as pytest finds its rootdir: the nearest directory at or above it holding a pytest config file with a pytest section, else the nearest holding `.git`, `pyproject.toml` or `manage.py`. It must be on `sys.path`, as `python manage.py` and `python -m scripts.seed` put it; for a script run by its path, the error gives the `python -m` command to run instead. If no module defines the name, every one is imported, skipping any that fails to import, and a factory still missing is an error naming the globs and directory searched and each module skipped, with why. An empty `factory_bot_modules` turns this off. With no project directory, nothing is imported, and the error says to import the module that defines the factory or call `factory_bot.discover(root=...)`.

### Changed

- A child's parent named by string is looked up when the child is first used, rather than when it's defined: `@factory(parent="user")` works whether `user`'s module is imported before or after the child's, so factory modules need no imports between them, and a reloaded parent reaches children in modules that weren't reloaded. An unknown parent name fails at the child's first build or `lint()`, naming the child; parents that loop are an error naming the loop.
- `fake` values that a module under the rootdir, outside site-packages, makes while it's imported, at module level, in a class body or in `parametrize`, draw from a stream seeded by its path, whoever imports it first: discovery, a conftest.py, a test module, another plugin's hook such as pytest-django's `django.setup()`, or any pytest-xdist worker. Outside pytest, a factory module that a lookup by name or `discover()` imports draws from a stream seeded by its path from the project's directory, or `discover()`'s root, and a module it imports draws from that stream. A factory or helper module that conftest.py or several test modules import gets the same values in every run, subset and worker. The values don't change with `--randomly-seed`, and differ from 0.4.1's, as do test ids built from them.
- When two factory modules would import under one name, the error lists the `__init__.py` files that give each a package path of its own, and the `pythonpath` line to add, in place of "Rename one". Two top-level packages with one name, such as each app's `tests/factories/`, get this error in place of a `ModuleNotFoundError`.
- A factory looked up while collecting whose module waits for collection to finish gets one fix for all the modules that need it: `create tests/factories/__init__.py` for modules in a directory that isn't a package, the `pythonpath` line for a module nothing reaches yet, or one conftest.py line importing the rest, such as `import factories.post, factories.user`, in place of one conftest.py import per module. An association to such a factory gives the same message, in place of "Is the module that defines it imported?".
- A factory module that fails to import because no `sys.path` entry reaches a package under the rootdir, such as a src layout's `src/app`, names the `pythonpath` line to add, or outside pytest the directory to put on `sys.path`.
- A factory module that fails to import while a test module is being collected fails that test module with a `FactoryError` naming the module and the failing line, without the plugin's own frames in the traceback.
- "No factory named" says to import the module that defines it, without an example module name that may not be yours.
- "No factory named 'x'. Did you mean 'y'?" goes on to name any factory module discovery skipped, and the fix, as it does when no name is close.
- Discovery leaves empty files alone, such as a package's empty `__init__.py`: it doesn't import them, return them from `discover()`, or list them among the modules it skipped. Modules skipped for one reason are listed together, with the reason once.
- A package's `__init__.py` that can't be imported while collecting is shown as `import factories`, in place of `import factories.__init__`.
- Every `file:line` in an error, `lint()`'s `location` and `pytest --factories` is relative to pytest's rootdir, or outside pytest to the working directory, such as `tests/factories.py:12`; a file outside it shows its full path.

## 0.4.1 - 2026-12-25

### Added

- A factory called by name while collecting, in a class body, `parametrize` or a module-level constant, is found when its module is in a package: the pytest plugin imports the factory modules whose names are already settled on the spot. Any other module, or one a `sys.path` entry inside its package also reaches, still waits for collection to finish, and the error names it and how to fix it: import it in conftest.py under the name your tests use, such as `import factories`, or call the factory inside a test or fixture.
- When the database refuses a `create()` on a unique column the factory gives the same value every build, the error gains a note naming the factory, the attribute and its line, with a `sequence()` to paste, `f.name = sequence(lambda n: f"Ruby{n}")`, and its import when that module lacks one. `lint()`'s report shows it on the failing call. It reads SQLite's, PostgreSQL's and MySQL's messages, through Django or SQLAlchemy, and stays quiet for a value passed in the call, a primary or foreign key, a constraint over several columns, and a column whose declared length has no room for the counter.

### Changed

- `fake` values made in a test module's own body while collecting, in a class body or `parametrize`, draw from a stream seeded by that module, so a subset run gets the same values, and test ids, as the whole suite. Values made in a helper module several test modules import, or in a conftest.py, still depend on which test module was collected first. They differ from 0.4.0's.

## 0.4.0 - 2026-12-24

### What you must do

- Fix each factory module that fails to import on its own, or narrow discovery: set `factory_bot_modules` in your pytest config to your factory modules' globs, or to nothing to turn discovery off. Applies if a `factories.py`, or a module in a `factories/` directory, under the rootdir and not ignored by git, fails to import on its own, or two of them would get one module name: the pytest plugin imports them all once the tests are collected, and such a module fails the run.
- Import a factory module at the top of a test module, not inside a test. Applies if a test function imports one under a longer name than its nearest `sys.path` entry gives it, such as `from tests.factories import user` with `tests/` on `sys.path`: discovery has already imported it as `factories`, and one file loaded under two names is an error naming both.
- Call `lint(strategy="build")` where no database is available. Applies if a test calls `lint()` with no strategy: it creates each factory, building those nothing can save (no `save()`, not a SQLAlchemy model, and no `persist_with` other than a SQLAlchemy session), so the database checks NOT NULL columns, unique and check constraints, and `save()` overrides. Without a database it fails.
- Pass a primary key no row has, or update the existing row yourself, and let any `save()` override accept `force_insert=`, as Django's own does, and pass it to one `super().save()` only: a second call inserts again. Applies if a test creates a Django model: `create` inserts with `save(force_insert=True)`, as factory_boy's `objects.create()` does, so a `pk` or `id` another row already has raises `IntegrityError` instead of overwriting that row.
- Declare the object under its own name, `f.author = association(author)`, or for its id, `f.author = transient(association.create(author))` and `f.author_id = lambda author: author.id`. Applies if a factory declares `f.author_id = association(...)` to a factory whose model has an `id` or `pk`: that stored the object, not its id, and is now an error when the factory is defined, or at its first build if the target is defined after it.

### Added

- The pytest plugin imports every `factories.py` and `factories/*.py` under the rootdir once the tests are collected, in every xdist worker, so tests call factories by name with no conftest import list, and `lint()` sees them all. Each module gets the name the tests would import it by, and `sys.path` is left alone: a module no `sys.path` entry reaches is left out, and the error for a missing factory names the `pythonpath` line to add, in the config file's own syntax. A module that calls `pytest.importorskip` is left out too. `factory_bot_modules` sets other globs; empty turns discovery off. `discover(root=...)` does the same outside pytest, for seed scripts and management commands.
- `association.create(customer)` declares an association that is created even when its parent is only built, for form data or a payload made from saved rows. It takes what `association()` takes; deep keys and `customer_id=` work as for any association.

### Changed

- `lint()` runs each call in a savepoint of the test's open Django or SQLAlchemy transaction, so a call the database rejects is reported alone instead of failing every call after it.
- Calling an `as_factory_boy()` class, or its `create`, returns an object nothing can save unsaved, as factory_boy's `Factory` does: `MessageFactory()` for a dict returns the dict instead of raising. Its associations are still created; a SQLAlchemy model with no `persist_with` still raises.
- Under `persist_with(session)` with a SQLAlchemy session, `create()` of an object with no `save()` that isn't a SQLAlchemy model, such as a dict, raises factory_bot's error suggesting `build`, in place of SQLAlchemy's `UnmappedInstanceError`.
- When `create()` can't save an association, the error suggests building the factory you called, `build(message)`, or through an `as_factory_boy()` class, `MessageFactory.build()`.

## 0.3.1 - 2026-12-22

### What you must do

- Pass the association, `attributes_for(campaign, template=association(template))`, or a deep key, `attributes_for(campaign, template__subject="Hi")`, to keep it in the result. Applies if `attributes_for` runs a factory with a lambda that makes and returns an association, `f.template = lambda company: association(template, company=company)`: the result included it, and now leaves it out, as it does an association declared with `association(...)`.
- Pass either the whole value or a deep key, not both. Applies if a call to an `as_factory_boy()` class passes `author=` with `author__name=`: factory_boy dropped the deep key, and it is now the error `build()` gives.
- Rename a lambda attribute named like a factory_boy `Factory` member, such as `create`. Applies if `as_factory_boy()` bridges a factory with one: it is refused, as such an association already is.
- Move a declaration that reads an association into the factory_bot factory, `f.editor_name = lambda editor: editor.name`. Applies if a factory_boy subclass of an `as_factory_boy()` class declares one, `editor_name = factory.SelfAttribute("editor")`: it was dropped, and is now an error.

### Added

- `FactoryBotMixin` gives `python -m unittest` and Django's `manage.py test` what the pytest plugin gives: `class MyTests(FactoryBotMixin, TestCase)` reseeds `fake` from each test's id, seeds `setUpClass` and `setUpTestData` from the class, and ends each `persist_with` with the test or class that set it. Listing it after `TestCase` is an error showing the right order.

### Changed

- An `as_factory_boy()` class takes a deep key into the association a lambda makes, `OfficeFactory.build(record__subdomain="x")`, as `build(office, record__subdomain="x")` does, keeping what the lambda passes it. pytest-factoryboy's `register()` gives such an attribute a value fixture, as it does an association.

## 0.3.0 - 2026-12-22

### What you must do

- Pass the whole value, `payload=...`, or declare the key itself, `f.payload__kind = ...`. Applies if a call passes a key like `payload__kind="x"` to a factory whose model takes `**kwargs` and which declares `payload` as a plain attribute: the model got the key as given, and it is now an error, since `payload__kind=` is a deep key and reaches only into an association.
- Pass either the whole association or a deep key into it, not both. Applies if a call to an `as_factory_boy()` class passes a deep key, `author__name=`, along with `author=` or `author_id=`, or inside an association that passes `author=` whole, `association(post, author=...)`: the deep key made a new author in place of the one passed, and it is now the error `build()` gives.

### Added

- Deep keys: `create(step, template__subject="Welcome")` sets `subject` on the template the factory makes, keeping its traits, keywords and anything a lambda passed it, such as `company=campaign.company`. A deep key reaches an association declared with `association(...)`, or the one a lambda makes and returns. Deep keys nest, follow the parent's strategy, bring the association into `attributes_for`, and work in `association()`'s overrides. Anything else is an error showing what to write.
- `pytest --factories` lists every factory the tests import, with its file:line, and exits without running tests. `-v` adds each factory's attributes, traits and callbacks, marking `name (transient)` and `name (association to factory)`.

### Changed

- Reloading a module, with `importlib.reload()` or IPython's autoreload, redefines its factories, and their sequences restart at 1. The same name defined in another file is still "already defined", naming both files.
- An `as_factory_boy()` class sends a deep key, `author__email="q"`, to the association the build makes, as `build(post, author__email="q")` does: the one declared by a trait the call turns on, `by_famous=True`, else the factory's own, never one from a trait left off. Keywords the declared association passes to a factory_boy class, `association(UserFactory, name=lambda: "Ann")`, are evaluated with a deep key as without one.
- A deep key naming a trait, `author__famous=True`, suggests the whole association with the traits and keywords its declaration passes. A `head__key=` the model rejects, because the factory declares no `head`, gets a note listing the associations a deep key can start from.

## 0.2.1 - 2026-12-07

### What you must do

- Pass a trait by name, `create(user, "admin")`, not as a keyword, `create(user, admin=True)`. Applies if a call passes a trait's name as a keyword and neither the factory nor the model has an attribute of that name: the model got the keyword and failed with an error that didn't mention traits, or a `dict` factory said the key wasn't declared. It is now an error showing the call to write.

### Changed

- A misspelt override that is close to a model field now suggests it on every Python version, e.g. `build(user, emial="x")` says "Did you mean 'email'?".
- Tracebacks name `factory_bot.FactoryError`, the class to catch, rather than a private module path.
- `create` on a model with no `save()`, such as a `dict` factory, suggests `build(...)` first.
- Calling a `fake` method with arguments in a factory body names the lambda to write, with the call's arguments: `lambda: fake.random_element(['red', 'blue'])`.
- An unknown factory name says to import the module that defines it, as it already did when no factories were registered, before listing the factories it knows.

## 0.2.0 - 2026-12-06

### What you must do

- Call `fake.seed(x)` instead of `factory_bot.seed(x)` or `Faker.seed(x)`. Applies if you seed with either: `factory_bot.seed` is gone, and `Faker.seed()`, on the class, seeds only Faker's shared generator, never `fake`. `fake.seed(x)` also clears `fake.unique` and seeds every locale, `fake["ja_JP"]`, which shares its stream.
- Call `fake.seed()` in the test, or in a function-scoped fixture, if the test's own data should follow it. Applies if a module- or session-scoped fixture calls `fake.seed()`: the seed now covers that fixture only, so whichever test sets it up gets the same data alone and in the suite.
- Pass the function, `f.created = datetime.now`, or wrap the expression in a lambda, `f.id = lambda: str(uuid4())`. Applies if a factory or trait body calls a clock or random function outside a lambda or def, and your pytest config turns warnings into errors (`filterwarnings = ["error"]`): every build shared the one value, and it now warns with `FactoryWarning`. For one fixed value on purpose, compute it outside the body.
- Translate or remove a `class Meta`, `class Params`, `_create` or undecorated def left in a factory or trait body: the model goes in `@factory(Model)`, saving in `persist_with(...)`, `Params` values become `f.x = transient(default)` and `@trait`s, and a `post_generation` hook becomes `@after_create`. Applies if a body defines a class or def that nothing uses: it was dropped silently, and is now an error naming it and its line. A helper the body calls, or a lambda uses, is fine.
- Remove the `return` from a factory or trait body, and declare with `f.name = value`. Applies if a body returns something other than `None`: the value was dropped silently, and is now an error.
- Write factory_bot's form of a factory_boy declaration: `f.name = fake.name` for `factory.Faker("name")`, `association(F)` for `SubFactory(F)`, `@after_create` for `post_generation`, and so on. Applies if a body, an override or an `association()` to a factory_bot factory holds one: it was stored as the value, and is now an error naming the replacement.
- Drop the default from a parameter named after an attribute: `lambda first_name: ...`. Applies if a def or lambda in the factory's module gives such a parameter a default: the default was always used, never the attribute, and it is now an error.
- Put a sequence's counter first: `sequence(lambda n, title: ...)`. Applies if a sequence's first parameter is named after another attribute: it got the number, and is now an error.
- Declare the key in the factory, or add it to the result: `{**build(payload), "extra": 1}`. Applies if you pass an override the factory doesn't declare to a factory whose model is `dict`, or a subclass such as a `TypedDict`: it went into the dict silently, typos included, and is now an error suggesting the attribute you probably meant. A `TypedDict`'s own keys, `NotRequired` ones included, are allowed.
- Fix the typo, declare the attribute, or add it to `attributes_for`'s result: `{**attributes_for(signup), "password2": ...}`. Applies if you pass an override one typo from a declared attribute or transient (`frist_name` for `first_name`), and not a field of the model, to `attributes_for`, or to a factory whose model takes only `**kwargs` (Django, SQLAlchemy and dataclass models check their own): it reached the result silently, and is now an error suggesting the name you meant.
- Override the association itself: `author=association("author", name="Bea")`. Applies if you pass a factory_boy-style deep override, `author__name="Bea"` where `author` is an association, to a factory whose model takes `**kwargs`: it reached the model as a keyword, and is now an error suggesting this form, filled in with your values. Other models, which rejected it already, get the same suggestion, as does an `author` declared only in a trait you didn't apply.
- Pass `persist_with` a function that saves, `persist_with(lambda obj: ...)`. Applies if you passed it a class or an `async def`: `create()` saved nothing, and that is now an error.
- Import the module that defines your factories before `lint()` runs, e.g. `import factories` in tests/conftest.py. Applies if a test calls `lint()` with no factories registered: it checked nothing and passed, and it is now an error saying so.

### Added

- `FactoryWarning`, a `UserWarning`, flags a clock or random call anywhere in a factory or trait body outside a lambda or def, as in `f.created = datetime.now()`, `f.id = str(uuid4())` or `if random.random() < 0.5:`. The body runs once, when the factory is defined, so every build would share the result. The warning points at the body's line and shows the fix. It knows `datetime.now`/`utcnow`/`today`, `date.today`, `time.time`/`time_ns`/`monotonic`, `uuid.uuid1`/`uuid4`, Django's `timezone.now`, and the value-making functions of `random` and `secrets`, under any alias. Turn it into an error with pytest's `-W error::factory_bot.FactoryWarning`.
- The `factory_bot` logger writes one DEBUG line per object built, associations indented under their parent: `create user ['admin'] overrides=[email] 60µs saved by persist_with(session) (conftest.py:12)`. It names the strategy, factory, traits, overridden attributes (names only, never values), sequence numbers drawn, elapsed time, and for `create`, the `persist_with` call that saved it or `obj.save()`. Turn it on with pytest's `--log-level=DEBUG`.
- `save(obj)` saves an object the way `create` would, so an `after_create` callback can save a related object it made by hand under any `persist_with`. Inside a `persist_with` function, it saves with the `persist_with` of the next test or fixture out, else `obj.save()`, so a fixture can wrap the saving it inherits: `persist_with(lambda obj: (stamp(obj), save(obj)))`.
- `lint()` returns the calls it checked, `["build('user')", "build('user', 'admin')"]`. It raises `LintError`, a `FactoryError`, whose `failures` hold each failing call as data: `call`, `factory`, `traits`, the `error`, and the `location` (`file:line`) of the attribute or callback that failed.
- `as_factory_boy(post)` is a factory_boy class, `PostFactory`, that builds and creates through factory_bot's `post`, so a factory_boy parent can write `SubFactory(as_factory_boy(post))`. It takes factory_boy's keywords: `author__name=` overrides the `author` association at any depth, and `admin=True` turns on the `admin` trait (and sets an `admin` attribute, if the factory declares one). pytest-factoryboy's `register(as_factory_boy(post))` generates `post` and `post_factory`, with each bare association wired to the fixture named after its target's model. It generates no value fixture for a plain attribute, such as `post__title`, so a test that parametrizes one gets the default, as does a `register()` keyword for one: pass the value to `post_factory()`, or hand-write the fixture. An association named like a member of factory_boy's `Factory`, such as `build` or `_meta`, is an error asking you to rename it. The migration guide's "register() with as_factory_boy" section has the details.
- `association()`, `build()`, `create()`, `build_list()` and `create_list()` take a factory_boy factory class, so a suite can move factories and call sites to factory_bot in any order. factory_boy makes the object its own way, `F.build()` or `F.create()` to match the strategy, so its `SubFactory`s, `django_get_or_create`, session and `post_generation` behave as before, and `persist_with` doesn't apply. A trait name passes `name=True`, turning on that `Params` trait; overrides pass through, `author__name=` included. factory_bot never imports factory_boy.
- `fake["ja_JP"]`, or any other locale Faker knows, is a Faker for that locale. It draws from `fake`'s seeded stream and shares `fake.unique`'s values, so `fake.seed()` and the pytest plugin make its data reproducible, and calling it in a body is the same error as calling `fake`. It's kept, so a provider added to it stays.

### Changed


- A Faker method passed at build time is called, as in a body: `build(author, name=fake.name)` gives a name, and so do `fake["ja_JP"].name`, `fake.unique.name`, a provider you added, or another `Faker()`'s method, in `build()`'s overrides and in those of an `association()` called during a build. Any other function you pass is still stored.
- `persist_with(Mock())` calls the mock. A callable object counts as a session only if its class defines `add` and `flush`, as `scoped_session` does.
- Errors say what to write instead: an unknown factory lists the registered ones, says when none are (import the factories module), or names the `clear_factories()` call that removed it; an association to an unregistered factory asks whether its module is imported; `build_list(user, "admin", 3)` says the count comes first; a rejected `count=` suggests `build_list`; `user.build()`, `user.create_batch()` and `factory_bot.create_batch` name factory_bot's function; `build(User)` names the model's factory; a parameter declared only in another trait, or named like factory_boy's `o` or `create`, says why it isn't filled; a model rejecting a declared attribute names its `f.x =` line; a Django many-to-many in a body points at the recipe; a failed save names the `persist_with` call whose hook raised.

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
