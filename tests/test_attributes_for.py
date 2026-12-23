import factory as factory_boy
import pytest
from support.models import Post, User

from factory_bot import (
    as_factory_boy,
    association,
    attributes_for,
    f,
    factory,
    sequence,
    trait,
    transient,
)


def test_attributes_for_returns_the_resolved_attributes_without_building():
    @factory(User)
    def user():
        f.first_name = "John"
        f.email = lambda first_name: f"{first_name}@example.com"
        f.username = sequence(lambda n: f"user{n}")
        f.admin = False

        @trait
        def admin():
            f.admin = True

    assert attributes_for("user", "admin", first_name="Ann") == {
        "first_name": "Ann",
        "email": "Ann@example.com",
        "username": "user1",
        "admin": True,
    }


def test_attributes_for_keeps_an_override_of_an_association():
    @factory(User)
    def user():
        pass

    @factory(dict)
    def post():
        f.title = "Hi"
        f.author = association("user")

    assert attributes_for("post", author=7) == {"title": "Hi", "author": 7}


def test_attributes_for_keeps_any_association_passed_and_omits_only_declared_ones():
    @factory(dict)
    def account():
        f.plan = "free"

    @factory(dict)
    def task():
        f.title = "t"
        f.account = association("account")
        f.owner = association("account")
        f.reviewer = None

    assert attributes_for(
        "task",
        account=association("account", plan="pro"),
        reviewer=association("account"),
    ) == {"title": "t", "account": {"plan": "pro"}, "reviewer": {"plan": "free"}}


@pytest.fixture
def campaign():
    @factory(dict)
    def company():
        f.name = "Acme"

    @factory(dict)
    def template():
        f.company = association(company)
        f.subject = "Hi"

    @factory(dict)
    def campaign():
        f.company = association(company)
        f.template = lambda company: association(template, company=company)

    return campaign


def test_attributes_for_leaves_out_the_association_a_lambda_returns(campaign):
    assert attributes_for(campaign) == {}
    assert attributes_for(campaign, template__subject="Yo") == {
        "template": {"company": {"name": "Acme"}, "subject": "Yo"}
    }
    assert attributes_for(campaign, template=association("template")) == {
        "template": {"company": {"name": "Acme"}, "subject": "Hi"}
    }


@pytest.mark.parametrize(
    "declare",
    [
        lambda: association("template"),
        lambda: lambda: association("template"),
    ],
    ids=["declared", "lambda"],
)
def test_attributes_for_keeps_what_reads_a_left_out_association(campaign, declare):
    @factory(dict)
    def mailing():
        f.template = declare()
        f.subject = lambda template: template["subject"]

    assert attributes_for(mailing) == {"subject": "Hi"}


def test_attributes_for_keeps_what_a_lambda_returns_besides_an_association():
    @factory(User)
    def user():
        f.first_name = "Ann"

    @factory(dict)
    def post():
        f.anonymous = transient(True)
        f.byline = lambda: association(user).first_name
        f.readers = lambda: [association(user)]
        f.author = lambda anonymous: None if anonymous else association(user)

    made = attributes_for(post)
    assert made == {
        "byline": "Ann",
        "readers": [User(first_name="Ann")],
        "author": None,
    }
    assert not made["readers"][0].saved
    assert attributes_for(post, anonymous=False) == {
        "byline": "Ann",
        "readers": [User(first_name="Ann")],
    }


class UserFactory(factory_boy.Factory):
    class Meta:
        model = User


def _nested(company, template):
    @factory(dict)
    def mailing():
        f.template = lambda: association(template, company=association(company))

    return attributes_for(mailing)


def _in_a_trait(company, template):
    @factory(dict)
    def mailing():
        f.template = "none"

        @trait
        def templated():
            f.template = lambda: association(template)

    return attributes_for(mailing, "templated")


def _inherited(company, template):
    @factory(dict)
    def mailing():
        f.template = lambda: association(template)

    @factory(parent=mailing)
    def newsletter():
        pass

    return attributes_for(newsletter)


def _to_factory_boy(company, template):
    @factory(dict)
    def mailing():
        f.author = lambda: association(UserFactory)

    return attributes_for(mailing)


def _through_as_factory_boy(company, template):
    @factory(Post)  # dict as the model asks factory_boy's build for attributes
    def mailing():
        f.author = lambda: association(UserFactory)

    return factory_boy.build(dict, FACTORY_CLASS=as_factory_boy(mailing))


@pytest.mark.parametrize(
    "define",
    [_nested, _in_a_trait, _inherited, _to_factory_boy, _through_as_factory_boy],
)
def test_attributes_for_leaves_out_a_lambda_association_however_declared(define):
    @factory(dict)
    def company():
        f.name = "Acme"

    @factory(dict)
    def template():
        f.company = association(company)

    assert define(company, template) == {}


def test_a_trait_that_redeclares_a_lambda_association_as_a_value_keeps_it():
    @factory(dict)
    def company():
        f.name = "Acme"

    @factory(dict)
    def mailing():
        f.company = lambda: association(company)

        @trait
        def anonymous():
            f.company = lambda: None

    assert attributes_for(mailing, "anonymous") == {"company": None}
