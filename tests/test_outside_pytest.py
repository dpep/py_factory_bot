"""Outside pytest, a lookup by name that misses imports the factory module that defines it."""

import os
import re
import subprocess
import sys
import types
from dataclasses import dataclass
from pathlib import Path

import pytest

from factory_bot import (
    FactoryError,
    _core,
    _discover,
    association,
    build,
    discover,
    f,
    factory,
)

COMPANY = """
from factory_bot import f, factory

@factory(dict)
def company():
    f.name = "Acme"
"""

OFFICE = """
from factory_bot import association, f, factory

@factory(dict)
def office():
    f.floor = 1
    f.company = association("company")
"""

HQ = """
import factory_bot as fb
from factory_bot import f

@fb.factory(parent="office")
def hq():
    f.floor = 9
"""

# Mentions office, defines none.
UNRELATED = """
from factory_bot import f, factory

@factory(dict)
def widget():
    f.label = "office"

def office_label():
    return "office"
"""

# The project's own factory modules: a dependency may have one too (dateutil.tz._factories).
FACTORY_MODULES = (
    "print(sorted(m for m, module in sys.modules.items() if m.endswith('factories')"
    " and 'site-packages' not in (getattr(module, '__file__', None) or '')))"
)


def write(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


@pytest.fixture
def project(tmp_path):
    write(
        tmp_path,
        {
            "pyproject.toml": "",
            "company/__init__.py": "",
            "company/factories.py": COMPANY,
            "app/__init__.py": "",
            "app/factories.py": OFFICE,
            "hq/__init__.py": "",
            "hq/factories.py": HQ,
            "unrelated/__init__.py": "",
            "unrelated/factories.py": UNRELATED + "raise SystemExit('imported')\n",
        },
    )
    return tmp_path


def run(project, script, *, path="seed.py", cwd=None, env=None):
    """Run a script as `python path` from cwd, in a fresh process."""
    write(project, {path: f"import sys\n\nfrom factory_bot import *\n\n{script}"})
    clean = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    return subprocess.run(
        [sys.executable, str(project / path)],
        cwd=cwd or project,
        env={**clean, **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_script_builds_by_name_importing_only_the_modules_it_needs(project):
    result = run(project, f"print(build('hq'))\n{FACTORY_MODULES}\n")
    assert result.stderr == ""
    assert result.stdout.splitlines() == [
        "{'floor': 9, 'company': {'name': 'Acme'}}",
        "['app.factories', 'company.factories', 'hq.factories']",
    ]


def test_nothing_is_imported_when_nothing_misses(project):
    script = f"@factory(dict)\ndef desk():\n    f.legs = 4\n\nbuild('desk')\n{FACTORY_MODULES}\n"
    result = run(project, script)
    assert result.stdout.splitlines() == ["[]"]


def test_a_factory_the_scan_cant_see_falls_back_to_importing_every_module(project):
    write(
        project,
        {
            "unrelated/factories.py": UNRELATED,
            # Defined inside a function, so no top-level def names it.
            "app/factories.py": "def define():\n"
            + OFFICE.replace("\n", "\n    ")
            + "\ndefine()\n",
        },
    )
    result = run(project, f"print(build('office'))\n{FACTORY_MODULES}\n")
    assert result.stderr == ""
    assert result.stdout.splitlines() == [
        "{'floor': 1, 'company': {'name': 'Acme'}}",
        "['app.factories', 'company.factories', 'hq.factories', 'unrelated.factories']",
    ]


def test_an_unknown_name_says_what_was_searched_and_what_was_skipped(project):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    write(project, {"tools/factories.py": COMPANY.replace("company", "tool")})
    # From scripts/, sys.path reaches tools/factories.py only as a top-level 'factories'.
    result = run(project, "build('ofice')\n", path="scripts/seed.py")
    root = re.escape(str(project.resolve()))
    assert re.search(
        r"FactoryError: No factory named 'ofice', and none are registered: factory_bot"
        r" searched \*\*/factories\.py and \*\*/factories/\*\.py under"
        rf" {root}, outside virtualenvs, and skipped app/factories\.py,"
        r" company/factories\.py, hq/factories\.py and unrelated/factories\.py"
        r" \(no sys\.path entry reaches it: run `python -m scripts\.seed` from"
        rf" {root}, or put {root} on sys\.path\); tools/factories\.py"
        rf" \(no sys\.path entry reaches it: put {root}/tools on sys\.path\)\.\n$",
        result.stderr,
    ), result.stderr


@pytest.mark.parametrize("marker", [".git", "pyproject.toml", "manage.py"])
def test_the_root_is_the_nearest_directory_above_that_marks_a_project(project, marker):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    (project / "pyproject.toml").unlink()
    if marker == ".git":
        subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    else:
        (project / marker).write_text("")
    (project / "sub").mkdir()
    result = run(
        project,
        "print(build('company'))\n",
        cwd=project / "sub",
        env={"PYTHONPATH": str(project)},
    )
    assert result.stdout.splitlines() == ["{'name': 'Acme'}"], result.stderr


def test_a_module_imported_lazily_draws_no_fake_values_from_the_caller(project):
    write(
        project,
        {
            "company/factories.py": f"from factory_bot import fake\nWORD = fake.word()\n{COMPANY}"
        },
    )
    script = (
        "fake.seed(1)\nbuild('company')\nafter = fake.word()\n"
        "fake.seed(1)\nprint(after == fake.word())\n"
    )
    result = run(project, script)
    assert result.stdout.splitlines() == ["True"], result.stderr


def test_a_modules_import_time_values_are_the_same_under_pytest_and_in_a_script(
    tmp_path,
):
    show = "import company.factories\nprint(f'WORD={company.factories.WORD}')\n"
    write(
        tmp_path,
        {
            "pyproject.toml": "",
            "company/__init__.py": "",
            "company/factories.py": f"from factory_bot import fake\nWORD = fake.word()\n{COMPANY}",
            "test_word.py": f"def test_word():\n    {show.replace(chr(10), chr(10) + '    ')}",
        },
    )
    lazily = run(tmp_path, f"build('company')\n{show}")
    discovered = run(tmp_path, f"discover(root={str(tmp_path)!r})\n{show}")
    under_pytest = run(
        tmp_path,
        "import pytest\n\npytest.main(['-s', '-p', 'no:randomly', 'test_word.py'])\n",
        path="run_pytest.py",
    )
    words = [
        re.findall(r"WORD=(\w+)", r.stdout) for r in (lazily, discovered, under_pytest)
    ]
    assert words[0] == words[1] == words[2] != [], words


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """In this process, as `python -c` run from tmp_path: no plugin root, nothing scanned yet."""
    monkeypatch.setattr(_core, "_root", None)
    monkeypatch.setattr(_discover, "_scanned", {})
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    monkeypatch.delattr(sys.modules["__main__"], "__file__", raising=False)
    monkeypatch.chdir(tmp_path)
    _discover._factory_modules.cache_clear()
    before = set(sys.modules)
    yield tmp_path
    _discover._factory_modules.cache_clear()
    for name in set(sys.modules) - before:
        del sys.modules[name]


@pytest.fixture
def reads(monkeypatch):
    """The files the scan reads, in order."""
    read, paths = _discover._names_defined, []

    def counting(path):
        paths.append(path.relative_to(path.parents[1]).as_posix())
        return read(path)

    monkeypatch.setattr(_discover, "_names_defined", counting)
    return paths


def test_a_second_miss_reads_no_file_again_and_discover_releases_the_cache(
    project, tree, reads
):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    build("office")
    assert reads == [
        "app/factories.py",
        "company/factories.py",
        "hq/factories.py",
        "unrelated/factories.py",
    ]
    build("widget")
    assert len(reads) == 4
    assert _discover._scanned
    discover(root=project)
    assert _discover._scanned == {}


def test_a_file_edited_between_misses_is_read_again(project, tree, reads):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    build("office")
    with (project / "unrelated/factories.py").open("a") as file:
        file.write("\n@factory(dict)\ndef desk():\n    pass\n")
    reads.clear()
    assert build("desk") == {}
    assert reads == ["unrelated/factories.py"]


def test_modules_created_or_deleted_between_misses_are_seen(project, tree):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    build("office")
    (project / "unrelated/factories.py").unlink()
    write(
        project,
        {
            "desks/__init__.py": "",
            "desks/factories.py": COMPANY.replace("company", "desk"),
        },
    )
    assert build("desk") == {"name": "Acme"}


def test_the_fallback_releases_the_cache(project, tree):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    with pytest.raises(FactoryError, match="factory_bot searched"):
        build("nothing")
    assert _discover._scanned == {}


# In this process, so coverage sees the lookup: the rest run as scripts.


def test_an_unknown_name_with_nothing_skipped_says_to_import_its_module(project, tree):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    with pytest.raises(FactoryError) as excinfo:
        build("ofice")
    assert str(excinfo.value) == (
        "No factory named 'ofice'. Did you mean 'office'? factory_bot searched"
        f" **/factories.py and **/factories/*.py under {project.resolve()}, outside"
        " virtualenvs: import the module that defines it."
    )


NO_PROJECT = (
    "holds a pytest config file, .git, pyproject.toml or manage.py, so factory_bot can't tell where your factory"
    " modules are: import the module that defines it, or call"
    " `factory_bot.discover(root=...)` first, with your project's directory."
)


def test_with_no_project_above_the_working_directory_a_miss_says_to_discover(
    project, tree
):
    (project / "pyproject.toml").unlink()
    before = set(sys.modules)
    with pytest.raises(FactoryError) as excinfo:
        build("plant")
    assert str(excinfo.value) == (
        "No factory named 'plant', and none are registered: no directory at or above"
        f" {project.resolve()} {NO_PROJECT}"
    )
    assert set(sys.modules) == before


def run_from(monkeypatch, script):
    """As `python script`: the running script's file."""
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("")
    monkeypatch.setattr(sys.modules["__main__"], "__file__", str(script), raising=False)


def test_the_project_is_found_from_the_working_directory_not_the_script(
    tree, monkeypatch
):
    # A console script, in a virtualenv inside a git clone such as ~/.pyenv.
    write(
        tree,
        {
            "pyenv/.git/HEAD": "",
            "proj/pyproject.toml": "",
            "proj/rugs/__init__.py": "",
            "proj/rugs/factories.py": COMPANY.replace("company", "rug"),
        },
    )
    run_from(monkeypatch, tree / "pyenv/versions/env/bin/seed")
    sys.path.insert(0, str(tree / "proj"))
    monkeypatch.chdir(tree / "proj")
    assert build("rug") == {"name": "Acme"}


def test_a_script_run_from_outside_any_project_is_told_where_to_run(tree, monkeypatch):
    write(tree, {"proj/pyproject.toml": "", "proj/tests/factories.py": COMPANY})
    run_from(monkeypatch, tree / "proj/seed.py")
    (tree / "elsewhere").mkdir()
    monkeypatch.chdir(tree / "elsewhere")
    with pytest.raises(FactoryError) as excinfo:
        build("kiln")
    proj, cwd = (tree / "proj").resolve(), (tree / "elsewhere").resolve()
    assert str(excinfo.value) == (
        f"No factory named 'kiln', and none are registered: run seed.py from {proj}, its"
        f" project: factory_bot looks for factory modules in the working directory, {cwd},"
        " which is in no project."
    )


@pytest.mark.parametrize(
    ("name", "factories"),
    [
        ("bellows", {"other/factories.py": ""}),  # a miss
        (
            "anvil",
            {  # two definitions
                "other/a/__init__.py": "",
                "other/b/__init__.py": "",
                "other/a/factories.py": COMPANY.replace("company", "anvil"),
                "other/b/factories.py": COMPANY.replace("company", "anvil"),
            },
        ),
    ],
)
def test_a_script_run_from_another_project_is_told_where_to_run(
    tree, monkeypatch, name, factories
):
    write(
        tree,
        {
            "proj/pyproject.toml": "",
            "proj/tests/factories.py": COMPANY,
            "other/pyproject.toml": "",
            **factories,
        },
    )
    run_from(monkeypatch, tree / "proj/seed.py")
    monkeypatch.chdir(tree / "other")
    sys.path.insert(0, str(tree / "other"))  # as `python -m` from there
    with pytest.raises(FactoryError) as excinfo:
        build(name)
    proj, other = (tree / "proj").resolve(), (tree / "other").resolve()
    assert str(excinfo.value).endswith(
        f". Or run seed.py from {proj}, its project: factory_bot looks for factory modules in"
        f" the working directory's project, {other}."
    )


def test_a_console_script_isnt_told_to_run_from_its_virtualenv(tree, monkeypatch):
    write(tree, {"pyenv/.git/HEAD": "", "proj/pyproject.toml": ""})
    run_from(monkeypatch, tree / "pyenv/versions/env/bin/seed")
    monkeypatch.chdir(tree / "proj")
    with pytest.raises(FactoryError, match="factory_bot searched") as excinfo:
        build("trowel")
    assert "run seed" not in str(excinfo.value)


def test_a_module_installed_in_the_virtualenv_isnt_told_where_to_run(tree, monkeypatch):
    # python -m tool: __main__ is a .py file under sys.prefix, in some other project.
    write(tree, {"proj/pyproject.toml": ""})
    tool = Path(sys.prefix).resolve() / "tool.py"
    monkeypatch.setattr(_discover, "_script", lambda: tool)
    monkeypatch.chdir(tree / "proj")
    with pytest.raises(FactoryError, match="factory_bot searched") as excinfo:
        build("ladle")
    assert "run tool.py" not in str(excinfo.value)


def test_a_config_file_that_cant_be_parsed_is_named(tree, monkeypatch):
    write(tree, {"pyproject.toml": "[tool.black\n", "proj/.git/HEAD": ""})
    monkeypatch.chdir(tree / "proj")
    with pytest.raises(FactoryError) as excinfo:
        build("spindle")
    assert str(excinfo.value).startswith(
        f"factory_bot can't read {(tree / 'pyproject.toml').resolve()}, which pytest reads"
        " for its config: TOMLDecodeError: Expected ']'"
    )
    assert str(excinfo.value).endswith(": fix it, as pytest refuses it too.")


@pytest.mark.parametrize("marker", ["manage.py", "pyproject.toml"])
def test_a_pytest_config_above_a_marker_makes_the_project(tree, monkeypatch, marker):
    write(
        tree,
        {
            "pytest.ini": "[pytest]\nfactory_bot_modules = services/api/specs/factories.py\n",
            f"services/api/{marker}": "",  # no pytest section
            "services/api/specs/factories.py": COMPANY.replace("company", "kettle"),
            "services/api/legacy/factories.py": "raise SystemExit('imported')\n"
            + COMPANY.replace("company", "kettle"),
        },
    )
    sys.path.insert(0, str(tree / "services/api"))
    monkeypatch.chdir(tree / "services/api")
    assert build("kettle") == {"name": "Acme"}


def test_a_miss_with_no_project_keeps_what_discover_said(tree):
    # tree, on sys.path, is above the root: no entry reaches the module.
    write(tree, {"sub/factories.py": COMPANY.replace("company", "fern")})
    discover(root=tree / "sub")
    with pytest.raises(FactoryError, match=r"discover\(\) skipped factories\.py"):
        build("fern")


def test_the_project_follows_the_working_directory(tree, monkeypatch):
    for name in ("vase", "urn"):
        write(
            tree,
            {
                f"{name}_proj/pyproject.toml": "",
                f"{name}_proj/{name}s/__init__.py": "",
                f"{name}_proj/{name}s/factories.py": COMPANY.replace("company", name),
            },
        )
        sys.path.insert(0, str(tree / f"{name}_proj"))
    monkeypatch.chdir(tree / "vase_proj")
    assert build("vase") == {"name": "Acme"}
    monkeypatch.chdir(tree / "urn_proj")
    assert build("urn") == {"name": "Acme"}


def test_a_miss_while_its_module_imports_doesnt_import_it_again(project, tree, capsys):
    (project / "unrelated/factories.py").write_text(UNRELATED)
    # Builds a factory it defines further down, so reading it finds this module mid-import.
    early = "from factory_bot import build\n\nprint('importing')\nbuild('lamp')\n"
    lamp = "\n@factory(dict)\ndef lamp():\n    pass\n"
    write(project, {"app/factories.py": early + OFFICE + lamp})
    with pytest.raises(FactoryError) as excinfo:
        build("office")
    assert capsys.readouterr().out == "importing\n"
    assert str(excinfo.value) == (
        "factory_bot: importing app/factories.py failed: FactoryError: No factory named"
        " 'lamp': app/factories.py has a top-level `def lamp`, but importing it didn't define"
        " that factory: decorate it with @factory, and look the factory up only below it."
        " Factories: company, hq, widget (app/factories.py:4)."
    )


@pytest.mark.parametrize(("root", "file"), [("real", "link"), ("link", "real")])
def test_a_path_through_a_symlink_is_shown_relative_to_the_root(
    tree, monkeypatch, root, file
):
    # As /tmp is /private/tmp on macOS.
    (tree / "real").mkdir()
    (tree / "link").symlink_to(tree / "real")
    monkeypatch.setattr(_core, "_root", str(tree / root))
    assert _core._path(str(tree / file / "factories.py")) == "factories.py"
    assert _core._path("/elsewhere/factories.py") == "/elsewhere/factories.py"


def test_a_path_outside_the_root_is_resolved_once(tree, monkeypatch):
    # A site per attribute: a factory module outside the root would resolve it per line.
    resolved = []
    realpath = os.path.realpath
    monkeypatch.setattr(
        os.path, "realpath", lambda p: resolved.append(p) or realpath(p)
    )
    outside = str(tree.parent / "elsewhere" / "factories.py")
    for _ in range(3):
        assert _core._path(outside) == outside
    assert resolved.count(outside) == 1


def test_a_script_run_by_its_path_is_told_to_run_as_a_module(tree, monkeypatch):
    write(
        tree,
        {
            "pyproject.toml": "",
            "kiosks/__init__.py": "",
            "kiosks/factories.py": COMPANY.replace("company", "kiosk"),
            "scripts/seed.py": "from factory_bot import build\n\nprint(build('kiosk'))\n",
        },
    )
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(tree)])
    monkeypatch.setattr(
        sys.modules["__main__"],
        "__file__",
        str(tree / "scripts/seed.py"),
        raising=False,
    )
    with pytest.raises(FactoryError) as excinfo:
        build("kiosk")
    root = tree.resolve()
    assert str(excinfo.value).endswith(
        f"(no sys.path entry reaches it: run `python -m scripts.seed` from {root}, or put"
        f" {root} on sys.path)."
    )
    pasted = subprocess.run(
        [sys.executable, "-m", "scripts.seed"],
        cwd=root,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert pasted.stdout == "{'name': 'Acme'}\n", pasted.stderr


def test_a_console_script_is_told_only_to_fix_sys_path(tree, monkeypatch):
    write(
        tree,
        {
            "pyproject.toml": "",
            "kiosks/__init__.py": "",
            "kiosks/factories.py": COMPANY.replace("company", "booth"),
        },
    )
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(tree)])
    run_from(monkeypatch, tree / "venv/bin/seed")  # not runnable with python -m
    with pytest.raises(FactoryError) as excinfo:
        build("booth")
    assert str(excinfo.value).endswith(
        f"(no sys.path entry reaches it: put {tree.resolve()} on sys.path)."
    )


def test_looking_for_a_models_factory_imports_no_module(project, tree):
    @factory(parent="no_such_parent_r13")
    def stray_r13():
        f.x = 1

    class Lamp:
        pass

    before = set(sys.modules)
    with pytest.raises(FactoryError, match="Lamp is a model, not a factory"):
        build(Lamp)  # pyright: ignore[reportArgumentType]
    assert set(sys.modules) == before


def test_a_package_no_sys_path_entry_reaches_names_the_entry_to_add(tree):
    # A src layout run from the project's directory: src isn't on sys.path.
    write(
        tree,
        {
            "pyproject.toml": "",
            "src/srcapp/__init__.py": "",
            "src/srcapp/models.py": "Shelf = dict\n",
            "tests/factories.py": "from srcapp.models import Shelf\n"
            + COMPANY.replace("company", "hutch"),
        },
    )
    with pytest.raises(FactoryError) as excinfo:
        build("hutch")
    assert str(excinfo.value).endswith(
        f" No sys.path entry reaches src/srcapp: put {tree.resolve()}/src on sys.path."
    )


def test_a_missing_submodule_of_a_module_made_by_hand_is_an_import_error(
    tree, monkeypatch
):
    # A stub for an optional dependency: its __spec__ is None.
    monkeypatch.setitem(sys.modules, "stub_r13c", types.ModuleType("stub_r13c"))
    ewer = "from stub_r13c.sub import thing\n" + COMPANY.replace("company", "ewer")
    write(tree, {"pyproject.toml": "", "tests/factories.py": ewer})
    with pytest.raises(FactoryError) as excinfo:
        build("ewer")
    assert (
        "importing tests/factories.py failed: ModuleNotFoundError: No module named"
        " 'stub_r13c.sub'; 'stub_r13c' is not a package (tests/factories.py:1)."
    ) in str(excinfo.value)


def test_a_name_two_modules_define_is_an_error_as_under_pytest(tree):
    stool = COMPANY.replace("company", "stool")
    write(
        tree,
        {
            "pyproject.toml": "",
            "a/__init__.py": "",
            "a/factories.py": stool,
            "b/__init__.py": "",
            "b/factories.py": stool,
        },
    )
    with pytest.raises(FactoryError, match=r"'stool'.*b/factories\.py"):
        build("stool")


KEEPER = """
from dataclasses import dataclass

from factory_bot import factory

@dataclass
class Owner:
    id: int = 7

@factory(Owner)
def keeper_r13c():
    pass
"""


def test_an_id_refusal_imports_the_parent_of_its_target(tree):
    write(tree, {"pyproject.toml": "", "tests/factories.py": KEEPER})

    @factory(parent="keeper_r13c")
    def warden_r13c():
        pass

    @factory(dict)
    def ledger_r13c():
        f.warden_id = association("warden_r13c")

    with pytest.raises(FactoryError, match=r"stores the Owner itself"):
        build(ledger_r13c)


def test_an_id_refusal_lets_a_failed_import_of_its_target_fail_the_build(tree):
    broken = (
        KEEPER.replace("keeper_r13c", "steward_r13d") + "\nraise RuntimeError('half')\n"
    )
    write(tree, {"pyproject.toml": "", "tests/factories.py": broken})

    @factory(dict)
    def roster_r13d():
        f.steward_id = association("steward_r13d")

    with pytest.raises(
        FactoryError, match=r"importing tests/factories.py failed: RuntimeError: half"
    ):
        build(roster_r13d)


def test_an_id_refusal_looks_an_unknown_target_up_again_only_once_more_are_registered(
    tree, monkeypatch
):
    write(tree, {"pyproject.toml": ""})
    import factory_bot._discover as discover

    looked = []
    monkeypatch.setattr(discover, "import_defining", lambda name: looked.append(name))

    @factory(dict)
    def tally_r13d():
        f.clerk_id = association("clerk_r13d")

    build(tally_r13d, clerk_id=1)
    build(tally_r13d, clerk_id=1)
    assert looked == ["clerk_r13d"]

    @dataclass
    class Clerk:
        id: int = 7

    @factory(Clerk)
    def clerk_r13d():
        pass

    with pytest.raises(FactoryError, match=r"stores the Clerk itself"):
        build(tally_r13d, clerk_id=1)


def test_a_def_with_no_decorator_above_it_isnt_a_factory(tree):
    write(
        tree,
        {
            "pyproject.toml": "",
            # A helper named like a factory, needing what isn't installed.
            "scripts/factories.py": "import no_such_module_r13\n\ndef bench(name):\n    return name\n",
            "tests/factories.py": COMPANY.replace("company", "bench"),
        },
    )
    assert build("bench") == {"name": "Acme"}


DECORATED = """
@factory(
    dict,
)
def jug():
    pass

@factory(dict)
# a comment
def pitcher():
    pass

@dataclass
class Row:
    id: int

def helper():
    pass

@register
class Ewer:
    pass
def basin():
    pass
"""


def test_the_scan_reads_decorators_as_black_formats_them(tmp_path):
    (tmp_path / "factories.py").write_text(DECORATED)
    assert _discover._names_defined(tmp_path / "factories.py") == {"jug", "pitcher"}


def test_a_multi_line_decorator_imports_only_its_module(tree):
    write(
        tree,
        {
            "pyproject.toml": "",
            "legacy/__init__.py": "",
            "legacy/factories.py": "X = 1\n",
            "tests/factories.py": "from factory_bot import f, factory\n\n"
            "@factory(\n    dict,\n)\ndef carafe():\n    f.name = 'Acme'\n",
        },
    )
    assert build("carafe") == {"name": "Acme"}
    assert "legacy.factories" not in sys.modules


def test_a_module_that_fails_to_import_is_skipped_when_importing_every_one(tree):
    write(
        tree,
        {
            "pyproject.toml": "",
            "legacy/factories.py": "raise RuntimeError('needs settings')\n",
            "tests/factories.py": COMPANY.replace("company", "sofa"),
        },
    )
    with pytest.raises(FactoryError) as excinfo:
        build("sofs")
    assert str(excinfo.value) == (
        "No factory named 'sofs'. Did you mean 'sofa'? factory_bot searched **/factories.py"
        f" and **/factories/*.py under {tree.resolve()}, outside virtualenvs, and skipped"
        " legacy/factories.py (importing it failed: RuntimeError: needs settings"
        " (legacy/factories.py:1))."
    )


GLOBS = '["tests/factories.py", "lib/factories.py"]'
CONFIGS = {
    "pytest.toml": f"[pytest]\nfactory_bot_modules = {GLOBS}\n",
    "pytest.ini": "[pytest]\nfactory_bot_modules =\n    tests/factories.py\n    lib/factories.py\n",
    "pyproject.toml": f"[tool.pytest.ini_options]\nfactory_bot_modules = {GLOBS}\n",
    "tox.ini": "[pytest]\nfactory_bot_modules = tests/factories.py\n  lib/factories.py\n",
    "setup.cfg": "[tool:pytest]\nfactory_bot_modules = tests/factories.py\n  lib/factories.py\n",
}


@pytest.mark.parametrize(("config", "text"), CONFIGS.items(), ids=CONFIGS)
def test_the_lookup_takes_the_globs_from_the_pytest_config(tree, config, text):
    write(
        tree,
        {
            ".git/HEAD": "",
            config: text,
            "other/factories.py": COMPANY.replace("company", "ottoman"),
        },
    )
    with pytest.raises(FactoryError) as excinfo:
        build("ottoman")
    assert " factory_bot searched tests/factories.py and lib/factories.py under" in str(
        excinfo.value
    )


def test_the_pytest_table_in_pyproject_sets_the_globs(tree):
    write(
        tree,
        {
            "pyproject.toml": '[tool.pytest]\nfactory_bot_modules = ["lib/*.py"]\n',
            "lib/furniture.py": COMPANY.replace("company", "divan"),
        },
    )
    assert build("divan") == {"name": "Acme"}


def test_a_pytest_config_that_doesnt_set_the_globs_leaves_the_defaults(tree):
    write(
        tree,
        {
            "pyproject.toml": "",
            "tox.ini": "[tox]\nenvlist = py\n",  # no [pytest]: not pytest's config
            "setup.cfg": "[tool:pytest]\naddopts = -q\n",
            "tests/factories.py": COMPANY.replace("company", "pouf"),
        },
    )
    assert build("pouf") == {"name": "Acme"}


def test_an_empty_factory_bot_modules_turns_the_lookup_off(tree):
    write(
        tree,
        {
            "pytest.ini": "[pytest]\nfactory_bot_modules =\n",
            "pyproject.toml": "",
            "tests/factories.py": COMPANY.replace("company", "futon"),
        },
    )
    with pytest.raises(FactoryError) as excinfo:
        build("futon")
    assert str(excinfo.value) == (
        "No factory named 'futon', and none are registered: factory_bot_modules in"
        " pytest.ini is empty, which turns off importing factory modules by name: import"
        " the module that defines it."
    )
