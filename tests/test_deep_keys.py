"""Deep keys, `template__subject=`, merge into the association the factory declares."""

from collections import defaultdict
from dataclasses import dataclass, field

import pytest

from factory_bot import (
    FactoryError,
    association,
    attributes_for,
    build,
    create,
    f,
    factory,
    fake,
    persist_with,
    sequence,
    trait,
    transient,
)


@dataclass
class Company:
    name: str = "Acme"
    saved: bool = field(default=False, init=False, compare=False)

    def save(self):
        self.saved = True


@dataclass
class Template:
    company: Company
    subject: str = ""
    body: str = ""
    saved: bool = field(default=False, init=False, compare=False)

    def save(self):
        self.saved = True


@dataclass
class Campaign:
    company: Company
    saved: bool = field(default=False, init=False, compare=False)

    def save(self):
        self.saved = True


@dataclass
class Step:
    campaign: Campaign
    template: Template
    saved: bool = field(default=False, init=False, compare=False)

    def save(self):
        self.saved = True


@pytest.fixture(autouse=True)
def factories():
    @factory(Company)
    def company():
        f.name = "Acme"

    @factory(Template)
    def template():
        f.company = association(company)
        f.subject = "Hi"
        f.body = "<p>Hi</p>"

        @trait
        def welcome():
            f.subject = "Welcome"

    @factory(Campaign)
    def campaign():
        f.company = association(company, name="Initech")

    @factory(Step)
    def step():
        f.campaign = association(campaign)
        f.template = lambda campaign: association(template, company=campaign.company)


def test_a_deep_key_keeps_what_a_lambda_association_derived():
    step = create("step", template__subject="Welcome")
    assert step.template.subject == "Welcome"
    assert step.template.company is step.campaign.company


def test_a_deep_key_keeps_a_declared_associations_traits_and_keywords():
    @factory(dict)
    def newsletter():
        f.template = association("template", "welcome", body="<p>News</p>")

    made = build(newsletter, template__company__name="Globex")["template"]
    assert (made.subject, made.body, made.company.name) == (
        "Welcome",
        "<p>News</p>",
        "Globex",
    )


def test_deep_keys_nest_and_what_was_derived_follows():
    step = build("step", campaign__company__name="Globex")
    assert step.template.company is step.campaign.company
    assert step.campaign.company.name == "Globex"


def test_a_deep_key_into_a_value_the_lambda_passed_is_refused():
    with pytest.raises(FactoryError) as excinfo:
        build("step", template__company__name="Globex")
    message = str(excinfo.value)
    assert message.startswith(
        "Factory 'step': template__company__name= reaches into company=,"
        " which 'template' passes its association itself"
    )
    assert "test_deep_keys.py:" in message
    assert "pass the whole value: template=..." in message


def test_a_deep_key_in_a_body_is_evaluated_in_the_target():
    @factory(dict)
    def sequence_start():
        f.step = association("step", template__subject=lambda body: body.upper())

    assert build(sequence_start)["step"].template.subject == "<P>HI</P>"


def test_a_deep_key_reaches_a_transient_lambda_association():
    @factory(dict)
    def draft():
        f.source = transient(lambda: association("template"))
        f.subject = lambda source: source.subject

    assert build(draft, source__subject="Re: Hi") == {"subject": "Re: Hi"}


def test_a_dict_override_of_an_association_is_still_used_as_given():
    @factory(dict)
    def author():
        f.name = "Ann"

    @factory(dict)
    def book():
        f.author = association(author, name="Frank")

    assert build(book, author={"nick": "Bea"})["author"] == {"nick": "Bea"}


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({}, id="declared"),
        pytest.param({"template": association("template")}, id="association()"),
        pytest.param({"template__subject": "Welcome"}, id="deep key"),
    ],
)
@pytest.mark.parametrize("strategy", [build, create, attributes_for])
def test_a_nested_association_follows_the_parent_strategy(strategy, overrides):
    persist_with(lambda obj: None if isinstance(obj, dict) else obj.save())

    @factory(dict)
    def holder():
        f.marker = association("step", **overrides)
        f.lazy = lambda: association("step", **overrides)
        f.listed = lambda: [association("step", **overrides)]

    made = strategy(holder, **{f"marker__{k}": v for k, v in overrides.items()})
    saved = strategy is create
    steps = [*made["listed"], *(made[k] for k in ("marker", "lazy") if k in made)]
    for step in steps:
        assert step.saved is step.template.saved is step.campaign.saved is saved
        assert step.template.company.saved is saved
    # attributes_for leaves out an association, unless a key passes it.
    assert ("marker" in made) is (strategy is not attributes_for or bool(overrides))
    assert ("lazy" in made) is (strategy is not attributes_for)


def test_attributes_for_includes_an_association_a_deep_key_reaches():
    @factory(dict)
    def newsletter():
        f.title = "News"
        f.template = association("template")

    made = attributes_for(newsletter, template__subject="Hi there")
    assert made["template"].subject == "Hi there"
    assert not made["template"].saved


def test_a_deep_key_can_give_an_association_to_the_same_factory():
    @factory(dict)
    def employee():
        f.name = "Ann"
        f.manager = None

    @factory(dict)
    def task():
        f.owner = association(employee)

    made = build(task, owner__manager=association(employee))
    assert made == {
        "owner": {"name": "Ann", "manager": {"name": "Ann", "manager": None}}
    }


# Refusals


@pytest.mark.parametrize("title", ["Hi", fake.sentence], ids=["value", "faker"])
def test_a_deep_key_into_a_plain_attribute_says_to_pass_the_whole_value(title):
    @factory(dict)
    def note():
        f.title = title

    with pytest.raises(FactoryError) as excinfo:
        build(note, title__lower="hi")
    assert str(excinfo.value) == (
        "Factory 'note': title__lower=: 'title' isn't an association,"
        " so a deep key has nothing to reach into. Pass the whole value: title=..."
    )


def test_a_deep_key_the_model_rejects_names_no_faker_attribute_as_a_head():
    @dataclass
    class Talk:
        speaker: object
        title: str

    @factory(dict)
    def speaker():
        f.name = "Ann"

    @factory(Talk)
    def talk():
        f.speaker = association(speaker)
        f.title = fake.sentence

    with pytest.raises(TypeError) as excinfo:
        build(talk, host__name="Bea")
    assert excinfo.value.__notes__[-1].endswith(
        "Deep keys start at an association it declares: speaker"
    )


def test_a_deep_key_into_a_sequence_says_why_it_cant_reach_it():
    @factory(dict)
    def drip():
        f.template = sequence(lambda n: association("template", subject=f"#{n}"))

    with pytest.raises(FactoryError) as excinfo:
        build(drip, template__body="Hi")
    assert str(excinfo.value) == (
        "Factory 'drip': template__body=: 'template' is a sequence, and a deep key reaches"
        " only an association the factory declares, or the one a lambda returns."
        " Pass the whole value: template=..."
    )


def test_a_deep_key_into_an_unapplied_traits_plain_attribute_says_to_pass_the_whole_value():
    @factory(dict)
    def event():
        @trait
        def rich():
            f.payload = {"a": 1}

    with pytest.raises(FactoryError) as excinfo:
        build(event, payload__kind="y")
    assert str(excinfo.value) == (
        "Factory 'event': payload__kind=: 'payload' isn't an association,"
        " so a deep key has nothing to reach into. Pass the whole value: payload=..."
    )


@pytest.mark.parametrize("other", ["template", "template_id"])
def test_a_deep_key_beside_the_whole_association_says_to_pass_one(other):
    with pytest.raises(FactoryError) as excinfo:
        build("step", template__subject="Hi", **{other: None})
    assert str(excinfo.value).startswith(
        f"Factory 'step': template__subject= reaches into 'template', but {other}= is given too, and replaces it."
    )


def test_a_deep_key_into_an_unapplied_traits_association_says_to_apply_it():
    @factory(dict)
    def newsletter():
        @trait
        def templated():
            f.template = association("template")

    with pytest.raises(FactoryError) as excinfo:
        build(newsletter, template__subject="Hi", template__body=object())
    assert str(excinfo.value) == (
        "Factory 'newsletter': template__subject=: 'template' is declared only in"
        " trait 'templated'. Apply it:"
        " build(newsletter, \"templated\", template__subject='Hi', template__body=<value>)"
    )


def test_a_deep_key_naming_a_trait_says_to_pass_the_association_with_what_its_lambda_passes():
    with pytest.raises(FactoryError) as excinfo:
        build("step", template__welcome=True)
    message = str(excinfo.value)
    assert message.startswith(
        "Factory 'step': template__welcome=: 'welcome' is a trait of 'template',"
        " and a deep key sets an attribute. To apply the trait, pass the whole association,"
        " keeping what its declaration (tests/test_deep_keys.py:"
    )
    assert message.endswith(
        " passes: template=association('template', 'welcome', company=<value>)"
    )


def test_a_deep_key_naming_a_trait_says_to_pass_the_association_with_its_keywords():
    @factory(dict)
    def newsletter():
        f.template = association("template", body="News")

    with pytest.raises(FactoryError) as excinfo:
        build(newsletter, template__welcome=True, template__subject="S")
    assert str(excinfo.value).endswith(
        " pass the whole association, keeping what its declaration passes:"
        " template=association('template', 'welcome', body='News', subject='S')"
    )


def test_a_lambda_that_makes_no_association_is_refused():
    @factory(dict)
    def post():
        f.anonymous = transient(True)
        f.author = lambda anonymous: None if anonymous else association("company")

    with pytest.raises(FactoryError) as excinfo:
        build(post, author__name="Bea")
    assert (
        "must return the one association() it makes, and this build it made none"
        in str(excinfo.value)
    )
    assert "Or pass the whole value: author=..." in str(excinfo.value)
    assert "test_deep_keys.py:" in str(excinfo.value)
    assert build(post, anonymous=False, author__name="Bea")["author"].name == "Bea"


@pytest.mark.parametrize(
    "make",
    [
        lambda: association("template", company=association("logged_company")),
        lambda: association("template", subject=str(association("logged_company"))),
    ],
    ids=["nested", "used"],
)
def test_a_lambda_that_makes_more_than_one_association_is_refused_before_building(make):
    built = []

    @factory(Company)
    def logged_company():
        f.name = lambda: built.append("company") or "Acme"

    @factory(dict)
    def pair():
        f.template = make

    with pytest.raises(FactoryError) as excinfo:
        build(pair, template__body="Hi")
    assert "and this build it made 2: give each other one its own attribute" in str(
        excinfo.value
    )
    assert built == []
    assert (
        build(pair)["template"].company.name == "Acme"
    )  # without deep keys, as before


def test_a_misspelt_deep_key_names_the_key_as_given():
    with pytest.raises(TypeError, match="'nme'") as excinfo:
        build("step", campaign__company__nme="x")
    notes = [n for n in excinfo.value.__notes__ if n.startswith("from ")]
    assert notes == ["from campaign__company__nme= given to 'step'"]


def test_reading_the_new_object_in_a_lambda_that_deep_keys_reach_says_why_it_cant():
    @factory(dict)
    def owner():
        f.name = lambda: association("campaign").company.name

    with pytest.raises(AttributeError, match="returns the association to merge into"):
        build(owner, name__x="y")


def test_a_lambda_that_returns_a_list_of_associations_is_refused():
    @factory(dict)
    def digest():
        f.templates = lambda: [association("template")]

    with pytest.raises(FactoryError, match=r"this build it returned a list"):
        build(digest, templates__subject="Hi")


def test_a_misspelt_deep_key_is_refused_by_the_target():
    @factory(dict)
    def label():
        f.text = "x"

    @factory(dict)
    def jar():
        f.lid = association(label)

    @factory(dict)
    def shelf():
        f.jar = association(jar)

    with pytest.raises(FactoryError) as excinfo:
        build(jar, lid__txt="y")
    assert str(excinfo.value) == (
        "Factory 'label': lid__txt=: 'label' declares no 'txt'. Did you mean lid__text=?"
    )
    assert "while building factory 'jar', attribute 'lid'" in "\n".join(
        excinfo.value.__notes__
    )
    with pytest.raises(FactoryError) as excinfo:
        build(shelf, jar__lid__colour="red")
    assert str(excinfo.value) == (
        "Factory 'label': jar__lid__colour=: 'label' declares no 'colour'."
        " A deep key sets an attribute the factory declares; to add another key,"
        " pass the whole value: jar__lid=..."
    )


def test_merging_keeps_the_objects_a_lambda_passes():
    @factory(dict)
    def options():
        f.flags = None
        f.subject = "Hi"
        f.company = None

    @factory(dict)
    def mailer():
        f.company = association("company")
        f.options = lambda company: association(
            options, company=company, flags=defaultdict(int)
        )

    made = build(mailer, options__subject="W")
    assert made["options"]["company"] is made["company"]
    assert type(made["options"]["flags"]) is defaultdict


def test_merging_passes_a_value_that_refers_to_itself():
    @factory(dict)
    def node():
        f.parent = None
        f.label = "x"

    @factory(dict)
    def tree():
        f.root = dict
        f.leaf = lambda root: association(node, parent=root)

    root = {}
    root["self"] = root
    made = build(tree, root=root, leaf__label="y")
    assert made["leaf"]["parent"] is root


def test_reading_an_associations_attribute_in_a_body_is_a_plain_attribute_error():
    with pytest.raises(AttributeError) as excinfo:
        _ = association("company").name
    assert "deep keys" not in str(excinfo.value)
