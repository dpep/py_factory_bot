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
    persist_with,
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
        "Factory 'step': 'template__company__name' reaches into company=,"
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

    made = strategy(holder, **{f"marker__{k}": v for k, v in overrides.items()})
    saved = strategy is create
    for step in [made["lazy"], *([made["marker"]] if "marker" in made else [])]:
        assert step.saved is step.template.saved is step.campaign.saved is saved
        assert step.template.company.saved is saved
    # attributes_for leaves out a declared association, unless a key passes it.
    assert ("marker" in made) is (strategy is not attributes_for or bool(overrides))


def test_attributes_for_includes_an_association_a_deep_key_reaches():
    @factory(dict)
    def newsletter():
        f.title = "News"
        f.template = association("template")

    made = attributes_for(newsletter, template__subject="Hi there")
    assert made["template"].subject == "Hi there"
    assert not made["template"].saved


# Refusals


def test_a_deep_key_into_a_plain_attribute_says_to_pass_the_whole_value():
    @factory(dict)
    def note():
        f.title = "Hi"

    with pytest.raises(FactoryError) as excinfo:
        build(note, title__lower="hi")
    assert str(excinfo.value) == (
        "Factory 'note': 'title__lower': 'title' isn't an association,"
        " so a deep key has nothing to reach into. Pass the whole value: title=..."
    )


@pytest.mark.parametrize("other", ["template", "template_id"])
def test_a_deep_key_beside_the_whole_association_says_to_pass_one(other):
    with pytest.raises(FactoryError) as excinfo:
        build("step", template__subject="Hi", **{other: None})
    assert str(excinfo.value).startswith(
        f"Factory 'step': 'template__subject' reaches into 'template', but {other}= is given too, and replaces it."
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
        "Factory 'newsletter': 'template__subject': 'template' is declared only in"
        " trait 'templated'. Apply it:"
        " build(newsletter, \"templated\", template__subject='Hi', template__body=<value>)"
    )


def test_a_deep_key_naming_a_trait_says_to_pass_the_association():
    with pytest.raises(FactoryError) as excinfo:
        build("step", template__welcome=True)
    message = str(excinfo.value)
    assert "'template__welcome': 'welcome' is a trait of 'template'" in message
    assert "template=association('template', 'welcome', ...)" in message


def test_a_lambda_that_makes_no_association_is_refused():
    @factory(dict)
    def post():
        f.anonymous = transient(True)
        f.author = lambda anonymous: None if anonymous else association("company")

    with pytest.raises(FactoryError, match=r"made no association\(\)") as excinfo:
        build(post, author__name="Bea")
    assert "Pass the whole value: author=..." in str(excinfo.value)
    assert "test_deep_keys.py:" in str(excinfo.value)
    assert build(post, anonymous=False, author__name="Bea")["author"].name == "Bea"


def test_a_deep_key_reaches_the_association_a_lambda_returns_not_one_nested_in_it():
    @factory(dict)
    def pair():
        f.template = lambda: association(
            "template", company=association("company", name="Inner")
        )

    made = build(pair, template__subject="Welcome")["template"]
    assert (made.subject, made.company.name) == ("Welcome", "Inner")


def test_associations_nested_in_a_list_or_dict_are_built_and_passed():
    @factory(dict)
    def tagged():
        f.label = "x"
        f.owners = list
        f.meta = dict

    @factory(dict)
    def shelf():
        f.item = lambda: association(
            "tagged",
            owners=[association("company", name="A")],
            meta={"by": (association("company", name="B"),)},
        )

    item = build(shelf, item__label="y")["item"]
    assert item["label"] == "y"
    assert [c.name for c in item["owners"]] == ["A"]
    assert item["meta"]["by"][0].name == "B"


def test_a_lambda_that_makes_two_separate_associations_is_refused_before_building():
    built = []

    @factory(dict)
    def pair():
        f.template = lambda: (association("logged_company"), association("template"))[1]

    @factory(Company)
    def logged_company():
        f.name = lambda: built.append("company") or "Acme"

    with pytest.raises(FactoryError, match=r"more than one association\(\)") as excinfo:
        build(pair, template__subject="Hi")
    assert "pass the whole value: template=..." in str(excinfo.value)
    assert built == []
    assert build(pair)["template"].subject == "Hi"  # without deep keys, still fine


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

    with pytest.raises(FactoryError, match=r"returned a list, not the association"):
        build(digest, templates__subject="Hi")


def test_a_misspelt_deep_key_is_refused_by_the_target():
    @factory(dict)
    def label():
        f.text = "x"

    @factory(dict)
    def jar():
        f.label = association(label)

    with pytest.raises(FactoryError, match=r"'txt' is not an attribute") as excinfo:
        build(jar, label__txt="y")
    assert "while building factory 'jar', attribute 'label'" in "\n".join(
        excinfo.value.__notes__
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
