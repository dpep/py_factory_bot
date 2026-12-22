"""factory_boy classes passed to association(), build(), create() and their _list forms."""

import sys
from dataclasses import dataclass

import factory
import factory.fuzzy
import pytest
from support.models import Post, User

from factory_bot import (
    FactoryError,
    association,
    attributes_for,
    build,
    build_list,
    create,
    create_list,
    f,
    fake,
    lint,
    sequence,
    transient,
)
from factory_bot import factory as bot_factory


class SavingFactory(factory.Factory):
    """Saves on create, the way DjangoModelFactory does."""

    class Meta:
        abstract = True

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        obj = model_class(*args, **kwargs)
        obj.save()
        return obj


class UserFactory(SavingFactory):
    class Meta:
        model = User

    class Params:
        admin_role = factory.Trait(admin=True, last_name="Root")

    first_name = "Ann"


class PostFactory(SavingFactory):
    class Meta:
        model = Post

    title = "Hello"
    author = factory.SubFactory(UserFactory)


@dataclass
class Shelf:
    post: Post | None = None
    label: str = ""
    post_id: int | None = None
    saved: bool = False

    def save(self):
        self.saved = True


@pytest.fixture
def shelf():
    @bot_factory(Shelf)
    def shelf():
        f.label = "top"
        f.post = association(PostFactory)

    return shelf


@pytest.mark.parametrize("make", [build, create])
def test_the_strategy_reaches_a_nested_subfactory(shelf, make):
    made = make(shelf)
    assert made.post.author.first_name == "Ann"
    saved = make is create
    assert made.saved is made.post.saved is made.post.author.saved is saved


def test_a_factory_boy_deep_override_passes_through(shelf):
    @bot_factory(Shelf)
    def deep():
        f.post = association(PostFactory, author__first_name="Bea")

    assert build(deep).post.author.first_name == "Bea"
    assert create(PostFactory, author__first_name="Cy").author.first_name == "Cy"


def test_a_deep_key_reaches_a_factory_boy_association(shelf):
    made = build(shelf, post__title="Hi", post__author__first_name="Bea")
    assert (made.post.title, made.post.author.first_name) == ("Hi", "Bea")


def test_a_deep_key_reaches_a_factory_boy_association_made_in_a_lambda():
    @bot_factory(Shelf)
    def shelf():
        f.label = transient("Hi")
        f.post = lambda label: association(PostFactory, title=label)

    @bot_factory(dict)
    def library():
        f.shelf = association("shelf", post__author__first_name=lambda: "Cy")

    assert build(shelf, post__title="Yo").post.title == "Yo"
    assert build(library)["shelf"].post.author.first_name == "Cy"


def test_traits_are_turned_on_by_name():
    user = build(UserFactory, "admin_role", first_name="Bea")
    assert (user.first_name, user.last_name, user.admin) == ("Bea", "Root", True)


def test_an_unknown_trait_suggests_the_close_one():
    with pytest.raises(
        FactoryError, match="no trait 'admin_rol'. Did you mean 'admin_role'?"
    ):
        build(UserFactory, "admin_rol")


def test_an_id_override_skips_the_association(shelf):
    made = build(shelf, post_id=7)
    assert (made.post_id, made.post) == (7, None)


def test_a_given_association_follows_the_strategy():
    @bot_factory(User)
    def user():
        f.first_name = "Bot"

    post = create(PostFactory, author=association(user))
    assert post.author.first_name == "Bot" and post.author.saved


def test_lists_follow_the_strategy():
    assert [u.saved for u in build_list(UserFactory, 2)] == [False, False]
    assert [u.saved for u in create_list(UserFactory, 2, last_name="Lee")] == [
        True,
        True,
    ]


def test_attributes_for_a_factory_boy_class_is_an_error():
    with pytest.raises(FactoryError, match="attributes_for.*UserFactory"):
        attributes_for(UserFactory)


def test_attributes_for_a_factory_bot_parent_leaves_the_association_out(shelf):
    assert attributes_for(shelf) == {"label": "top"}


def test_assigning_the_class_suggests_association():
    with pytest.raises(
        FactoryError, match=r"Did you mean f.post = association\(PostFactory\)"
    ):

        @bot_factory(Shelf)
        def shelf():
            f.post = PostFactory


def test_create_in_a_body_is_an_error():
    with pytest.raises(FactoryError, match=r"Use association\(UserFactory\)"):

        @bot_factory(Post)
        def post():
            f.author = create(UserFactory)


def test_a_faker_method_override_is_called():
    assert build(UserFactory, first_name=fake.first_name).first_name.isalpha()


def test_a_sequence_override_is_an_error():
    with pytest.raises(FactoryError, match="only works in a factory_bot factory"):
        build(UserFactory, first_name=sequence(lambda n: f"u{n}"))


def test_a_function_that_takes_only_factory_bot_factories_says_so():
    with pytest.raises(FactoryError, match="factory_boy's UserFactory works with"):
        lint(UserFactory)


def test_nothing_is_a_factory_boy_class_until_factory_boy_is_imported(monkeypatch):
    monkeypatch.delitem(sys.modules, "factory.base")
    with pytest.raises(FactoryError, match="UserFactory is a model, not a factory"):
        build(UserFactory)


@pytest.mark.parametrize(
    ("declaration", "fix"),
    [
        (factory.Faker("first_name"), "Write f.label = fake.first_name"),
        (
            factory.Faker("email", domain="x.example", locale="ja_JP"),
            r"""Write f.label = lambda: fake\['ja_JP'\].email\(domain='x.example'\)""",
        ),
        (factory.Sequence(lambda n: n), r"Write f.label = sequence\(lambda n: ...\)"),
        (
            factory.LazyAttribute(lambda o: o.post),
            r"Write f.label = lambda title: ..., taking each attribute it reads by name \(o.title becomes title\)",
        ),
        (factory.LazyFunction(list), r"Write f.label = \[\]$"),
        (factory.LazyFunction(Post), r"Write f.label = lambda: Post\(\)$"),
        (factory.LazyFunction(lambda: "x"), r"Write f.label = lambda: \.\.\.$"),
        (
            factory.LazyFunction(sys.getrecursionlimit),
            "Write f.label = getrecursionlimit$",
        ),
        (
            factory.SubFactory(UserFactory),
            r"Write f.label = association\(UserFactory\)",
        ),
        (
            factory.Iterator(["a", "b"]),
            r"sequence\(lambda n: items\[\(n - 1\) % len\(items\)\]\)",
        ),
        (
            factory.RelatedFactory(UserFactory),
            r"Write @after_create def label\(shelf\): ...",
        ),
        (factory.Trait(label="x"), r"Write @trait def label\(\): ..."),
        (factory.Dict({"a": 1}), r"Write f.label = \{'a': 1\}$"),
        (factory.List([1, 2]), r"Write f.label = \[1, 2\]$"),
        (
            factory.SelfAttribute("post.title"),
            r"Write f.label = lambda post: post.title$",
        ),
        (
            factory.SelfAttribute("..title"),
            r"Write lambda title: association\(shelf, label=title\) in the parent factory$",
        ),
        (
            factory.Maybe("loud", "A", "a"),
            r"Write f.label = lambda loud: 'A' if loud else 'a'$",
        ),
        (
            factory.fuzzy.FuzzyChoice(["a", "b"]),
            r"^Factory 'shelf': f.label = factory.fuzzy.FuzzyChoice\(...\) is .* Write"
            + r" f.label = lambda: fake.random_element\(\['a', 'b'\]\)$",
        ),
    ],
)
def test_a_factory_boy_declaration_in_a_body_names_its_replacement(declaration, fix):
    with pytest.raises(FactoryError, match=fix):

        @bot_factory(Shelf)
        def shelf():
            f.label = declaration


def test_a_factory_boy_declaration_in_a_body_is_refused():
    with pytest.raises(FactoryError) as excinfo:

        @bot_factory(Shelf)
        def shelf():
            f.label = factory.Faker("first_name")

    assert str(excinfo.value) == (
        "Factory 'shelf': f.label = factory.Faker('first_name') is a factory_boy declaration,"
        " which factory_bot would store as the value. Write f.label = fake.first_name"
    )


def test_a_factory_boy_declaration_override_is_refused(shelf):
    with pytest.raises(FactoryError) as excinfo:
        build(shelf, label=factory.Faker("first_name"))
    assert str(excinfo.value) == (
        "Factory 'shelf': label=factory.Faker('first_name') is a factory_boy declaration,"
        " which factory_bot would pass to the model as is. Pass label=fake.first_name"
    )


def test_a_function_replacement_moves_an_override_into_the_body(shelf):
    with pytest.raises(
        FactoryError,
        match=r"Declare it in the factory instead, f.label = lambda: \.\.\.: an override is used as given",
    ):
        build(shelf, label=factory.LazyFunction(lambda: "x"))


def test_a_factory_boy_declaration_in_association_overrides_is_refused(shelf):
    with pytest.raises(
        FactoryError, match=r"^Factory 'shelf': label=factory.Faker\('word'\) is a"
    ):
        association(shelf, label=factory.Faker("word"))


def test_a_factory_boy_class_takes_its_own_declarations():
    user = build(UserFactory, first_name=factory.Faker("first_name"))
    assert user.first_name.isalpha()


def test_nothing_is_a_factory_boy_declaration_until_factory_boy_is_imported(
    monkeypatch, shelf
):
    monkeypatch.delitem(sys.modules, "factory.declarations")
    assert build(shelf, label=factory.Faker("word")).label is not None


def test_association_overrides_in_a_body_are_evaluated_for_a_factory_boy_class():
    @bot_factory(Shelf)
    def shelf():
        f.post = association(
            PostFactory, title=lambda: "Fresh", author=association(UserFactory)
        )

    post = build(shelf).post
    assert post.title == "Fresh" and isinstance(post.author, User)


def test_a_factory_boy_association_override_that_takes_parameters_is_an_error():
    @bot_factory(Shelf)
    def shelf():
        f.label = "top"
        f.post = association(PostFactory, title=lambda label: label)

    with pytest.raises(
        FactoryError,
        match=r"'post' is an association to factory_boy's PostFactory, so title= can't take"
        r" parameters: factory_bot has no PostFactory attributes to fill them from\."
        r" Use factory\.LazyAttribute\(lambda o: \.\.\.\), or move PostFactory to factory_bot\.",
    ):
        build(shelf)
