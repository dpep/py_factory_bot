"""as_factory_boy(): a factory_bot factory as a factory_boy class, for factory_boy parents."""

import functools
import re
import sys
import types
from dataclasses import dataclass

import factory
import pytest
from support.models import Post, User

import factory_bot
from factory_bot import (
    FactoryError,
    as_factory_boy,
    association,
    build,
    clear_factories,
    f,
    persist_with,
    trait,
)
from factory_bot import factory as bot_factory

pytest_plugins = ["pytester"]


@dataclass
class Comment:
    body: str = ""
    post: Post | None = None


@pytest.fixture
def user():
    @bot_factory(User)
    def user():
        f.first_name = "Ann"

        @trait
        def admin():
            f.admin = True

    return user


@pytest.fixture
def post(user):
    @bot_factory(Post)
    def post():
        f.title = "Hello"
        f.author = association(user, last_name=lambda: "Lee")

    return post


@pytest.fixture
def comment_factory(post):
    class CommentFactory(factory.Factory):
        class Meta:
            model = Comment

        body = "Nice"
        post = factory.SubFactory(
            as_factory_boy("post")
        )  # the class body sees the fixture

    return CommentFactory


def test_the_class_is_named_and_modelled_after_the_factory(post):
    cls = as_factory_boy(post)
    assert (cls.__name__, cls._meta.model) == ("PostFactory", Post)
    assert as_factory_boy("post") is cls


def test_a_redefined_factory_gets_a_new_class(post):
    old = as_factory_boy(post)
    clear_factories()

    @bot_factory(Post)
    def post():
        f.title = "Again"

    assert as_factory_boy(post) is not old
    with pytest.raises(
        FactoryError,
        match=r"^as_factory_boy\('post'\) was made for an earlier 'post' factory, since"
        r" redefined\. Call as_factory_boy\('post'\) again for the current one\.$",
    ):
        type("Factory", (old,), {}).build()  # pytest-factoryboy's subclass


def test_a_class_whose_factory_was_cleared_says_so(post):
    old = as_factory_boy(post)
    clear_factories()
    with pytest.raises(
        FactoryError,
        match=r"^as_factory_boy\('post'\) was made for an earlier 'post' factory:"
        r" clear_factories\(\) \(test_as_factory_boy\.py:\d+\) removed it\."
        r" Define factories at module level, so every test sees them\.$",
    ):
        type("Factory", (old,), {}).build()


class Maker:
    def __call__(self, **kwargs):
        return User(**kwargs)


@pytest.mark.parametrize("model", [functools.partial(User, admin=True), Maker()])
def test_a_model_with_no_name_is_bridged(model):
    @bot_factory(model)
    def admin():
        f.first_name = "Ann"

    cls = as_factory_boy(admin)
    assert cls.build().first_name == "Ann"
    assert cls.create().saved


def test_build_and_create_follow_the_parent(comment_factory):
    built = comment_factory.build()
    assert (built.post.title, built.post.author.last_name) == ("Hello", "Lee")
    assert not (built.post.saved or built.post.author.saved)

    created = comment_factory.create()
    assert created.post.saved and created.post.author.saved


def test_create_saves_through_persist_with(comment_factory):
    saved = []
    persist_with(saved.append)
    made = comment_factory.create()
    assert saved == [made.post.author, made.post]


def test_overrides_reach_the_factory(comment_factory):
    assert comment_factory.build(post__title="Hi").post.title == "Hi"


def test_deep_keys_become_associations(comment_factory):
    made = comment_factory.build(post__author__first_name="Bea")
    # The body's association overrides still apply, evaluated as the body wrote them.
    assert (made.post.author.first_name, made.post.author.last_name) == ("Bea", "Lee")


def test_an_association_passed_through_a_factory_boy_parent_is_used(
    comment_factory, user
):
    made = comment_factory.build(post__author=association(user, first_name="Bea"))
    assert made.post.author.first_name == "Bea"


def test_deep_keys_nest_and_name_traits(post):
    @bot_factory(Comment)
    def comment():
        f.post = association(post)

    made = as_factory_boy(comment).build(post__author__admin=True)
    assert made.post.author.admin


def test_a_deep_key_into_a_factory_boy_association_passes_through(user):
    class AuthorFactory(factory.Factory):
        class Meta:
            model = User

        first_name = "Boy"

    @bot_factory(Post)
    def post():
        f.author = association(AuthorFactory, last_name="Lee")

    author = as_factory_boy(post).build(author__first_name="Bea").author
    assert (author.first_name, author.last_name) == ("Bea", "Lee")


@pytest.mark.parametrize(("flag", "admin"), [(True, True), (False, False)])
def test_a_trait_is_a_flag(user, flag, admin):
    assert as_factory_boy(user).build(admin=flag).admin is admin


def test_batches_follow_the_strategy(post):
    cls = as_factory_boy(post)
    assert [p.saved for p in cls.build_batch(2)] == [False, False]
    assert [p.saved for p in cls.create_batch(2, title="Hi")] == [True, True]


def test_a_dict_build_gives_its_attributes(post):
    attributes = factory.build(dict, FACTORY_CLASS=as_factory_boy(post), title="Hi")
    assert attributes == {"title": "Hi"}


def test_factory_bot_builds_the_class_too(post):
    assert build(as_factory_boy(post), title="Hi").title == "Hi"


def test_it_needs_factory_boy(post, monkeypatch):
    for name in ("factory", "factory.base"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delitem(sys.modules, "factory_bot._factory_boy", raising=False)
    monkeypatch.delattr(factory_bot, "_factory_boy", raising=False)
    with pytest.raises(FactoryError, match="pip install factory_boy"):
        as_factory_boy(post)


def test_it_takes_a_factory_bot_factory():
    with pytest.raises(FactoryError, match="pass a factory_bot factory"):
        as_factory_boy(factory.DictFactory)


REGISTERED = """
import factory
from dataclasses import dataclass
from pytest_factoryboy import register

from factory_bot import as_factory_boy, f
from factory_bot import factory as bot_factory


@dataclass
class Post:
    title: str = ""

    def save(self):
        self.saved = True


@dataclass
class Comment:
    body: str = ""
    post: Post | None = None


@bot_factory(Post)
def post():
    f.title = "Hello"


@register
class CommentFactory(factory.Factory):
    class Meta:
        model = Comment

    body = "Nice"
    post = factory.SubFactory(as_factory_boy(post))


register(as_factory_boy(post))


def test_fixtures(comment, post, post_factory):
    assert comment.post is post and post.saved
    assert post_factory is as_factory_boy("post")
"""


def test_pytest_factoryboy_registers_it(pytester):
    pytest.importorskip("pytest_factoryboy")
    pytester.makepyfile(test_registered=REGISTERED)
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=1)


@pytest.mark.parametrize("flag", [True, False])
def test_a_trait_flag_that_is_also_an_attribute_sets_it(flag):
    @bot_factory(User)
    def user():
        f.admin = True

        @trait
        def admin():
            f.last_name = "Root"

    @bot_factory(Post)
    def post():
        f.author = association(user)

    made = as_factory_boy(user).build(admin=flag)
    assert (made.admin, made.last_name == "Root") == (flag, flag)
    assert as_factory_boy(post).build(author__admin=flag).author.admin is flag


@pytest.mark.parametrize("name", ["build", "_meta", "Params"])
def test_an_association_named_like_a_factory_boy_member_is_refused(user, name):
    @bot_factory(Post)
    def post():
        setattr(f, name, association(user))

    with pytest.raises(
        FactoryError, match=f"association '{name}'.*factory_boy's Factory class"
    ):
        as_factory_boy(post)


def test_a_cycle_through_factory_boy_is_one_error(monkeypatch):
    bridge = types.ModuleType("bridge")
    monkeypatch.setitem(sys.modules, "bridge", bridge)

    class AuthorFactory(factory.Factory):
        class Meta:
            model = Post

        author = factory.SubFactory("bridge.PostFactory")

    @bot_factory(Post)
    def post():
        f.author = association(AuthorFactory)

    bridge.PostFactory = as_factory_boy(post)
    with pytest.raises(
        FactoryError,
        match=r"circular association through factory_boy: post\.author -> post\n",
    ) as caught:
        build(post)
    # One note for the outer build, one for the build it repeats.
    assert len(caught.value.__notes__) == 2


def test_a_factory_boy_class_may_reenter_with_other_keywords(monkeypatch):
    bridge = types.ModuleType("bridge")
    monkeypatch.setitem(sys.modules, "bridge", bridge)

    class AuthorFactory(factory.Factory):
        class Meta:
            model = Post

        author = factory.SubFactory("bridge.PostFactory", author=None)

    @bot_factory(Post)
    def post():
        f.author = association(AuthorFactory)

    bridge.PostFactory = as_factory_boy(post)
    assert build(post).author.author.author is None


COMPUTED = (
    "factory_bot computes user.first_name, so factory_boy can't read it:"
    " pass first_name to register()/the factory_boy class, or move the declaration that"
    " reads it into the factory_bot factory"
)


@pytest.mark.parametrize(
    "declaration",
    [
        factory.LazyAttribute(lambda o: f"{o.first_name}-x"),
        factory.SelfAttribute("first_name"),
        factory.Maybe("first_name", "yes", "no"),
        factory.LazyAttribute(lambda o: o.first_name.upper()),
        factory.LazyAttribute(lambda o: {"Ann": "a"}.get(o.first_name, "?")),
        factory.LazyAttribute(lambda o: o.first_name in {"Ann"}),
        factory.LazyAttribute(lambda o: o.first_name + "x"),
        factory.LazyAttribute(lambda o: "x" + o.first_name),
        factory.LazyAttribute(lambda o: o.first_name * 2),
        factory.LazyAttribute(lambda o: o.first_name > "A"),
        factory.LazyAttribute(lambda o: "A" < o.first_name),
        factory.LazyAttribute(lambda o: o.first_name[0]),
        factory.LazyAttribute(lambda o: "A" in o.first_name),
    ],
)
def test_a_factory_boy_subclass_reading_a_computed_attribute_is_refused(
    user, declaration
):
    subclass = type("Sub", (as_factory_boy(user),), {"username": declaration})
    with pytest.raises(FactoryError, match=f"^{re.escape(COMPUTED)}$"):
        subclass.build()


def test_a_stub_s_computed_attribute_is_refused_when_used(user):
    stub = as_factory_boy(user).stub()
    assert repr(stub.first_name) == f"<{COMPUTED}>"
    with pytest.raises(FactoryError, match=re.escape(COMPUTED)):
        str(stub.first_name)


def test_a_deep_key_into_a_plain_attribute_is_refused(user):
    with pytest.raises(
        FactoryError,
        match=r"^first_name__x: first_name is a plain attribute in factory_bot's 'user'"
        r" factory, not an association, so it takes no deep keys$",
    ):
        as_factory_boy(user).build(first_name__x="y")


def test_a_plain_attribute_named_like_a_factory_boy_member_works():
    @bot_factory(dict)
    def row():
        f.create = "yes"

    assert as_factory_boy(row).build(create="no") == {"create": "no"}


# register(as_factory_boy(x)) wires like register(XFactory): real pytest-factoryboy, in pytester.

MODELS = """
from dataclasses import dataclass

import factory

from factory_bot import association, f, sequence, trait
from factory_bot import factory as bot_factory


class Model:
    saved = False

    def save(self):
        self.saved = True


@dataclass
class Blog(Model):
    name: str = ""


@dataclass
class Entry(Model):
    title: str = ""
    blog: Blog | None = None


@dataclass
class Comment(Model):
    body: str = ""
    entry: Entry | None = None


class BlogFactory(factory.Factory):
    class Meta:
        model = Blog

    name = "Boy"


@bot_factory(Blog)
def blog():
    f.name = "Bot"

    @trait
    def mine():
        f.name = "Mine"


@bot_factory(Entry)
def entry():
    f.title = sequence(lambda n: f"Entry {n}")
    f.blog = association(blog)


@bot_factory(Comment)
def comment():
    f.body = "Nice"
    f.entry = association(entry)
"""


@pytest.fixture
def wired(pytester):
    pytest.importorskip("pytest_factoryboy")
    pytester.makepyfile(models=MODELS)
    pytester.syspathinsert()

    def run(tests):
        pytester.makepyfile(test_wired=tests)
        return pytester.runpytest("-p", "no:randomly")

    return run


def test_an_association_uses_the_target_s_fixture(wired):
    wired("""
        import pytest
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy
        import models

        register(as_factory_boy(models.blog))
        register(as_factory_boy(models.entry))


        def test_shared(entry, blog):
            assert entry.blog is blog and entry.saved


        def test_values_come_from_factory_bot(entry):
            assert entry.title.startswith("Entry ") and entry.blog.name == "Bot"


        @pytest.mark.parametrize("entry__title", ["Pinned"])
        def test_a_value_fixture(entry):
            assert entry.title == "Pinned"


        @pytest.mark.parametrize("blog__name", ["Mine"])
        def test_a_value_fixture_of_the_target(entry):
            assert entry.blog.name == "Mine"
    """).assert_outcomes(passed=4)


def test_a_hand_written_target_fixture_is_used(wired):
    wired("""
        import pytest
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, create
        import models

        register(as_factory_boy(models.comment))


        @pytest.fixture
        def entry():
            return create(models.entry, title="Mine")


        def test_shared(comment, entry):
            assert comment.entry is entry
    """).assert_outcomes(passed=1)


def test_an_association_to_a_factory_boy_class_uses_its_fixture(wired):
    wired("""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, association, f
        from factory_bot import factory as bot_factory
        import models


        @bot_factory(models.Entry)
        def boy_entry():
            f.blog = association(models.BlogFactory)


        register(models.BlogFactory)
        register(as_factory_boy(boy_entry), "entry")


        def test_shared(entry, blog):
            assert entry.blog is blog and blog.name == "Boy"
    """).assert_outcomes(passed=1)


def test_an_unregistered_target_fails_collection_like_pytest_factoryboy(wired):
    result = wired("""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy
        import models

        register(as_factory_boy(models.entry))


        def test_entry(entry):
            pass
    """)
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*fixture 'blog' not found*"])


def test_a_trait_s_association_is_not_wired(wired):
    # factory_boy's Trait contents aren't declarations, so pytest-factoryboy doesn't wire them.
    wired("""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, association, f, trait
        from factory_bot import factory as bot_factory
        import models


        @bot_factory(models.Entry)
        def draft():
            @trait
            def posted():
                f.blog = association(models.blog)


        register(as_factory_boy(draft), "entry")


        def test_entry(entry):
            assert entry.blog is None
    """).assert_outcomes(passed=1)


def test_reading_a_value_fixture_directly_says_where_the_value_is(wired):
    wired("""
        import copy

        import pytest
        from pytest_factoryboy import register

        from factory_bot import FactoryError, as_factory_boy
        import models

        register(as_factory_boy(models.blog))
        register(as_factory_boy(models.entry))

        HINT = "read entry.title, or parametrize entry__title to set it"


        def test_read(entry__title):
            assert HINT in repr(entry__title)
            assert copy.deepcopy(entry__title) is not entry__title
            assert entry__title != "Entry 1"
            uses = (
                lambda: bool(entry__title),
                lambda: entry__title.upper,
                lambda: str(entry__title),
                lambda: f"{entry__title}",
            )
            for use in uses:
                with pytest.raises(FactoryError, match=HINT):
                    use()


        @pytest.mark.parametrize("entry__title", ["Pinned"])
        def test_parametrized(entry__title, entry):
            assert entry__title == entry.title == "Pinned"
    """).assert_outcomes(passed=2)


@pytest.mark.parametrize(
    "declared",
    [
        'association(models.blog, name="Mine")',
        'association("blog", name="Mine")',
        'association(models.blog, "mine")',
        'association(models.BlogFactory, name="Mine")',
        "association(fancy_blog)",
    ],
)
def test_an_association_the_target_s_fixture_wouldn_t_build_is_not_wired(
    wired, declared
):
    # The blog fixture builds a plain blog, so wiring would hand the test other data.
    wired(f"""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, association, build, f
        from factory_bot import factory as bot_factory
        import models


        @bot_factory(models.Blog)
        def fancy_blog():
            f.name = "Mine"


        @bot_factory(models.Entry)
        def mine():
            f.blog = {declared}


        register(as_factory_boy(models.blog))
        register(as_factory_boy(mine), "entry")


        def test_entry(entry, blog):
            assert entry.blog is not blog
            assert entry.blog.name == build(mine).blog.name == "Mine"
    """).assert_outcomes(passed=1)


def test_an_association_to_the_factory_s_own_model_is_not_wired(wired):
    wired("""
        from dataclasses import dataclass

        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, association, f
        from factory_bot import factory as bot_factory
        import models


        @dataclass
        class Category(models.Model):
            name: str = ""
            parent: "Category | None" = None


        @bot_factory(Category)
        def category():
            f.name = "root"
            f.parent = None


        @bot_factory(Category)
        def child():
            f.name = "child"
            f.parent = association(category)


        register(as_factory_boy(child))  # the category fixture: child, by its model


        def test_category(category):
            assert category.parent.name == "root"
    """).assert_outcomes(passed=1)


def test_a_string_association_to_a_factory_not_defined_yet_is_not_wired(wired):
    wired("""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, association, f
        from factory_bot import factory as bot_factory
        import models


        @bot_factory(models.Entry)
        def early():
            f.blog = association("late_blog")


        register(as_factory_boy(early), "entry")


        @bot_factory(models.Blog)
        def late_blog():
            f.name = "Late"


        def test_entry(entry):
            assert entry.blog.name == "Late"
    """).assert_outcomes(passed=1)


def test_a_value_fixture_s_hint_names_the_fixture_prefix(wired):
    wired("""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, f
        from factory_bot import factory as bot_factory
        import models


        @bot_factory(models.Entry)
        def draft():
            f.title = "Draft"


        register(as_factory_boy(draft))


        def test_read(entry__title):
            assert repr(entry__title) == (
                "<entry__title: as_factory_boy('draft') computes this in factory_bot;"
                " read entry.title, or parametrize entry__title to set it"
                ", with entry replaced by the _name given to register(), if any>"
            )
    """).assert_outcomes(passed=1)


def test_a_model_with_no_name_is_registered_and_left_unwired(wired):
    wired("""
        import functools

        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, association, f
        from factory_bot import factory as bot_factory
        import models


        class Maker:
            def __call__(self, **kwargs):
                return models.Blog(**kwargs)


        @bot_factory(functools.partial(models.Blog, name="Partial"))
        def partial_blog():
            pass


        @bot_factory(Maker())
        def made_blog():
            f.name = "Made"


        @bot_factory(models.Entry)
        def partial_entry():
            f.blog = association(partial_blog)


        @bot_factory(models.Entry)
        def made_entry():
            f.blog = association("made_blog")


        # The blogs' object fixtures subclass the class, which factory_boy refuses for a
        # model that isn't a class, as for any factory_boy class: only their value fixtures.
        register(as_factory_boy(made_blog), "made_blog")
        register(as_factory_boy(partial_entry), "entry")
        register(as_factory_boy(made_entry), "other_entry")


        def test_value_fixture(made_blog__name):
            assert repr(made_blog__name).startswith(
                "<made_blog__name: as_factory_boy('made_blog')"
            )


        def test_unwired(entry, other_entry):
            assert (entry.blog.name, other_entry.blog.name) == ("Partial", "Made")
            assert entry.blog.saved and other_entry.blog.saved
    """).assert_outcomes(passed=2)


def test_an_unwired_association_s_value_fixture_says_where_the_value_is(wired):
    wired("""
        import pytest
        from pytest_factoryboy import register

        from factory_bot import FactoryError, as_factory_boy, association, f
        from factory_bot import factory as bot_factory
        import models


        @bot_factory(models.Entry)
        def mine():
            f.blog = association(models.blog, name="Mine")


        register(as_factory_boy(mine), "entry")

        HINT = "read entry.blog, or parametrize entry__blog to set it"


        def test_read(entry__blog):
            assert HINT in repr(entry__blog)
            with pytest.raises(FactoryError, match=HINT):
                entry__blog.name


        @pytest.mark.parametrize("entry__blog", [models.Blog("Pinned")])
        def test_parametrized(entry):
            assert entry.blog.name == "Pinned"
    """).assert_outcomes(passed=2)


LATE_STRING_MODELS = """
from dataclasses import dataclass


@dataclass
class Author:
    name: str = ""

    def save(self):
        pass


@dataclass
class Book:
    author: Author | None = None

    def save(self):
        pass
"""


@pytest.mark.parametrize("imports", ["books, authors", "authors, books"])
def test_a_string_association_is_wired_once_its_target_is_defined(pytester, imports):
    # books bridges book at import, so in the first order author isn't defined yet.
    pytest.importorskip("pytest_factoryboy")
    pytester.makepyfile(
        late_models=LATE_STRING_MODELS,
        books="""
            from factory_bot import as_factory_boy, association, f, factory
            from late_models import Book


            @factory(Book)
            def book():
                f.author = association("author")


            BookFactory = as_factory_boy(book)
        """,
        authors="""
            from factory_bot import f, factory
            from late_models import Author


            @factory(Author)
            def author():
                f.name = "A"
        """,
        test_late=f"""
            import pytest
            from pytest_factoryboy import register

            from factory_bot import as_factory_boy
            import {imports}

            register(as_factory_boy("author"))
            register(as_factory_boy("book"))


            def test_shared(book, author):
                assert book.author is author


            @pytest.mark.parametrize("author__name", ["Param"])
            def test_param(book):
                assert book.author.name == "Param"
        """,
    )
    pytester.syspathinsert()
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=2)
