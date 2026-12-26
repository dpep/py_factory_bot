import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
from support.models import Post, User

from factory_bot import (
    FactoryError,
    after_build,
    association,
    attributes_for,
    build,
    create,
    f,
    factory,
    persist_with,
    trait,
    transient,
)


def line_of(marker):
    lines = Path(__file__).read_text().splitlines()
    return next(i for i, s in enumerate(lines, 1) if s.endswith(marker))


@pytest.fixture
def post_factory():
    @factory(User)
    def user():
        f.first_name = "Ann"

        @trait
        def admin():
            f.admin = True

    @factory(Post)
    def post():
        f.title = "Hello"
        f.author = association("user", "admin", last_name="Lee")


def test_an_association_builds_its_factory_with_traits_and_overrides(post_factory):
    post = build("post")
    assert post.author == User(first_name="Ann", last_name="Lee", admin=True)
    assert not post.author.saved


def test_create_creates_the_association_too(post_factory):
    post = create("post")
    assert post.saved and post.author.saved


def test_an_override_replaces_the_association(post_factory):
    author = User(first_name="Bea")
    assert build("post", author=author).author is author


def test_attributes_for_leaves_associations_out(post_factory):
    assert attributes_for("post") == {"title": "Hello"}


def test_an_association_to_an_unknown_factory_names_the_attribute():
    @factory(Post)
    def post():
        f.author = association("usr")

    @factory(User)
    def user():
        pass

    message = r"^Factory 'post': 'author' is an association to 'usr', but no factory named 'usr' is registered\. Did you mean 'user'\?$"
    with pytest.raises(FactoryError, match=message):
        build("post")


def test_attributes_for_still_builds_an_association_another_attribute_needs():
    @factory(User)
    def user():
        f.first_name = "Ann"

    @factory(dict)
    def post():
        f.author = association("user")
        f.byline = lambda author: f"by {author.first_name}"

    assert attributes_for("post") == {"byline": "by Ann"}


def test_an_association_passed_as_an_override_follows_the_strategy(post_factory):
    built = build("post", author=association("user", "admin"))
    assert built.author == User(first_name="Ann", admin=True)
    assert not built.author.saved
    assert create("post", author=association("user")).author.saved
    passed = attributes_for("post", author=association("user"))["author"]
    assert passed == User(first_name="Ann") and not passed.saved


@pytest.fixture
def has_many_factory():
    @factory(User)
    def tag():
        f.first_name = "red"

    @factory(User)
    def user():
        f.n_tags = transient(1)
        f.tags = lambda n_tags: [association("tag") for _ in range(n_tags)]

    @factory(Post)
    def post():
        f.author = association("user", n_tags=2)


def test_association_called_while_building_builds_with_the_current_strategy(
    has_many_factory,
):
    assert [t.saved for t in build("user").tags] == [False]
    assert [t.saved for t in create("user").tags] == [True]
    assert [t.saved for t in attributes_for("user")["tags"]] == [False]


def test_the_strategy_follows_through_nested_builds(has_many_factory):
    assert [t.saved for t in build("post").author.tags] == [False, False]
    assert [t.saved for t in create("post").author.tags] == [True, True]


def test_association_called_in_a_callback_builds_with_the_current_strategy():
    @factory(User)
    def user():
        pass

    @factory(Post)
    def post():
        @after_build
        def add_author(post):
            post.author = association("user")

    assert not build("post").author.saved
    assert create("post").author.saved


def test_an_unknown_association_called_while_building_names_the_attribute():
    @factory(User)
    def user():
        f.tags = lambda: [association("tga")]

    @factory(User)
    def tag():
        pass

    message = r"^Factory 'user': 'tags' is an association to 'tga', but no factory named 'tga' is registered\. Did you mean 'tag'\?$"
    with pytest.raises(FactoryError, match=message):
        build("user")


def test_an_association_cycle_names_the_chain():
    @factory(dict)
    def post():
        f.author = association("user")

    @factory(dict)
    def user():
        f.post = association("post")

    message = r"^Factory 'post': circular association: post\.author -> user\.post -> post\.author\n"
    with pytest.raises(FactoryError, match=message):
        build("post")


def test_an_association_cycle_is_found_though_its_overrides_are_copied_per_build():
    @factory(dict)
    def node():
        f.tags = ()
        f.parent = association("node", tags=[])

    message = r"^Factory 'node': circular association: node\.parent -> node\.parent\n"
    with pytest.raises(FactoryError, match=message):
        build("node")


def test_an_association_cycle_through_a_lazy_attribute_names_the_chain():
    @factory(dict)
    def user():
        f.posts = lambda: [association("post")]

    @factory(dict)
    def post():
        f.author = association("user")

    message = r"^Factory 'user': circular association: user\.posts -> post\.author -> user\.posts\n"
    with pytest.raises(FactoryError, match=message):
        build("user")


def test_an_association_that_overrides_its_way_out_is_not_a_cycle():
    @factory(dict)
    def node():
        f.depth = transient(2)
        f.parent = lambda depth: association("node", depth=depth - 1) if depth else None

    assert build("node") == {"parent": {"parent": {"parent": None}}}


@pytest.fixture
def books():
    made = []

    @factory(dict)
    def author():
        f.name = "Ann"

        @after_build
        def count(author):
            made.append(author)

    @factory(dict)
    def book():
        f.title = "Dune"
        f.author = association("author")

    return made


def test_an_id_override_skips_the_association_and_reaches_the_model(books):
    persist_with(lambda obj: None)
    for strategy in (build, create, attributes_for):
        assert strategy("book", author_id=7) == {"title": "Dune", "author_id": 7}
    assert books == []


def test_passing_both_passes_both(books):
    assert build("book", author="a", author_id=7) == {
        "title": "Dune",
        "author": "a",
        "author_id": 7,
    }


def test_an_id_override_of_a_plain_attribute_changes_nothing():
    def book_model(**attributes):
        return attributes

    @factory(book_model)
    def book():
        f.author = "Ann"

    assert build("book", author_id=7) == {"author": "Ann", "author_id": 7}


def test_an_id_override_skips_an_association_a_trait_declares():
    @factory(dict)
    def author():
        f.name = "Ann"

    @factory(dict)
    def book():
        f.author = None

        @trait
        def authored():
            f.author = association("author")

    assert build("book", "authored", author_id=7) == {"author_id": 7}


def test_a_dependent_of_a_skipped_association_says_why(books):
    @factory(dict)
    def signed():
        f.author = association("author")
        f.byline = lambda author: author["name"]

    message = (
        "Factory 'signed': 'byline' depends on 'author', which isn't made because author_id= was given."
        " Pass author= as well, or drop author_id=."
    )
    with pytest.raises(FactoryError, match=f"^{re.escape(message)}"):
        build("signed", author_id=7)


def test_an_association_given_with_its_id_is_made_and_both_pass(books):
    assert build("book", author=association("author"), author_id=7) == {
        "title": "Dune",
        "author": {"name": "Ann"},
        "author_id": 7,
    }


def test_an_unknown_association_called_from_a_callback_names_no_attribute():
    @factory(User)
    def user():
        pass

    @factory(Post)
    def post():
        f.title = "Hello"

        @after_build
        def add_author(post):
            post.author = association("usr")

    message = r"^Factory 'post': an association to 'usr', but no factory named 'usr' is registered\. Did you mean 'user'\?$"
    with pytest.raises(FactoryError, match=message):
        build("post")


def test_an_id_override_skips_a_transient_association(books):
    @factory(dict)
    def signed():
        f.author = transient(association("author"))
        f.byline = lambda author: author["name"]

    with pytest.raises(FactoryError, match="isn't made because author_id= was given"):
        build("signed", author_id=7)
    assert books == []


def test_an_id_written_in_a_body_skips_the_inner_association(books):
    @factory(dict)
    def review():
        f.book = association("book", author_id=7)

    assert build("review") == {"book": {"title": "Dune", "author_id": 7}}
    assert books == []


@pytest.fixture
def people():
    @factory(dict)
    def person():
        f.first = "Ann"
        f.name = "Ann Lee"


def test_an_association_override_written_in_a_body_is_a_declaration(people):
    @factory(dict)
    def team():
        f.lead = association("person", name=lambda first: first.upper())
        f.first = "not the child's"

    assert build("team")["lead"] == {"first": "Ann", "name": "ANN"}


def test_an_association_override_passed_at_build_time_is_used_as_given(people):
    @factory(dict)
    def team():
        f.lead = association("person")
        f.member = lambda: association("person", name=str.upper)

    built = build("team", lead=association("person", name=str.upper))
    assert built["lead"]["name"] is str.upper
    assert built["member"]["name"] is str.upper


@pytest.fixture
def order_form(post_factory):
    @factory(dict)
    def order_form():
        f.customer = association.create("user", "admin", last_name="Lee")

    return order_form


def test_association_create_saves_it_when_the_parent_is_built(order_form):
    customer = build(order_form)["customer"]
    assert (customer.admin, customer.last_name, customer.saved) == (True, "Lee", True)


def test_association_create_takes_deep_keys_and_an_id(order_form):
    customer = build(order_form, customer__first_name="Bea")["customer"]
    assert (customer.first_name, customer.last_name, customer.saved) == (
        "Bea",
        "Lee",
        True,
    )
    assert build(order_form, customer_id=7) == {"customer_id": 7}


def test_association_create_in_a_lambda_saves_it(post_factory):
    @factory(dict)
    def order_form():
        f.customer = lambda: association.create("user")

    assert build(order_form)["customer"].saved


def test_a_hint_for_association_create_keeps_create():
    @factory(dict)
    def member():
        f.role = "member"

        @trait
        def boss():
            f.role = "boss"

    @factory(dict)
    def form():
        f.author = association.create(member, role="x")

    with pytest.raises(
        FactoryError, match=r"author=association\.create\('member', 'boss', role='x'\)"
    ):
        build(form, author__boss=True)
    assert repr(association.create("user")) == "<association.create 'user'>"
    assert repr(association) == "<function association>"


def test_a_no_save_hint_never_suggests_the_call_that_failed():
    @factory(dict)
    def point():
        f.x = 1

    @factory(dict)
    def payload():
        f.where = association.create(point)

    @factory(dict)
    def shape():
        f.corner = lambda: create("point")

    with pytest.raises(FactoryError) as e:
        build(payload)
    assert "call build(" not in str(e.value)
    with pytest.raises(FactoryError, match=r"call build\(point\)\."):
        build(shape)


@dataclass
class Member:
    id: int  # a constructor parameter, not a class attribute
    name: str = "Ann"


def test_an_id_declared_as_an_association_is_refused_with_the_recipe():
    @factory(Member)
    def member():
        @trait
        def admin():
            pass

    with pytest.raises(FactoryError) as e:

        @factory(dict)
        def post_form():
            f.author_id = association.create("member", "admin", name="Lee")

    call = "association.create(member, 'admin', name='Lee')"
    assert str(e.value) == (
        f"Factory 'post_form': f.author_id = {call} stores the Member itself, not its id."
        f" For the id: f.author = transient({call}) and f.author_id = lambda author: author.id."
        f" For the Member: f.author = {call}."
    )


def test_an_id_refusal_waits_for_a_target_not_yet_known():
    @factory(dict)
    def cart_r13c():
        f.owner_id = association("owner_r13c")

    assert attributes_for(cart_r13c) == {}  # can't tell yet what owner_r13c makes

    @factory(Member)
    def owner_r13c():
        f.id = 1

    with pytest.raises(FactoryError, match=r"stores the Member itself"):
        build(cart_r13c)


def test_an_id_refusal_takes_the_pk_of_a_model_with_no_id():
    class Row:
        pk = None

    @factory(Row)
    def row():
        pass

    with pytest.raises(FactoryError, match=r"f\.row_id = lambda row: row\.pk\."):

        @factory(dict)
        def form():
            f.row_id = association(row)


def test_an_id_from_a_factory_defined_later_is_refused_when_it_builds():
    @factory(dict)
    def post_form():
        f.author_id = association("member")  # site

    @factory(Member)
    def member():
        f.parent_id = association("member")  # self

    for name, marker in ((post_form, "# site"), (member, "# self")):
        with pytest.raises(FactoryError) as e:
            build(name)
        assert str(e.value).startswith(f"Factory {name.name!r}: f.")
        assert str(e.value).endswith(f"(tests/test_associations.py:{line_of(marker)})")


def test_an_id_from_a_factory_that_may_make_one_is_left_alone():
    @factory(lambda **kw: 7)
    def user_id():
        pass

    @factory(uuid.UUID)
    def order_ref():
        f.hex = "12345678123456781234567812345678"

    @factory(int)  # no signature to read
    def number():
        pass

    @factory(dict)
    def post_form():
        f.author_id = association(user_id)
        f.editor_id = association("defined_later")
        f.order_id = association(order_ref)
        f.count_id = association(number)

    assert build(post_form, editor_id=8) == {
        "author_id": 7,
        "editor_id": 8,
        "order_id": uuid.UUID(int=0x12345678123456781234567812345678),
        "count_id": 0,
    }
