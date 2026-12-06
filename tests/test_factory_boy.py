"""factory_boy classes passed to association(), build(), create() and their _list forms."""

import sys
from dataclasses import dataclass

import factory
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


def test_a_factory_bot_parent_still_refuses_deep_overrides(shelf):
    with pytest.raises(
        FactoryError, match=r"post=association\(PostFactory, title=\.\.\.\)"
    ):
        build(shelf, post__title="Hi")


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
    with pytest.raises(FactoryError, match="Expected a factory"):
        build(UserFactory)
