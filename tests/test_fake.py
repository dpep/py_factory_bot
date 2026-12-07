import inspect
import random
import re
from datetime import datetime

import pytest
from faker import Faker
from faker.providers import BaseProvider
from faker.proxy import UniqueProxy

from factory_bot import (
    FactoryError,
    after_build,
    association,
    build,
    f,
    factory,
    fake,
    trait,
)
from factory_bot._fake import _Fake

needs_exclude_types = pytest.mark.skipif(
    not hasattr(UniqueProxy, "exclude_types"),
    reason="fake.unique.exclude_types is new in Faker 40.1",
)


def test_fake_is_a_shared_faker_whose_methods_are_lazy_values():
    @factory(dict)
    def user():
        f.first_name = fake.first_name
        f.bio = fake.paragraph  # its parameters all have defaults, so none are injected

    assert isinstance(fake, Faker)
    users = [build("user") for _ in range(5)]
    assert len({u["first_name"] + u["bio"] for u in users}) > 1


def test_seed_makes_fake_values_reproducible():
    @factory(dict)
    def user():
        f.first_name = fake.first_name

    fake.seed(1234)
    first = [build("user") for _ in range(3)]
    fake.seed(1234)
    assert [build("user") for _ in range(3)] == first


def test_seed_resets_fake_unique_so_the_same_seed_gives_the_same_values():
    fake.seed(1234)
    first = [fake.unique.random_int(1, 5) for _ in range(4)]
    fake.seed(1234)
    assert [fake.unique.random_int(1, 5) for _ in range(4)] == first


def test_faker_seed_does_not_seed_fake_once_seed_has():
    # Faker.seed seeds Faker's shared Random (and the random module); fake has its own from
    # its first fake.seed() on, which the pytest plugin makes before every test. The docs say so.
    state = random.getstate()
    try:
        fake.seed(1)
        Faker.seed(0)
        first = [fake.name() for _ in range(5)]
        Faker.seed(0)
        assert [fake.name() for _ in range(5)] != first
    finally:
        random.setstate(state)


def test_a_locales_seed_seeds_the_one_shared_stream():
    def draw():
        return [fake.name(), fake["ja_JP"].name(), fake.unique.random_int(1, 2)]

    fake.seed(1)
    first = draw()
    fake["ja_JP"].seed(1)
    assert draw() == first


# Frozen calls: a provider called while a body runs would hand every build one value.


def test_calling_fake_in_a_body_is_an_error_naming_the_fix():
    with pytest.raises(FactoryError) as info:

        @factory(dict)
        def user():
            f.email = fake.first_name()

    assert str(info.value) == (
        "Factory 'user': fake.first_name() was called while the factory was being defined,"
        " so every build would get the same value."
        " Pass the method itself, without parentheses: fake.first_name"
    )


@pytest.mark.parametrize(
    ("call", "lazy"),
    [
        (
            lambda: fake.random_element(["red", "blue"]),
            "lambda: fake.random_element(['red', 'blue'])",
        ),
        (
            lambda: fake.random_sample(("a", "b"), length=1),
            "lambda: fake.random_sample(('a', 'b'), length=1)",
        ),
        (lambda: fake.random_element([object()]), "lambda: fake.random_element(...)"),
        (
            lambda: fake.random_element(list(range(40))),
            "lambda: fake.random_element(...)",
        ),
    ],
)
def test_a_call_with_arguments_names_the_lambda(call, lazy):
    with pytest.raises(FactoryError) as info:

        @factory(dict)
        def widget():
            f.color = call()

    assert str(info.value).endswith(
        f" so every build would get the same value. Wrap it in a lambda: {lazy}"
    )


@pytest.mark.parametrize("proxy", ["unique", "optional"])
def test_unique_and_optional_calls_in_a_trait_name_the_call_written(proxy):
    # Faker's proxies call back into fake: the error must name fake.unique.x, not fake.x.
    with pytest.raises(
        FactoryError,
        match=rf"^Factory 'user': fake\.{proxy}\.random_int\(\) was called .* in a lambda: lambda: fake\.{proxy}\.random_int\(min=1, max=9\)$",
    ):

        @factory(dict)
        def user():
            @trait
            def vip():
                f.code = getattr(fake, proxy).random_int(min=1, max=9)


@needs_exclude_types
def test_a_call_through_unique_exclude_types_names_the_call_written():
    with pytest.raises(
        FactoryError,
        match=r"^Factory 'user': fake\.unique\.exclude_types\(\.\.\.\)\.first_name\(\) was called .* without parentheses: fake\.unique\.exclude_types\(\.\.\.\)\.first_name$",
    ):

        @factory(dict)
        def user():
            f.name = fake.unique.exclude_types([bool]).first_name()


def test_the_uncalled_method_stays_lazy_and_keeps_its_signature():
    stored = {}

    @factory(dict)
    def user():
        # Its parameters have defaults: nothing injected.
        f.bio = stored["bio"] = fake.paragraph
        f.code = fake.unique.random_int
        stored["parse"], stored["choice"] = fake.parse, fake.random.choice

    # inspect follows __wrapped__, so dependency injection sees the provider's parameters.
    assert "nb_sentences" in inspect.signature(stored["bio"]).parameters
    assert "text" in inspect.signature(stored["parse"]).parameters
    assert "seq" in inspect.signature(stored["choice"]).parameters
    fake.seed(1)
    first = [build("user") for _ in range(3)]
    fake.seed(1)
    assert [build("user") for _ in range(3)] == first
    assert len({u["code"] for u in first}) == 3


def test_calls_at_build_time_and_outside_bodies_are_allowed():
    assert fake.first_name()

    @factory(dict)
    def user():
        f.age = lambda: fake.random_int(min=18, max=90)

        @after_build
        def tag(user):
            user["tag"] = fake.optional.word(prob=1.0) + fake.unique.word()

    assert set(build("user")) == {"age", "tag"}


def test_fakers_own_members_still_work_in_a_body():
    @factory(dict)
    def user():
        fake.seed(3)  # touches fake.unique.clear()
        assert fake["en_US"] is fake
        f.n = lambda: fake.random.randint(1, 1)

    assert build("user") == {"n": 1}


@pytest.mark.parametrize(
    ("name", "call"),
    [
        ("random.choice", lambda: fake.random.choice(["red", "blue"])),
        ("parse", lambda: fake.parse("{{first_name}}")),
        ("format", lambda: fake.format("first_name")),
    ],
)
def test_value_making_helpers_and_fake_random_are_guarded_in_a_body(name, call):
    with pytest.raises(
        FactoryError,
        match=rf"^Factory 'pick': fake\.{re.escape(name)}\(\) was called while the factory was being defined",
    ):

        @factory(dict)
        def pick():
            f.v = call()

    assert call()  # outside a body: allowed


def test_fake_random_is_still_fakes_random_outside_a_body():
    local = _Fake()
    replacement = random.Random(1)
    local.random = replacement
    assert local.random is replacement
    assert "seq" in inspect.signature(local.random.choice).parameters


def test_a_multi_locale_fake_still_proxies_and_guards():
    multi = _Fake(["en_US", "ja_JP"])
    assert multi["ja_JP"].first_name() and multi.first_name()

    with pytest.raises(FactoryError, match=r"fake\.first_name\(\) was called"):

        @factory(dict)
        def user():
            f.name = multi.first_name()


@needs_exclude_types
def test_generator_helpers_and_unique_settings_are_not_provider_calls():
    class Shop(BaseProvider):
        def sku(self):
            return "SKU-1"

    local = _Fake()

    @factory(dict)
    def item():
        local.add_provider(Shop)
        f.sku = local.sku
        f.flag = local.unique.exclude_types([bool]).pybool

    item_ = build("item")
    assert item_["sku"] == "SKU-1"
    assert isinstance(item_["flag"], bool)


# Other locales: fake["ja_JP"] is a Faker for that locale, drawing from fake's seeded stream.


def test_fake_of_a_locale_is_a_cached_faker_for_it():
    ja = fake["ja_JP"]
    assert ja.locales == ["ja_JP"]
    assert fake["ja-JP"] is ja  # kept, so a provider added to it stays
    assert fake.locales == ["en_US"] and fake["en_US"] is fake


def test_seed_makes_other_locales_reproducible_too():
    def draw():
        ja = fake["ja_JP"]
        return [
            fake.name(),
            ja.name(),
            ja.unique.random_int(1, 3),
            fake.uuid4(),
            ja.uuid4(),
        ]

    fake.seed(1)
    first = draw()
    fake.seed(1)
    assert draw() == first
    # One stream: two locales seeded alike would hand out the same uuid.
    assert first[3] != first[4]


def test_a_locale_taken_before_the_first_seed_still_follows_it():
    local = _Fake()
    ja = local["ja_JP"]
    local.seed_instance(1)
    first = ja.name()
    local.seed_instance(1)
    assert ja.name() == first


def test_unique_values_are_shared_across_locales_and_cleared_together():
    fake.seed(1)
    ja = fake["ja_JP"]
    drawn = {ja.unique.random_int(1, 2), fake.unique.random_int(1, 2)}
    assert drawn == {1, 2}  # as with Faker's own fake.unique["ja_JP"]
    fake.unique.clear()
    assert ja.unique.random_int(1, 2)  # cleared too, or it would raise


def test_calling_a_locales_fake_in_a_body_names_the_call_written():
    with pytest.raises(
        FactoryError,
        match=r"""^Factory 'user': fake\["ja_JP"\]\.name\(\) was called .* without parentheses: fake\["ja_JP"\]\.name$""",
    ):

        @factory(dict)
        def user():
            f.name = fake["ja_JP"].name()


# A Faker method passed at build time is called, as it is in a body.


class Shelf(BaseProvider):
    def shelf(self):
        return "B-2"


def custom_provider():
    local = _Fake()
    local.add_provider(Shelf)
    return local.shelf


FAKER_METHODS = {
    "fake.name": lambda: fake.name,
    'fake["ja_JP"].name': lambda: fake["ja_JP"].name,
    "fake.unique.name": lambda: fake.unique.name,
    "fake.email": lambda: fake.email,  # Faker wraps it with functools.wraps
    "fake.unique.email": lambda: fake.unique.email,
    "fake.optional.name": lambda: fake.optional.name,  # a name or None
    "add_provider": custom_provider,
    "Faker().name": lambda: Faker().name,
}


@pytest.mark.parametrize("method", FAKER_METHODS.values(), ids=FAKER_METHODS.keys())
def test_a_faker_method_passed_at_build_time_is_called(method):
    @factory(dict)
    def author():
        f.name = "Ann"

    assert isinstance(build(author, name=method())["name"], str | None)


def test_a_faker_method_reaches_an_association_made_during_a_build_called():
    @factory(dict)
    def author():
        f.name = "Ann"

    @factory(dict)
    def book():
        f.author = lambda: association(author, name=fake.name)

    fake.seed(1)
    expected = fake.name()
    fake.seed(1)
    assert build(book)["author"]["name"] == expected


@pytest.mark.parametrize("value", [datetime.now, lambda: "Bea"])
def test_a_function_that_is_no_faker_method_passed_at_build_time_is_stored(value):
    @factory(dict)
    def author():
        f.name = "Ann"

    assert build(author, name=value)["name"] is value


# Typos: an AttributeError still, so hasattr() and getattr(fake, x, default) keep working.


@pytest.mark.parametrize(
    ("typo", "suggestion"),
    [
        ("nmae", "name"),
        ("Name", "name"),
        ("sead", "seed"),
        ("frist_name", "first_name"),
    ],
)
def test_a_typo_on_fake_suggests_the_provider_meant(typo, suggestion):
    message = rf"^fake has no attribute '{typo}'\. Did you mean fake\.{suggestion}\?$"
    with pytest.raises(AttributeError, match=message):
        getattr(fake, typo)
    assert not hasattr(fake, typo)


def test_a_typo_on_fake_unique_suggests_the_unique_method():
    message = r"^fake\.unique has no attribute 'frist_name'\. Did you mean fake\.unique\.first_name\?$"
    with pytest.raises(AttributeError, match=message):
        _ = fake.unique.frist_name


def test_a_typo_in_a_body_names_the_factory_and_the_locale():
    message = (
        r"^Factory 'user': fake\[\"ja_JP\"\] has no attribute 'nmae'\. Did you mean"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            f.name = fake["ja_JP"].nmae


def test_an_unknown_locale_suggests_the_one_meant():
    message = (
        r'^fake\["jp"\]: Faker has no locale \'jp\'\. Did you mean fake\["ja_JP"\]\?$'
    )
    with pytest.raises(AttributeError, match=message):
        fake["jp"]
    with pytest.raises(
        AttributeError, match=r"^fake\[\"xx_XX\"\]: Faker has no locale 'xx_XX'\.$"
    ):
        fake["xx_XX"]
