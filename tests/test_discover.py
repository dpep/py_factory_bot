"""discover() and the plugin's factory_bot_modules: factory modules imported before any test."""

import subprocess
import sys

import pytest

from factory_bot import FactoryError, build, discover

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
    assert discover("**/factories/*.py", root=tree) == ["orders"]
    assert discover("**/factories/*.py", root=tree) == ["orders"]
    assert build("order") == {"total": 5}


def test_two_modules_with_one_name_are_an_error(tree):
    for app in ("billing", "orders"):
        (tree / app).mkdir()
        (tree / app / "factories.py").write_text("")
    with pytest.raises(
        FactoryError,
        match=r"^discover\(\): orders/factories\.py and billing/factories\.py would both"
        r" be the module 'factories'\. Add an __init__\.py to each directory, so each"
        r" is a package, or narrow the globs\.$",
    ):
        discover(root=tree)


def test_a_module_named_like_one_already_imported_is_an_error(tree):
    (tree / "factories").mkdir()
    (tree / "factories/json.py").write_text("")
    with pytest.raises(
        FactoryError,
        match=r"^discover\(\): factories/json\.py would be the module 'json', but that is .*json/__init__\.py\.",
    ):
        discover(root=tree)
