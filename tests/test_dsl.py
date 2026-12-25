import functools
import threading

import pytest

from factory_bot import FactoryError, _core, after_build, build, f, factory, trait


def test_f_outside_a_body_says_where_it_works():
    with pytest.raises(
        FactoryError, match=r"^f\.x = \.\.\. only works inside a @factory body$"
    ):
        f.x = 1


def test_trait_outside_a_body_says_where_it_works():
    with pytest.raises(
        FactoryError, match=r"^@trait def admin only works inside a @factory body$"
    ):

        @trait
        def admin():
            pass


def test_f_used_at_build_time_is_outside_any_body():
    @factory(dict)
    def user():
        f.name = lambda: setattr(f, "x", 1)

    with pytest.raises(FactoryError, match="only works inside a @factory body"):
        build("user")


def test_a_trait_inside_a_trait_is_rejected():
    message = r"^Factory 'user': @trait def b must be directly inside the factory, not inside trait 'a'$"
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            @trait
            def a():
                @trait
                def b():
                    pass


def test_a_duplicate_trait_name_is_rejected():
    message = (
        r"^Factory 'user': trait 'admin' is already defined \(tests/test_dsl\.py:\d+\)$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            @trait
            def admin():
                f.admin = True

            @trait
            def admin():  # noqa: F811
                f.role = "admin"


def test_a_child_may_redefine_its_parents_trait():
    @factory(dict)
    def user():
        @trait
        def admin():
            f.admin = True

    @factory(parent=user)
    def guest():
        @trait
        def admin():
            f.admin = False

    assert build("guest", "admin") == {"admin": False}


def test_a_body_that_raises_registers_nothing():
    with pytest.raises(RuntimeError):

        @factory(dict)
        def user():
            f.a = 1
            raise RuntimeError

    with pytest.raises(FactoryError, match="No factory named 'user'"):
        build("user")
    with pytest.raises(FactoryError, match="only works inside a @factory body"):
        f.x = 1


def test_a_factory_handle_assigned_as_a_value_suggests_association():
    @factory(dict)
    def author():
        f.name = "Ann"

    message = (
        r"^Factory 'book': f\.writer = author stores the factory itself, not an object it makes\."
        r" Did you mean f\.writer = association\(author\)\?$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def book():
            @trait
            def signed():
                f.writer = author

    # Overrides are used as given, a handle included.
    assert build(author, name=author) == {"name": author}


def test_a_parent_defined_later_says_to_define_it_first():
    message = (
        r"^No factory named 'later', and none are registered: import the module that defines it,"
        r" e\.g\. `import factories` in tests/conftest\.py\. @factory\(parent='later'\) def early:"
        r" a parent must be defined or imported before its child\.$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(parent="later")
        def early():
            pass


def test_a_zero_argument_model_function_is_named_as_a_possible_model():
    def make_thing():
        return {}

    message = (
        r"^@factory needs a model or a parent: write @factory\(User\), @factory\(dict\)"
        r" or @factory\(parent=user\) above def make_thing\."
        r" If make_thing is the model, it must take the attributes as keyword arguments\.$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(make_thing)
        def thing():
            pass


def test_an_old_style_body_shows_the_new_form():
    message = (
        r"^def user\(f\) takes no parameters: drop the parameter and import f"
        r" \(from factory_bot import f\), and write @trait instead of @f\.trait$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user(f):
            pass


def test_an_old_style_bare_factory_shows_the_new_form():
    with pytest.raises(FactoryError, match=r"^def admin\(f\) takes no parameters"):

        @factory
        def admin(f):
            pass


def test_a_generator_body_is_rejected():
    with pytest.raises(
        FactoryError,
        match=r"^def user must be a plain function: its body runs once, now$",
    ):

        @factory(dict)
        def user():
            yield


def test_an_async_generator_body_is_rejected():
    with pytest.raises(
        FactoryError,
        match=r"^def user must be a plain function: its body runs once, now$",
    ):

        @factory(dict)
        async def user():
            yield


@pytest.mark.parametrize(
    "define",
    [lambda body: factory(dict)(body), factory],
    ids=["with a model", "bare"],
)
def test_a_lambda_body_is_rejected(define):
    with pytest.raises(
        FactoryError,
        match=r"^@factory takes a def, not a lambda: the function's name names the factory$",
    ):
        define(lambda: None)


def test_f_repr_says_which_body_it_declares_on():
    seen = []

    @factory(dict)
    def user():
        seen.append(repr(f))

        @trait
        def admin():
            seen.append(repr(f))

    assert seen == ["<f: factory 'user'>", "<f: trait 'admin'>"]
    assert repr(f) == "<f: outside any factory>"


def test_a_body_that_is_not_a_function_is_rejected():
    body = functools.partial(lambda: None)
    with pytest.raises(
        FactoryError,
        match=r"^Factory 'user': @trait takes a def, not functools\.partial\(",
    ):

        @factory(dict)
        def user():
            trait(body)


def test_the_defining_factory_is_known_only_while_a_body_runs():
    seen = []

    @factory(dict)
    def user():
        seen.append(_core._defining_factory())

        @trait
        def admin():
            seen.append(_core._defining_factory())

    assert seen == ["user", "user"]
    assert _core._defining_factory() is None


def test_threads_defining_factories_at_once_do_not_cross_talk():
    barrier = threading.Barrier(4)

    def define(i):
        def body():
            barrier.wait()
            for k in range(100):
                setattr(f, f"a{k}", i)

        body.__name__ = f"t{i}"
        factory(dict)(body)

    threads = [threading.Thread(target=define, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [set(build(f"t{i}").values()) for i in range(4)] == [{0}, {1}, {2}, {3}]


def test_factory_boy_class_meta_in_a_body_is_refused():
    message = (
        r"^Factory 'user': class Meta \(tests/test_dsl\.py:\d+\) does nothing inside def user:"
        r" name the model in @factory\(Model\), and save with persist_with\(\.\.\.\)$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            class Meta:
                model = dict


def test_factory_boy_class_params_in_a_trait_is_refused():
    message = (
        r"^Factory 'user': class Params \(tests/test_dsl\.py:\d+\) does nothing inside def admin:"
        r" declare a transient with f\.name = transient\(default\), and a trait with @trait$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            @trait
            def admin():
                class Params:
                    shout = False


def test_a_create_classmethod_in_a_body_is_refused():
    message = (
        r"^Factory 'user': def _create \(tests/test_dsl\.py:\d+\) does nothing inside def user:"
        r" save with persist_with\(\.\.\.\)$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            @classmethod
            def _create(cls, model_class, *args, **kwargs):
                pass


def test_an_undecorated_hook_in_a_body_is_refused():
    message = (
        r"^Factory 'user': def password \(tests/test_dsl\.py:\d+\) is never used inside def user:"
        r" decorate it with @after_build or @after_create \(or @trait\),"
        r" or use it, as in f\.password = password$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            f.name = "Ann"

            def password(obj, create, extracted):
                obj["password"] = "secret"


def test_helpers_traits_and_callbacks_defined_in_a_body_are_used():
    @factory(dict)
    def user():
        def shout(text):
            return text.upper()

        def initial():
            return "a"

        def suffix():
            return "!"

        def loud(text):
            return text + suffix()

        f.name = lambda: shout(initial())
        f.greeting = lambda name: loud(name)
        f.kind = initial

        @trait
        def admin():
            f.admin = True

        @after_build
        def tag(obj):
            obj["tagged"] = True

    assert build(user, "admin") == {
        "name": "A",
        "greeting": "A!",
        "kind": "a",
        "admin": True,
        "tagged": True,
    }


def _logged(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return fn(*args, **kwargs)

    return wrapper


def test_a_callback_under_another_decorator_is_used():
    @factory(dict)
    def thing():
        f.x = 0

        @after_build
        @_logged
        def wrapped(obj):
            obj["x"] += 1

        @after_build
        @staticmethod
        def static(obj):
            obj["x"] += 1

    assert build(thing) == {"x": 2}


def test_a_def_reached_through_locals_or_made_global_is_used():
    @factory(dict)
    def thing():
        global _made_global

        def _made_global():
            return 1

    @factory(dict)
    def other():
        def helper():
            return 1

        f.x = locals()["helper"]

    assert build(thing) == {}
    assert build(other) == {"x": 1}


def test_a_body_that_returns_a_value_is_refused():
    message = (
        r"^Factory 'user': def user returned \{'name': 'Ann'\}: a body returns nothing,"
        r" and declares attributes with f\.name = value$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            return {"name": "Ann"}


@pytest.mark.parametrize("name", ["association", "transient", "after_create", "trait"])
def test_reading_a_factory_bot_function_off_f_says_to_import_it(name):
    message = (
        rf"^Factory 'user': can't read f\.{name}: {name} isn't on f;"
        rf" import it: from factory_bot import {name}$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def user():
            getattr(f, name)


def test_a_factory_defined_again_in_a_test_says_to_define_it_at_module_level():
    def define():
        @factory(dict)
        def user():
            pass

    define()
    message = (
        r"^Factory 'user' is already defined \(.*test_dsl\.py:\d+\)\..*"
        r" Define factories at module level: one inside a test or fixture"
        r" is defined again each time it runs\.$"
    )
    with pytest.raises(FactoryError, match=message):
        define()
