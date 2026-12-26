"""Run the code in the README and the docs, so the docs can't rot.

A file's ```python blocks run in order in one module, the way a reader follows along: a
later block may use an earlier block's imports, models and factories. A marker line just
above a fence takes a block out of that run:

- <!-- doctest: NAME --> names it, for a test below that runs it its own way: as a pytest
  file, against Django, or as output compared with what the library prints.
- <!-- skip-doctest --> leaves it unrun, for setup this suite doesn't have.
"""

import io
import re
import sys
import types
import unittest
import warnings
from datetime import datetime
from pathlib import Path

import factory as factory_boy
import pytest

from factory_bot import FactoryWarning, build, f, factory, lint, trait

pytest_plugins = ["pytester"]

ROOT = Path(__file__).resolve().parent.parent
DOCS = [
    "README.md",
    "docs/cheatsheet.md",
    "docs/guide.md",
    "docs/migrating-from-factory-boy.md",
]
BLOCK = re.compile(
    r"^(?:<!-- (skip-doctest|doctest: [\w-]+) -->\n)?```(\w*)\n(.*?)^```$",
    re.MULTILINE | re.DOTALL,
)


def read(doc):
    path = ROOT / doc
    if not path.exists():  # the sdist ships the tests but not docs/
        pytest.skip(f"{doc} is not in this checkout")
    return path.read_text()


def blocks(text):
    """(first line number, code, marker, language) for each fenced block."""
    for match in BLOCK.finditer(text):
        line = text.count("\n", 0, match.start(3)) + 1
        yield line, match.group(3), match.group(1), match.group(2)


def named(doc, name):
    """(first line number, code) of the block marked <!-- doctest: name -->."""
    for line, code, marker, _ in blocks(read(doc)):
        if marker == f"doctest: {name}":
            return line, code
    raise LookupError(f"no <!-- doctest: {name} --> block in {doc}")


def code_of(doc, name):
    return named(doc, name)[1]


def compiled(doc, line, code):
    # Padding keeps line numbers, so a traceback points into the Markdown file.
    return compile("\n" * (line - 1) + code, str(ROOT / doc), "exec")


@pytest.mark.parametrize("doc", DOCS)
def test_every_python_block_runs(doc, monkeypatch):
    module = types.ModuleType(f"docs_{Path(doc).stem}")
    monkeypatch.setitem(sys.modules, module.__name__, module)  # dataclasses look it up

    ran = 0
    for line, code, marker, language in blocks(read(doc)):
        if language == "python" and not marker:
            exec(compiled(doc, line, code), module.__dict__)  # noqa: S102
            ran += 1
    assert ran, f"no python blocks found in {doc}"


def test_blocks_finds_fences_and_markers():
    text = (
        "x\n```python\na = 1\n```\n<!-- skip-doctest -->\n```python\nb\n```\n"
        "<!-- doctest: out -->\n```\nError\n```\n"
    )
    assert list(blocks(text)) == [
        (3, "a = 1\n", None, "python"),
        (7, "b\n", "skip-doctest", "python"),
        (11, "Error\n", "doctest: out", ""),
    ]


# pytest blocks: each runs as a file in a fresh project, as a reader would paste it.

MYAPP_MODELS = """
from sqlalchemy import ForeignKey
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str]
    is_admin: Mapped[bool] = mapped_column(default=False)


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    author: Mapped[User] = relationship()
"""


def factories_package(guide):
    """The guide's tests/factories package: tests/factories/users.py and posts.py."""
    return {
        "tests/__init__": "",
        "tests/factories/__init__": "",
        "tests/factories/users": code_of(guide, "factories-module"),
        "tests/factories/posts": code_of(guide, "factories-posts"),
    }


@pytest.fixture
def project(pytester, monkeypatch):
    """A pytester project with myapp.models, the docs' stand-in for your models."""
    # This suite's importlib mode registers its own `tests` modules, which shadow the project's.
    for name in [n for n in sys.modules if n.partition(".")[0] == "tests"]:
        monkeypatch.delitem(sys.modules, name)
    pytester.makepyfile(**{"myapp/__init__": "", "myapp/models": MYAPP_MODELS})
    pytester.syspathinsert()
    return pytester


def test_the_guide_s_factories_layout_lint_tests_and_sqlalchemy_fixtures(project):
    guide = "docs/guide.md"
    project.makepyfile(
        **{
            **factories_package(guide),
            "tests/conftest": code_of(guide, "sqlalchemy-fixtures"),
            "tests/test_factories": code_of(guide, "lint-tests"),
            "tests/test_users": """
                import pytest
                from myapp.models import Post, User

                from factory_bot import build, create
                from tests.factories.users import user


                @pytest.mark.parametrize("email", [build("user").email])
                def test_by_name_while_collecting(email):
                    assert email.endswith("@example.com")


                def test_by_name_or_by_factory(session):
                    assert build("user").name
                    assert create(user, "admin").is_admin
                    assert create("post").author.id
                    assert session.query(User).count() == 2
                    assert session.query(Post).count() == 1


                def test_each_test_rolls_back(session):
                    assert session.query(User).count() == 0
            """,
        }
    )
    project.runpytest("-p", "no:randomly").assert_outcomes(passed=4)


def test_the_guide_s_factories_listing(project):
    guide = "docs/guide.md"
    project.makepyfile(**factories_package(guide))
    result = project.runpytest("--factories", "-v", "tests")
    assert result.ret == 0
    result.stdout.fnmatch_lines(
        code_of(guide, "factories-listing").splitlines(), consecutive=True
    )


def test_the_readme_s_sqlalchemy_conftest(project):
    project.makeconftest(code_of("README.md", "sqlalchemy-conftest"))
    project.makepyfile("""
        from myapp.models import User

        from factory_bot import create, f, factory


        @factory(User)
        def user():
            f.name = "Ann"
            f.email = "ann@example.com"


        def test_create_adds_and_flushes(session):
            assert create(user).id
            assert session.query(User).count() == 1
    """)
    project.runpytest().assert_outcomes(passed=1)


def test_the_guide_s_stamped_fixture(pytester):
    pytester.makeconftest("""
        from factory_bot import f, factory


        @factory(dict)
        def event():
            f.name = "launch"
    """)
    pytester.makepyfile(code_of("docs/guide.md", "stamped"))
    pytester.runpytest().assert_outcomes(passed=1)


def test_the_hand_written_pytest_factoryboy_fixtures(pytester):
    pytester.makeconftest("""
        from dataclasses import dataclass

        from factory_bot import association, f, factory


        class Model:
            id = None

            def save(self):
                self.id = id(self)


        @dataclass
        class Author(Model):
            name: str


        @dataclass
        class Book(Model):
            title: str
            author: Author


        @factory(Author)
        def author():
            f.name = "Ann"


        @factory(Book)
        def book():
            f.title = "Emma"
            f.author = association(author)
    """)
    pytester.makepyfile(
        code_of("docs/migrating-from-factory-boy.md", "pytest-fixtures")
    )
    pytester.runpytest().assert_outcomes(passed=1)


# Django recipes, against tests/support's Django app standing in for the docs' blog app.


@pytest.fixture
def django_db(monkeypatch):
    from support.django_setup import setup

    setup()
    from django.db import transaction
    from support.django_app import models

    monkeypatch.setitem(sys.modules, "blog", types.ModuleType("blog"))
    monkeypatch.setitem(sys.modules, "blog.models", models)
    with transaction.atomic():
        yield
        transaction.set_rollback(True)


@pytest.mark.parametrize(
    ("doc", "name"),
    [
        ("docs/guide.md", "django-m2m"),
        ("docs/guide.md", "django-passwords"),
        ("docs/guide.md", "django-auto-now"),
        ("docs/migrating-from-factory-boy.md", "get-or-create"),
    ],
)
@pytest.mark.usefixtures("django_db")
def test_a_django_recipe_runs(doc, name):
    exec(compiled(doc, *named(doc, name)), {"__name__": "docs_django"})  # noqa: S102


def test_the_unittest_example_passes_under_python_m_unittest(pytester):
    pytester.makepyfile(test_events=code_of("docs/guide.md", "unittest-mixin"))
    result = pytester.run(sys.executable, "-m", "unittest", "test_events")
    assert result.stderr.lines[-1] == "OK", result.stderr.str()


@pytest.mark.usefixtures("django_db")
def test_the_django_mixin_example_passes():
    namespace = {"__name__": "docs_django"}
    exec(compiled("docs/guide.md", *named("docs/guide.md", "django-mixin")), namespace)  # noqa: S102
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(namespace["AuthorTests"])
    result = unittest.TextTestRunner(stream=io.StringIO()).run(tests)
    assert result.wasSuccessful(), result.errors + result.failures


# Output blocks: what the docs show is what the library prints, apart from file:line.


def printed(e):
    """How a traceback's last line shows e."""
    return f"{type(e).__name__}: {e}"


def without_lines(text):
    return re.sub(r"\(\S+\.py:\d+\)", "(FILE:LINE)", text.strip())


def test_the_lint_error_sample():
    class Row(dict):
        def save(self):
            pass

    @factory(Row)
    def user():
        f.name = "Ann"

    @factory(Row)
    def guest():
        f.name = "Ann"

        @trait
        def vip():
            f.discount = lambda: 1 / 0

    @factory(Row)
    def ghost():
        f.name = lambda nmae: nmae

        @trait
        def vip():
            f.vip = True

    with pytest.raises(Exception) as excinfo:
        lint()
    shown = code_of("docs/guide.md", "lint-error")
    assert without_lines(printed(excinfo.value)) == without_lines(shown)


def test_the_usrname_message():
    @factory(dict)
    def user():
        f.username = "ann"
        f.email = lambda usrname: f"{usrname}@example.com"

    with pytest.raises(Exception) as excinfo:
        build(user)
    shown = code_of("docs/migrating-from-factory-boy.md", "usrname")
    assert without_lines(printed(excinfo.value)) == without_lines(shown)


# Error tables: each quoted message, and the code that raises it. A row's "You see" cell
# quotes a message when it starts with one; "..." stands for the part that varies.


def _m2m():
    from support.django_setup import setup

    setup()
    from support.django_app.models import Article

    @factory(Article)
    def article():
        f.tags = []

    build(article)


def _unused_helper():
    @factory(dict)
    def user():
        def helper():
            pass


def _frozen_clock():
    with warnings.catch_warnings():
        warnings.simplefilter("error", FactoryWarning)

        @factory(dict)
        def event():
            f.created = datetime.now()


def _returns():
    @factory(dict)
    def user():
        return 1


def _typo():
    @factory(dict)
    def user():
        f.first_name = "Ann"

    build(user, frist_name="Bea")


def _faker_declaration():
    @factory(dict)
    def user():
        f.name = factory_boy.Faker("name")


def _post():
    @factory(dict)
    def post():
        f.title = "Hi"

    return post


def _sub_factory():
    factory_boy.SubFactory(_post())


def _factory_class():
    factory_boy.build(dict, FACTORY_CLASS=_post())


def _call():
    _post()()  # pyright: ignore[reportCallIssue]


def _build_method():
    _post().build()  # pyright: ignore[reportAttributeAccessIssue]


def _class_meta():
    @factory(dict)
    def post():
        class Meta:
            model = dict


def _class_params():
    @factory(dict)
    def post():
        class Params:
            pass


def _post_generation():
    @factory(dict)
    def post():
        @factory_boy.post_generation
        def tags(obj, create, extracted, **kwargs):
            pass


def _faker_title():
    @factory(dict)
    def post():
        f.title = factory_boy.Faker("sentence")


TRIGGERS = {
    "docs/guide.md": {
        "'tags' is a many-to-many field: declare it transient(()) and set it in @after_create": _m2m,
        "def helper (...) is never used inside def user": _unused_helper,
        "def user returned ...": _returns,
        "f.created = datetime.now() runs once, when the factory is defined": _frozen_clock,
        "'frist_name' is not an attribute of this factory. Did you mean 'first_name'?": _typo,
        "... is a factory_boy declaration, which factory_bot would store as the value": _faker_declaration,
    },
    "docs/migrating-from-factory-boy.md": {
        "ValueError: A factory= argument must receive either a class or the fully qualified"
        " path to a Factory subclass; got <Factory 'post'> instead.": _sub_factory,
        "TypeError: issubclass() arg 1 must be a class": _factory_class,
        "class Meta (...) does nothing inside def post": _class_meta,
        "class Params (...) does nothing inside def post": _class_params,
        "def tags (...) is never used inside def post": _post_generation,
        "f.title = factory.Faker('sentence') is a factory_boy declaration": _faker_title,
        "TypeError: 'Factory' object is not callable": _call,
        "Call build(post), not post.build()": _build_method,
    },
}


def quoted_messages(doc):
    """The messages quoted in the "You see" column of doc's tables."""
    messages = []
    column = None  # in the table being read: the "You see" column's index, or -1
    for line in read(doc).splitlines():
        if not line.startswith("|"):
            column = None
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if column is None:  # a header row
            column = cells.index("You see") if "You see" in cells else -1
        elif column >= 0 and cells[column].startswith("`"):
            messages += re.findall(r"`([^`]+)`", cells[column])
    return messages


@pytest.mark.parametrize("doc", TRIGGERS)
def test_every_quoted_error_has_a_trigger(doc):
    assert sorted(quoted_messages(doc)) == sorted(TRIGGERS[doc])


@pytest.mark.parametrize(
    ("message", "trigger"),
    [(m, t) for triggers in TRIGGERS.values() for m, t in triggers.items()],
)
def test_a_quoted_error_is_what_the_library_raises(message, trigger):
    with pytest.raises(Exception) as excinfo:
        trigger()
    e = excinfo.value
    raised = "\n".join([printed(e), *getattr(e, "__notes__", [])])
    pattern = re.escape(message).replace(re.escape("..."), ".*")
    assert re.search(pattern, raised), raised
