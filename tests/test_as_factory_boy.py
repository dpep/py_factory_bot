"""as_factory_boy(): a factory_bot factory as a factory_boy class, for factory_boy parents."""

import functools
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


def test_a_string_association_to_a_factory_not_defined_yet_is_an_error():
    @bot_factory(Post)
    def post():
        f.author = association("writer")

    with pytest.raises(
        FactoryError,
        match=r"^as_factory_boy\('post'\): author = association\('writer'\) names a factory"
        r" not defined yet\. Define or import 'writer' before as_factory_boy\('post'\)\.$",
    ):
        as_factory_boy(post)


@pytest.mark.parametrize(
    ("declaration", "keywords", "error"),
    [
        (factory.SelfAttribute("first_name"), {}, AttributeError),
        (None, {"first_name__x": "y"}, factory.errors.InvalidDeclarationError),
    ],
)
def test_a_plain_attribute_is_not_declared_for_factory_boy(
    user, declaration, keywords, error
):
    # factory_boy can't read or deep-key what factory_bot computes, and says so itself.
    subclass = type("Sub", (as_factory_boy(user),), {"username": declaration})
    with pytest.raises(error):
        subclass.build(**keywords)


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


        @pytest.mark.parametrize("entry__blog", [models.Blog("Pinned")])
        def test_the_association_s_fixture(entry):
            assert entry.blog.name == "Pinned"
    """).assert_outcomes(passed=3)


def test_a_plain_attribute_gets_no_value_fixture(wired):
    result = wired("""
        import pytest
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy
        import models

        register(as_factory_boy(models.entry), "entry")


        @pytest.mark.parametrize("entry__title", ["Pinned"])
        def test_title(entry):
            pass
    """)
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*function uses no argument 'entry__title'*"])


def test_a_parametrized_value_the_fixture_never_reads_is_an_error(wired):
    result = wired("""
        import pytest
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy, create
        import models

        register(as_factory_boy(models.blog))
        register(as_factory_boy(models.entry))


        @pytest.mark.parametrize("blog__name", ["Bea"])
        def test_named(entry, blog__name):
            pass


        @pytest.fixture
        def comment(comment__body):
            return create(models.comment, body=comment__body)


        @pytest.mark.parametrize("comment__body", ["Read"])
        def test_read_by_a_hand_written_fixture(comment, comment__body):
            assert comment.body == "Read"
    """)
    result.assert_outcomes(passed=1, errors=1)
    error = (
        "*@pytest.mark.parametrize('blog__name', ...) in test_named[[]Bea[]] sets nothing:"
        " the blog fixture builds with as_factory_boy('blog'), which never reads blog__name,"
        " so blog gets its default name. Pass the value where the object is built:"
        " create('blog', name='Bea'), or association('blog', name='Bea') in another"
        " factory's call. Or hand-write the fixture:"
        " @pytest.fixture def blog(blog__name): return create('blog', name=blog__name)."
        " See docs/migrating-from-factory-boy.md#register-with-as_factory_boy"
    )
    result.stdout.fnmatch_lines([error])


def test_a_parametrized_value_that_reaches_the_object_passes(wired, pytester):
    pytester.makeconftest("""
        from pytest_factoryboy import register

        from factory_bot import as_factory_boy
        import models

        register(as_factory_boy(models.blog))
        register(as_factory_boy(models.entry))
    """)
    result = wired("""
        import pytest

        class TestOverride:
            @pytest.fixture
            def blog(self, blog, blog__name):
                blog.name = blog__name
                return blog

            @pytest.mark.parametrize("blog__name", ["Over"])
            def test_an_override_applies_it(self, blog__name, entry):
                assert entry.blog.name == "Over"


        @pytest.fixture
        def renamed(entry, request):
            entry.title = request.getfixturevalue("entry__title")
            return entry


        @pytest.mark.parametrize("entry__title", ["Got"])
        def test_a_fixture_gets_it_by_request(entry__title, renamed):
            assert renamed.title == "Got"


        @pytest.fixture
        def entry__title(request, entry):
            entry.title = request.param.upper()
            return entry.title


        @pytest.mark.parametrize("entry__title", ["up"], indirect=True)
        def test_an_indirect_fixture_applies_it(entry, entry__title):
            assert entry.title == "UP"
    """)
    result.assert_outcomes(passed=3)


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
        import pytest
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


        @pytest.mark.parametrize("blog__name", ["Param"])
        def test_the_target_s_value_fixture(entry):
            assert entry.blog.name == "Param"
    """).assert_outcomes(passed=2)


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


        register(as_factory_boy(partial_entry), "entry")
        register(as_factory_boy(made_entry), "other_entry")


        def test_unwired(entry, other_entry):
            assert (entry.blog.name, other_entry.blog.name) == ("Partial", "Made")
            assert entry.blog.saved and other_entry.blog.saved
    """).assert_outcomes(passed=1)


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


def test_a_string_association_to_a_factory_defined_first_is_wired(pytester):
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
        test_late="""
            from pytest_factoryboy import register

            from factory_bot import as_factory_boy
            import authors, books

            register(as_factory_boy("author"))
            register(books.BookFactory)


            def test_shared(book, author):
                assert book.author is author
        """,
    )
    pytester.syspathinsert()
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=1)
