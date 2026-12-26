"""discover() and the plugin's factory_bot_modules: factory modules imported before any test."""

import functools
import os
import re
import subprocess
import sys

import pytest

from factory_bot import (
    FactoryError,
    _core,
    build,
    clear_factories,
    discover,
    f,
    factory,
)

pytest_plugins = ["pytester"]

ORDER = """
from factory_bot import f, factory

@factory(dict)
def order():
    f.total = 5
"""

USES_ORDER = """
from factory_bot import build, lint

def test_by_name():
    assert build("order") == {"total": 5}

def test_lint_covers_it():
    lint("order")

def test_importing_it_again_is_the_same_module():
    from shop.tests import factories
    assert build(factories.order) == {"total": 5}
"""


@pytest.fixture
def shop(pytester):
    pytester.mkpydir("shop")
    pytester.mkpydir("shop/tests")
    (pytester.path / "shop/tests/factories.py").write_text(ORDER)
    pytester.makepyfile(test_orders=USES_ORDER)
    return pytester


def test_a_factory_module_is_found_by_default(shop):
    shop.runpytest().assert_outcomes(passed=3)


def test_every_xdist_worker_finds_it(shop):
    pytest.importorskip("xdist")
    shop.runpytest("-n", "2").assert_outcomes(passed=3)


def test_the_option_set_empty_turns_it_off(shop):
    shop.makeini("[pytest]\nfactory_bot_modules =\n")
    shop.runpytest("-p", "no:randomly").assert_outcomes(passed=1, failed=2)


def test_the_option_takes_globs(shop):
    (shop.path / "shop/tests/factories.py").rename(shop.path / "shop/tests/orders.py")
    shop.makeini("[pytest]\nfactory_bot_modules = shop/*/orders.py\n")
    shop.makepyfile(
        test_orders="from factory_bot import build\n\ndef test_it():\n    build('order')\n"
    )
    shop.runpytest().assert_outcomes(passed=1)


def test_a_module_that_fails_to_import_fails_the_run(shop):
    (shop.path / "shop/tests/factories.py").write_text("import nowhere\n")
    result = shop.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            (
                "ERROR: factory_bot_modules: importing shop/tests/factories.py failed:"
                " ModuleNotFoundError: No module named 'nowhere' (shop/tests/factories.py:1).*"
            )
        ]
    )


def test_what_git_ignores_is_left_alone(shop):
    subprocess.run(["git", "init", "-q"], cwd=shop.path, check=True)
    (shop.path / ".gitignore").write_text("scratch/\n")
    (shop.path / "scratch").mkdir()
    (shop.path / "scratch/factories.py").write_text("raise SystemExit('imported')\n")
    shop.runpytest().assert_outcomes(passed=3)  # untracked shop/ is still found


def test_outside_git_a_virtualenv_is_left_alone(shop):
    (shop.path / "env/lib").mkdir(parents=True)
    (shop.path / "env/pyvenv.cfg").write_text("")
    (shop.path / "env/lib/factories.py").write_text("raise SystemExit('imported')\n")
    shop.runpytest().assert_outcomes(passed=3)


def test_factories_lists_what_it_found(shop):
    shop.runpytest("--factories").stdout.fnmatch_lines(
        ["order  shop/tests/factories.py:4"]
    )


USER = """
from factory_bot import f, factory

@factory(dict)
def patron():
    f.name = "u"
"""

BY_NAME = """
from factory_bot import build

def test_by_name():
    assert build("patron") == {"name": "u"}
"""


@pytest.fixture(autouse=True)
def no_hints_from_other_tests(monkeypatch):
    # In-process runs share this process: the suite's clear_factories() would explain a miss.
    monkeypatch.setattr(_core, "_cleared", _core._Cleared(set()))
    monkeypatch.setattr(_core, "_import_hint", None)


def write(pytester, files):
    for path, text in files.items():
        (pytester.path / path).parent.mkdir(parents=True, exist_ok=True)
        (pytester.path / path).write_text(text)


def test_a_module_in_a_factories_directory_has_the_name_tests_import(pytester):
    write(
        pytester,
        {
            "tests/factories/users.py": USER,
            "tests/test_users.py": BY_NAME
            + "\nfrom factories.users import patron\n\ndef test_imported():\n    assert build(patron)\n",
        },
    )
    pytester.runpytest().assert_outcomes(passed=2)


def test_a_module_named_like_a_stdlib_module_leaves_it_alone(pytester):
    write(
        pytester,
        {
            "tests/factories/profile.py": USER,
            "tests/test_users.py": BY_NAME
            + "\ndef test_stdlib():\n    import profile\n    assert profile.Profile\n",
        },
    )
    pytester.runpytest().assert_outcomes(passed=2)


def test_a_package_comes_from_where_the_tests_import_it(pytester, tmp_path_factory):
    # An installed copy (a src layout under tox) wins over the source tree, as for the tests.
    site = tmp_path_factory.mktemp("site")
    for root, where in ((site, "installed"), (pytester.path / "src", "src")):
        (root / "myapp").mkdir(parents=True)
        (root / "myapp/__init__.py").write_text(f"WHERE = {where!r}\n")
        (root / "myapp/factories.py").write_text(USER.replace('"u"', repr(where)))
    pytester.makeini(f"[pytest]\npythonpath = {site}\n")
    pytester.makepyfile(
        test_where=(
            "import myapp\nfrom factory_bot import build\n\n"
            "def test_where():\n"
            "    assert myapp.WHERE == 'installed'\n"
            "    assert build('patron') == {'name': 'installed'}\n"
        )
    )
    pytester.runpytest().assert_outcomes(passed=1)


def test_a_second_copy_of_a_package_inside_the_rootdir_is_an_error(pytester):
    # Outside git nothing skips a build directory: both would be the module myapp.factories.
    for root in ("", "build/lib/"):
        write(
            pytester,
            {f"{root}myapp/__init__.py": "", f"{root}myapp/factories.py": USER},
        )
    pytester.makeini("[pytest]\npythonpath = .\n")
    write(pytester, {"tests/test_users.py": BY_NAME})
    pytester.runpytest().stderr.fnmatch_lines(
        [
            (
                "ERROR: factory_bot_modules: build/lib/myapp/factories.py would be the module"
                " 'myapp.factories', but 'myapp' is myapp/. Rename one, or narrow the globs. *"
            )
        ]
    )


def test_a_lookup_in_the_root_conftest_imports_nothing_as_a_script_would(pytester):
    # Imported before pytest_configure: still under pytest, before sys.path settles.
    write(
        pytester,
        {
            "pyproject.toml": "",
            "conftest.py": "from factory_bot import build\n\nbuild('patron')\n",
            "shop/__init__.py": "",
            "shop/factories.py": "print('IMPORTED')\n" + USER,
            "test_users.py": BY_NAME,
        },
    )
    # A subprocess: in this one, the outer run's plugin has set the root already.
    result = pytester.runpytest_subprocess("-s")
    assert "IMPORTED" not in result.stdout.str()
    result.stderr.fnmatch_lines(
        [
            (
                "*No factory named 'patron', and none are registered: import the module"
                " that defines it."
            )
        ]
    )


def test_a_namespace_package_shadowing_a_package_is_an_error(pytester):
    # src isn't on sys.path, so `import myapp` finds tests/myapp, which has no __init__.py.
    write(
        pytester,
        {
            "src/myapp/__init__.py": "",
            "src/myapp/factories.py": USER.replace("patron", "widget"),
            "tests/myapp/factories.py": USER,
            "tests/test_users.py": BY_NAME,
        },
    )
    pytester.makeini("[pytest]\npythonpath = tests\n")
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            (
                "ERROR: factory_bot_modules: src/myapp/factories.py would be the module"
                " 'myapp.factories', but 'myapp.factories' is tests/myapp/factories.py. *"
            )
        ]
    )


ONE_NAME = {
    # Under importlib, pytest imports both apps' tests as the package tests.
    "tests package, importlib": (
        "--import-mode=importlib",
        {"tests/__init__.py": "", "tests/factories.py": USER},
        (
            "apps/shop/tests/factories.py would be the module 'tests.factories', but 'tests'"
            " is apps/blog/tests/. Give each its own package path: create"
            " apps/blog/__init__.py and apps/shop/__init__.py"
        ),
    ),
    # A Django app is a package; its tests directory often isn't.
    "app package, prepend": (
        "--import-mode=prepend",
        {"__init__.py": "", "tests/factories.py": USER},
        (
            "apps/blog/tests/factories.py would be the module 'factories', but 'factories' is"
            " apps/shop/tests/factories.py. Give each its own package path: create"
            " apps/blog/tests/__init__.py and apps/shop/tests/__init__.py"
        ),
    ),
    "factories package, prepend": (
        "--import-mode=prepend",
        {"tests/factories/__init__.py": "", "tests/factories/{app}_user.py": USER},
        (
            "apps/blog/tests/factories/blog_user.py would be the module"
            " 'factories.blog_user', but 'factories' is apps/shop/tests/factories/. Give each"
            " its own package path:"
            " create apps/blog/__init__.py, apps/blog/tests/__init__.py,"
            " apps/shop/__init__.py and apps/shop/tests/__init__.py"
        ),
    ),
}


@pytest.mark.parametrize(("mode", "layout", "error"), ONE_NAME.values(), ids=ONE_NAME)
def test_two_modules_with_one_name_are_an_error_that_says_how_to_part_them(
    pytester, mode, layout, error
):
    for app in ("blog", "shop"):
        files = {f"apps/{app}/{p.format(app=app)}": t for p, t in layout.items()}
        files[f"apps/{app}/tests/test_{app}.py"] = BY_NAME
        write(
            pytester, {p: t.replace("patron", f"{app}_user") for p, t in files.items()}
        )
    # A subprocess: this suite's own importlib mode holds a module named tests.
    run = functools.partial(pytester.runpytest_subprocess, "-p", "no:randomly", mode)
    result = run()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    pythonpath = ", and add pythonpath = apps to the pytest config."
    assert result.stderr.lines[0].startswith(
        f"ERROR: factory_bot_modules: {error}{pythonpath} To leave it out, "
    )
    for path in re.split(
        ", | and ", error.split("path: create ")[1]
    ):  # the fix, pasted
        write(pytester, {path: ""})
    pytester.makeini("[pytest]\npythonpath = apps\n")
    run().assert_outcomes(passed=2)


def test_a_package_name_another_app_took_says_how_to_part_them(pytester):
    # Under prepend, each app's qa/ is the package qa; the factories directory isn't a package,
    # so blog's qa takes the name before shop's factory module imports.
    for app in ("blog", "shop"):
        write(
            pytester,
            {
                f"apps/{app}/qa/__init__.py": "",
                f"apps/{app}/qa/factories/{app}_patron.py": USER.replace(
                    "patron", f"{app}_patron"
                ),
                f"apps/{app}/qa/test_{app}.py": BY_NAME.replace(
                    "patron", f"{app}_patron"
                ),
            },
        )
    args = ("-p", "no:randomly", "--import-mode=prepend")
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    error = (
        "ERROR: factory_bot_modules: apps/shop/qa/factories/shop_patron.py would be the module"
        " 'qa.factories.shop_patron', but 'qa' is apps/blog/qa/. Give each its own package"
        " path: create apps/blog/__init__.py and apps/shop/__init__.py, and add pythonpath"
        " = apps to the pytest config. To leave it out, "
    )
    assert result.stderr.lines[0].startswith(error), result.stderr.lines[0]
    write(
        pytester, {"apps/blog/__init__.py": "", "apps/shop/__init__.py": ""}
    )  # pasted
    pytester.makeini("[pytest]\npythonpath = apps\n")
    # A fresh process: this one has blog's factory registered under its old name.
    pytester.runpytest_subprocess(*args).assert_outcomes(passed=2)


def test_a_symlinked_module_is_found(pytester, tmp_path_factory):
    target = tmp_path_factory.mktemp("elsewhere") / "factories.py"
    target.write_text(USER)
    (pytester.path / "tests").mkdir()
    (pytester.path / "tests/factories.py").symlink_to(target)
    write(pytester, {"tests/test_users.py": BY_NAME})
    pytester.runpytest().assert_outcomes(passed=1)


def test_a_module_a_test_imports_keeps_that_name(pytester):
    pytester.makeini("[pytest]\npythonpath = .\n")
    write(
        pytester,
        {
            "tests/factories.py": USER,
            "tests/test_users.py": BY_NAME.replace(
                "from factory_bot import build",
                "from factory_bot import build\nfrom tests.factories import patron",
            ),
        },
    )
    pytester.runpytest().assert_outcomes(passed=1)


@pytest.mark.parametrize(
    ("config", "section", "line"),
    [
        ("pytest.ini", "[pytest]\n", "pythonpath = tests"),
        ("pyproject.toml", "[tool.pytest.ini_options]\n", 'pythonpath = ["tests"]'),
    ],
)
def test_a_module_no_import_reaches_is_skipped_and_the_error_says_so(
    pytester, config, section, line
):
    (pytester.path / config).write_text(section)
    write(
        pytester,
        {
            "tests/conftest.py": "",
            "tests/factories.py": USER,
            "tests/test_users.py": BY_NAME,
        },
    )

    def run(*args):
        # A fresh process with the rootdir off sys.path, as the pytest script runs: this one
        # holds this suite's own tests package, and pytester's subprocess adds its cwd.
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        return subprocess.run(
            [sys.executable, "-P", "-m", "pytest", "-p", "no:randomly", *args],
            cwd=pytester.path,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )

    result = run("--import-mode=importlib")
    assert result.returncode == pytest.ExitCode.TESTS_FAILED
    assert (
        "No factory named 'patron', and none are registered: factory_bot_modules skipped"
        f" tests/factories.py (no sys.path entry reaches it: add {line} to {config})."
    ) in result.stdout
    (pytester.path / config).write_text(f"{section}{line}\n")  # the fix, pasted
    assert run("--import-mode=importlib").returncode == 0


WHILE_COLLECTING = {
    "class body": (
        "class TestUser:\n    patron = build('patron')\n\n"
        "    def test_it(self):\n        assert self.patron == {'name': 'u'}\n"
    ),
    "parametrize": (
        "@pytest.mark.parametrize('user', [build('patron')])\n"
        "def test_it(user):\n    assert user == {'name': 'u'}\n"
    ),
    "module constant": (
        "PATRON = build('patron')\n\ndef test_it():\n    assert PATRON == {'name': 'u'}\n"
    ),
}


@pytest.mark.parametrize(
    "args", [[], ["--import-mode=importlib"]], ids=["prepend", "importlib"]
)
@pytest.mark.parametrize("test", WHILE_COLLECTING.values(), ids=WHILE_COLLECTING.keys())
def test_a_factory_in_a_package_is_found_while_collecting(pytester, test, args):
    write(
        pytester,
        {
            "app/__init__.py": "",
            "app/factories.py": USER,
            "app/test_users.py": "import pytest\nfrom factory_bot import build\n\n"
            + test,
        },
    )
    pytester.runpytest("-p", "no:randomly", *args).assert_outcomes(passed=1)


def test_every_xdist_worker_finds_it_while_collecting(pytester):
    pytest.importorskip("xdist")
    write(
        pytester,
        {
            "app/__init__.py": "",
            "app/factories.py": USER,
            "app/test_users.py": "from factory_bot import build\n\n"
            + WHILE_COLLECTING["class body"],
        },
    )
    pytester.runpytest("-n", "2").assert_outcomes(passed=1)


def test_a_factory_outside_a_package_while_collecting_says_how_to_fix_it(pytester):
    # The guide's layout: tests import the module by the name tests/ on sys.path gives it.
    write(
        pytester,
        {
            "spec/conftest.py": "",
            "spec/factories.py": USER,
            "spec/test_users.py": "import pytest\nfrom factory_bot import build\n\n"
            + WHILE_COLLECTING["parametrize"],
            "spec/test_more.py": "from factory_bot import build\n\nPATRON = build('patron')\n",
            "spec/test_with_import.py": (  # collected last
                "from factories import patron\nfrom factory_bot import build\n\n"
                "def test_imported():\n    assert build(patron) == {'name': 'u'}\n"
            ),
        },
    )
    result = pytester.runpytest("-p", "no:randomly", "--continue-on-collection-errors")
    result.assert_outcomes(passed=1, errors=2)
    result.stdout.fnmatch_lines(
        [
            (
                "*No factory named 'patron', and none are registered: factory_bot_modules"
                " can't import spec/factories.py while collecting, since a factory module's"
                " name isn't settled until collection finishes: add `import factories` to"
                " conftest.py, or look the factory up inside a test or fixture."
            ),
        ]
    )
    tracebacks = [x for x in result.stdout.lines if x.startswith("E ")]
    assert sum("can't import spec/factories.py" in x for x in tracebacks) == 2
    clear_factories()  # in-process, the first run's spec/factories.py is still registered
    (pytester.path / "spec/conftest.py").write_text(
        "import factories\n"
    )  # the fix, pasted
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=2)


def test_a_factories_directory_while_collecting_says_to_make_it_a_package(pytester):
    # The guide's one-factory-per-module layout. Building post needs user's module too.
    write(
        pytester,
        {
            "spec/conftest.py": "",
            "spec/factories/user.py": USER,
            "spec/factories/post.py": (
                "from factory_bot import association, f, factory\n\n"
                "@factory(dict)\ndef post():\n    f.author = association('patron')\n"
            ),
            "spec/test_posts.py": (
                "import pytest\nfrom factory_bot import build\n\n"
                "@pytest.mark.parametrize('post', [build('post')])\n"
                "def test_it(post):\n    assert post['author'] == {'name': 'u'}\n"
            ),
        },
    )
    result = pytester.runpytest("-p", "no:randomly")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(
        [
            (
                "E   *No factory named 'post', and none are registered: factory_bot_modules"
                " can't import spec/factories/post.py and spec/factories/user.py while"
                " collecting, since a factory module's name isn't settled until collection"
                " finishes: create spec/factories/__init__.py, or look the factory up inside"
                " a test or fixture."
            ),
        ]
    )
    clear_factories()
    write(pytester, {"spec/factories/__init__.py": ""})  # the fix, pasted
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=1)


def test_modules_waiting_for_different_fixes_each_show_theirs(pytester):
    write(
        pytester,
        {
            "spec/conftest.py": "",
            "spec/factories.py": USER,
            "spec/shop/factories.py": ORDER,
            "lib/factories.py": ORDER.replace("order", "invoice"),
            "spec/test_a.py": "from factory_bot import build\n\nA = build('patron')\n",
        },
    )
    pytester.runpytest("-p", "no:randomly").stdout.fnmatch_lines(
        [
            (
                "E   *factory_bot_modules can't import lib/factories.py (add pythonpath = lib to"
                " the pytest config); spec/factories.py (add `import factories` to"
                " conftest.py); spec/shop/factories.py (create spec/shop/__init__.py) while"
                " collecting, since a factory module's name isn't settled until collection"
                " finishes: do as each says, or look the factory up inside a test or fixture."
            ),
        ]
    )


def test_an_association_missing_while_collecting_says_why(pytester):
    # A test module imports post's module, but nothing has imported the author's yet.
    write(
        pytester,
        {
            "spec/conftest.py": "",
            "spec/factories/user.py": USER,
            "spec/factories/post.py": (
                "from factory_bot import association, f, factory\n\n"
                "@factory(dict)\ndef post():\n    f.author = association('patron')\n"
            ),
            "spec/test_a.py": "from factories.post import post\n\ndef test_a():\n    pass\n",
            "spec/test_b.py": (
                "import pytest\nfrom factory_bot import build\n\n"
                "@pytest.mark.parametrize('post', [build('post')])\n"
                "def test_b(post):\n    pass\n"
            ),
        },
    )
    result = pytester.runpytest("-p", "no:randomly")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(
        [
            (
                "E   *Factory 'post': 'author' is an association to 'patron', but no factory"
                " named 'patron' is registered: factory_bot_modules can't import"
                " spec/factories/user.py while collecting, *: create"
                " spec/factories/__init__.py, or look the factory up inside a test or fixture."
                " Factories: post"
            ),
        ]
    )


def test_a_broken_factory_module_while_collecting_shows_only_its_error(pytester):
    write(
        pytester,
        {
            "app/__init__.py": "",
            "app/factories.py": "1 / 0\n",
            "app/test_users.py": "from factory_bot import build\n\nPATRON = build('patron')\n",
        },
    )
    result = pytester.runpytest("-p", "no:randomly")
    result.stdout.fnmatch_lines(
        [
            (
                "E   factory_bot.FactoryError: factory_bot_modules: importing app/factories.py"
                " failed: ZeroDivisionError: division by zero (app/factories.py:1).*"
            )
        ]
    )
    assert "pytest_plugin.py" not in result.stdout.str()


def test_a_module_whose_name_isnt_settled_waits_for_collection_to_finish(pytester):
    # When test_a.py looks up order, only the rootdir reaches units/factories/users.py, as
    # units.factories.users; collecting units/test_users.py then puts units/ on sys.path,
    # and the import there names it factories.users.
    write(
        pytester,
        {
            "conftest.py": "",
            "shop/__init__.py": "",
            "shop/factories.py": ORDER,
            "test_a.py": "from factory_bot import build\n\nORDER = build('order')\n\n"
            "def test_a():\n    assert ORDER == {'total': 5}\n",
            "units/factories/users.py": USER,
            "units/test_users.py": (
                "import sys\nfrom factory_bot import build\nfrom factories.users import patron\n\n"
                "def test_one_name():\n"
                "    assert 'units.factories.users' not in sys.modules\n"
                "    assert build(patron) == {'name': 'u'}\n"
            ),
        },
    )
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=2)


def test_a_package_module_a_sys_path_entry_inside_its_package_reaches_waits(pytester):
    # spec/ is both a package and on sys.path: spec.factories and factories are one file.
    pytester.makeini("[pytest]\npythonpath = spec\n")
    write(
        pytester,
        {
            "spec/__init__.py": "",
            "spec/factories.py": USER,
            "spec/test_a.py": "import pytest\nfrom factory_bot import build\n\n"
            + WHILE_COLLECTING["parametrize"],
            "spec/test_b.py": (
                "from factories import patron\nfrom factory_bot import build\n\n"
                "def test_b():\n    assert build(patron) == {'name': 'u'}\n"
            ),
        },
    )
    result = pytester.runpytest("-p", "no:randomly", "--continue-on-collection-errors")
    result.assert_outcomes(passed=1, errors=1)
    tracebacks = [x for x in result.stdout.lines if x.startswith("E ")]
    assert any("can't import spec/factories.py" in x for x in tracebacks), tracebacks


def test_a_package_init_waiting_for_collection_is_imported_by_its_package_name(
    pytester,
):
    pytester.makeini("[pytest]\npythonpath = spec\n")
    write(
        pytester,
        {
            "spec/__init__.py": "",
            "spec/factories/__init__.py": USER,
            "spec/factories/orders.py": ORDER,
            "spec/test_a.py": "import pytest\nfrom factory_bot import build\n\n"
            + WHILE_COLLECTING["parametrize"],
        },
    )
    result = pytester.runpytest("-p", "no:randomly", "--import-mode=importlib")
    tracebacks = [x for x in result.stdout.lines if x.startswith("E ")]
    assert any(
        "import spec/factories/__init__.py and spec/factories/orders.py while" in x
        and "add `import factories, factories.orders` to conftest.py" in x
        for x in tracebacks
    ), tracebacks


def test_a_later_miss_looks_again_once_sys_path_has_changed(pytester):
    # Until shop/test_shop.py is collected, nothing puts the rootdir on sys.path.
    write(
        pytester,
        {
            "a/test_a.py": "from factory_bot import build\n\nA = build('patron')\n",
            "shop/__init__.py": "",
            "shop/factories.py": USER,
            "shop/test_shop.py": "from factory_bot import build\n\n"
            + WHILE_COLLECTING["module constant"],
        },
    )
    result = pytester.runpytest("-p", "no:randomly", "--continue-on-collection-errors")
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(
        [
            (
                "*No factory named 'patron', and none are registered: factory_bot_modules can't"
                " import shop/factories.py while collecting, since a factory module's name"
                " isn't settled until collection finishes: add pythonpath = . to the pytest"
                " config, or look the factory up inside a test or fixture."
            )
        ]
    )
    clear_factories()
    pytester.makeini("[pytest]\npythonpath = .\n")  # the fix, pasted
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=1)


def test_a_later_miss_looks_again_once_another_package_is_imported(pytester):
    # Under importlib, collecting pkg_b imports the package without touching sys.path.
    for pkg, name in (("pkg_a", "patron"), ("pkg_b", "order")):
        write(
            pytester,
            {
                f"{pkg}/__init__.py": "",
                f"{pkg}/factories.py": USER if name == "patron" else ORDER,
                f"{pkg}/test_{pkg}.py": "from factory_bot import build\n\n"
                f"X = build({name!r})\n\ndef test_it():\n    assert X\n",
            },
        )
    pytester.runpytest("-p", "no:randomly", "--import-mode=importlib").assert_outcomes(
        passed=2
    )


def test_values_built_while_collecting_are_the_same_whatever_was_collected(pytester):
    write(
        pytester,
        {
            "app/__init__.py": "",
            "app/factories.py": (
                "from factory_bot import f, factory, fake\n\n"
                "@factory(dict)\ndef patron():\n    f.name = fake.name\n"
            ),
            "app/test_a.py": (
                "from factory_bot import build, fake\n\n"
                "A = [build('patron'), fake.word()]\n\ndef test_a():\n    pass\n"
            ),
            "app/test_b.py": (
                "from pathlib import Path\nfrom factory_bot import build, fake\n\n"
                "B = [build('patron'), fake.word()]\n\n"
                "def test_b():\n    Path('b').write_text(repr(B))\n"
            ),
        },
    )

    def built(*args):
        pytester.runpytest("-p", "no:randomly", *args).assert_outcomes(
            passed=len(args) or 2
        )
        return (pytester.path / "b").read_text()

    assert built() == built("app/test_b.py")


@pytest.mark.parametrize(
    "args", [[], ["--import-mode=importlib"]], ids=["prepend", "importlib"]
)
def test_a_child_can_load_before_its_parent(pytester, args):
    # One factory per file: discovery imports a_child.py first, and nothing imports the parent's.
    write(
        pytester,
        {
            "app/__init__.py": "",
            "app/factories/__init__.py": "",
            "app/factories/a_child.py": (
                "from factory_bot import f, factory\n\n"
                "@factory(parent='patron')\ndef child():\n    f.role = 'child'\n"
            ),
            "app/factories/b_users.py": USER,
            "app/test_users.py": (
                "from factory_bot import build\n\nCHILD = build('child')\n\n"
                "def test_it():\n    assert CHILD == {'name': 'u', 'role': 'child'}\n"
                "    assert build('child') == CHILD\n"
            ),
        },
    )
    pytester.runpytest("-p", "no:randomly", *args).assert_outcomes(passed=1)


def test_a_package_under_the_rootdir_no_import_reaches_names_the_pythonpath(pytester):
    # A src layout whose package isn't installed.
    write(
        pytester,
        {
            "src/shopapp/__init__.py": "",
            "src/shopapp/models.py": "Patron = dict\n",
            "tests/factories.py": "from shopapp.models import Patron\n" + USER,
            "tests/test_users.py": BY_NAME,
        },
    )
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            (
                "ERROR: factory_bot_modules: importing tests/factories.py failed:"
                " ModuleNotFoundError: No module named 'shopapp' (tests/factories.py:1)."
                " No sys.path entry reaches src/shopapp: add pythonpath = src to the pytest"
                " config. To leave it out, *"
            )
        ]
    )
    pytester.makeini("[pytest]\npythonpath = src\n")  # the fix, pasted
    pytester.runpytest().assert_outcomes(passed=1)


def test_an_import_failure_names_the_line_in_your_code(pytester):
    write(
        pytester,
        {
            "tests/helpers.py": "import json\n\ndef load():\n    return json.loads('')\n",
            "tests/factories.py": "import helpers\n\nhelpers.load()\n",
            "tests/test_users.py": BY_NAME,
        },
    )
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            (
                "ERROR: factory_bot_modules: importing tests/factories.py failed: JSONDecodeError:"
                " * (tests/helpers.py:4, from tests/factories.py:3). To leave it out, *"
            ),
        ]
    )


SKIPS = "import pytest\n\npytest.importorskip('no_such_lib_for_factory_bot')\n" + USER


def test_a_module_that_skips_is_left_out(pytester):
    write(
        pytester,
        {
            "tests/factories.py": SKIPS,
            "tests/test_optional.py": "from factories import patron  # noqa: F401\n",
            "tests/test_core.py": "def test_core():\n    pass\n",
        },
    )
    pytester.runpytest().assert_outcomes(passed=1, skipped=1)


def test_a_module_that_exits_fails_the_run(pytester):
    write(
        pytester,
        {
            "tests/factories.py": "raise SystemExit(2)\n",
            "tests/test_core.py": "def test_core():\n    pass\n",
        },
    )
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            (
                "ERROR: factory_bot_modules: importing tests/factories.py failed:"
                " SystemExit: 2 (tests/factories.py:1). To leave it out, *"
            )
        ]
    )


def test_module_level_fake_values_are_the_same_whatever_was_collected(pytester):
    write(
        pytester,
        {
            "tests/factories.py": "from factory_bot import fake\n\nCITY = fake.city()\n",
            "tests/test_a.py": (
                "import pytest\nfrom factory_bot import fake\n\n"
                "@pytest.mark.parametrize('word', [fake.word()])\n"
                "def test_a(word):\n    pass\n"
            ),
            "tests/test_b.py": (
                "from pathlib import Path\n\ndef test_b():\n"
                "    import factories\n    Path('city').write_text(factories.CITY)\n"
            ),
        },
    )

    def city(*args):
        pytester.runpytest("-p", "no:randomly", *args).assert_outcomes(
            passed=len(args) or 2
        )
        return (pytester.path / "city").read_text()

    assert city() == city("tests/test_b.py")


def test_a_module_matched_twice_through_a_symlink_is_imported_once(pytester):
    write(pytester, {"shared/factories.py": USER, "tests/test_users.py": BY_NAME})
    (pytester.path / "tests/factories.py").symlink_to(
        pytester.path / "shared/factories.py"
    )
    pytester.makeini("[pytest]\npythonpath = .\n")
    pytester.runpytest().assert_outcomes(passed=1)


def test_when_no_module_matches_the_error_says_so(pytester):
    write(pytester, {"tests/test_users.py": BY_NAME})
    result = pytester.runpytest()
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        [
            (
                "*No factory named 'patron', and none are registered: factory_bot_modules found no"
                " module matching ?*?/factories.py or ?*?/factories/?.py under *, outside"
                " virtualenvs: import the module that defines it, or change the globs."
            )
        ]
    )


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = set(sys.modules)
    yield tmp_path
    for name in set(sys.modules) - before:
        del sys.modules[name]


def test_discover_imports_the_matches_once(tree):
    (tree / "factories").mkdir()
    (tree / "factories/orders.py").write_text(ORDER)
    sys.path.insert(0, str(tree))
    assert discover("**/factories/*.py", root=tree) == ["factories.orders"]
    assert discover("**/factories/*.py", root=tree) == ["factories.orders"]
    assert build("order") == {"total": 5}


def test_a_package_module_is_its_package_path(tree):
    (tree / "shop/factories").mkdir(parents=True)
    (tree / "shop/__init__.py").write_text("")
    (tree / "shop/factories/__init__.py").write_text(ORDER)
    sys.path.insert(0, str(tree))
    assert discover(root=tree) == ["shop.factories"]


def test_an_empty_module_is_left_alone_and_skipped_ones_share_their_reason(tree):
    (tree / "tests/factories").mkdir(parents=True)
    (tree / "tests/factories/__init__.py").write_text("\n")
    (tree / "tests/factories/orders.py").write_text(ORDER)
    (tree / "tests/factories/users.py").write_text(USER)
    assert discover(root=tree) == []
    with pytest.raises(
        FactoryError,
        match=r"discover\(\) skipped tests/factories/orders\.py and tests/factories/users\.py"
        r" \(no sys\.path entry reaches it: put \S+/tests on sys\.path\)\.$",
    ):
        build("order")


def test_a_sys_path_entry_above_root_doesnt_name_a_module(tree):
    # As the working directory does, for a script run from above the project.
    (tree / "proj/tests").mkdir(parents=True)
    (tree / "proj/tests/factories.py").write_text(ORDER)
    sys.path.insert(0, str(tree))
    assert discover(root=tree / "proj") == []
    with pytest.raises(FactoryError, match=r"put .*proj/tests on sys\.path"):
        build("order")


@pytest.mark.parametrize("module", ["factories.py", "shop/factories.py"])
def test_discover_skips_a_module_no_import_reaches(tree, module):
    (tree / "shop").mkdir()
    (tree / "shop/__init__.py").write_text("")  # a package: none reaches it either
    (tree / module).write_text(ORDER)
    assert discover(root=tree) == []
    with pytest.raises(
        FactoryError,
        match=rf"^No factory named 'order', and none are registered: discover\(\) skipped"
        rf" {re.escape(module)} \(no sys\.path entry reaches it: put {re.escape(str(tree))}"
        r" on sys\.path\)\.$",
    ):
        build("order")


def test_a_close_name_doesnt_hide_a_skipped_module(tree):
    (tree / "factories.py").write_text(ORDER)

    @factory(dict)
    def orders():
        f.total = 0

    discover(root=tree)
    with pytest.raises(
        FactoryError,
        match=r"^No factory named 'order'\. Did you mean 'orders'\? discover\(\) skipped"
        r" factories\.py \(no sys\.path entry reaches it: put .* on sys\.path\)\.$",
    ):
        build("order")


def test_a_missing_submodule_of_an_importable_package_names_no_sys_path_entry(tree):
    # vendor/json is under root, but `import json` already finds the standard library's.
    (tree / "vendor/json").mkdir(parents=True)
    (tree / "vendor/json/__init__.py").write_text("")
    (tree / "factories.py").write_text("import json.no_such_submodule\n")
    sys.path.insert(0, str(tree))
    with pytest.raises(FactoryError) as excinfo:
        discover(root=tree)
    assert str(excinfo.value) == (
        "discover(): importing factories.py failed: ModuleNotFoundError: No module named"
        " 'json.no_such_submodule' (factories.py:1)."
    )


def test_a_syntax_error_names_its_line(tree):
    (tree / "factories.py").write_text("x = 1\ndef (:\n")
    sys.path.insert(0, str(tree))
    with pytest.raises(
        FactoryError,
        match=r"^discover\(\): importing factories\.py failed: SyntaxError: .* \(factories\.py:2\)\.$",
    ):
        discover(root=tree)


def test_two_modules_with_one_name_are_an_error(tree):
    for app in ("billing", "orders"):
        (tree / app / "tests").mkdir(parents=True)
        (tree / app / "tests/factories.py").write_text("X = 1\n")
        sys.path.insert(0, str(tree / app / "tests"))
    clash = (
        r"^discover\(\): billing/tests/factories\.py would be the module 'factories', but"
        r" 'factories' is orders/tests/factories\.py\. Give each its own package path: create"
        r" billing/__init__\.py, billing/tests/__init__\.py, orders/__init__\.py and"
        r" orders/tests/__init__\.py"
    )
    with pytest.raises(
        FactoryError, match=rf"{clash}, and put {re.escape(str(tree))} on sys\.path\.$"
    ):
        discover(root=tree)
    sys.path.insert(0, str(tree))
    with pytest.raises(FactoryError, match=rf"{clash}\.$"):
        discover(root=tree)
    del sys.modules["factories"]  # a fresh process
    for package in ("billing", "billing/tests", "orders", "orders/tests"):  # the fix
        (tree / package / "__init__.py").write_text("")
    assert discover(root=tree) == ["billing.tests.factories", "orders.tests.factories"]


def test_a_module_named_like_one_already_imported_is_an_error(tree):
    (tree / "factories").mkdir()
    (tree / "factories/json.py").write_text("X = 1\n")
    sys.path.insert(0, str(tree / "factories"))
    with pytest.raises(
        FactoryError,
        match=r"^discover\(\): factories/json\.py would be the module 'json', but 'json' is"
        r" .*json/\. Rename one, or narrow the globs\.$",
    ):
        discover(root=tree)


def test_discover_needs_a_root():
    with pytest.raises(TypeError, match="root"):
        discover()  # pyright: ignore[reportCallIssue]


def test_discover_leaves_out_a_module_that_skips(tree):
    (tree / "factories.py").write_text(SKIPS)
    sys.path.insert(0, str(tree))
    assert discover(root=tree) == []
    with pytest.raises(
        FactoryError,
        match=r"^No factory named 'patron', and none are registered: discover\(\) skipped"
        r" factories\.py \(it called pytest\.skip: could not import"
        r" 'no_such_lib_for_factory_bot'.*\)\.$",
    ):
        build("patron")


def test_an_interrupt_while_importing_stays_an_interrupt(tree):
    (tree / "factories.py").write_text("raise KeyboardInterrupt\n")
    sys.path.insert(0, str(tree))
    with pytest.raises(KeyboardInterrupt):
        discover(root=tree)
