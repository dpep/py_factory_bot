"""The factory_boy class as_factory_boy() returns. Importing this module imports factory_boy."""

import re
import weakref
from contextvars import ContextVar

from factory.base import Factory
from factory.declarations import BaseDeclaration, SubFactory

from ._core import (
    FactoryError,
    _Association,
    _building,
    _Definition,
    _is_lazy,
    _lenient_create,
    _lookup,
    _registered,
    _registry,
    _run,
    _takes_deep_keys,
    _unknown_factory_hint,
    _unwrap,
)

_classes: weakref.WeakKeyDictionary[_Definition, type] = weakref.WeakKeyDictionary()


def factory_class(definition: _Definition) -> type:
    if definition not in _classes:
        _classes[definition] = _make_class(definition)
    return _classes[definition]


# The delegate calls running right now, outermost first: (definition, keywords, builds below it).
# factory_bot's own cycle check can't see a loop that passes through a factory_boy class.
_entered: ContextVar[tuple[tuple[_Definition, dict, int], ...]] = ContextVar(
    "factory_bot_factory_boy_entered", default=()
)


def _refuse_cycle(definition, kwargs):
    """The same factory with the same keywords, inside itself, never ends."""
    for entered, given, depth in _entered.get():
        if entered is definition and given == kwargs:
            chain = [
                f"{e.plan.factory}.{e.resolving[-1]}"
                for e in _building.get()[depth:]
                if e.resolving
            ]
            raise FactoryError(
                f"circular association through factory_boy: {' -> '.join([*chain, definition.name])}"
            )


class _Context:
    """What factory_boy handed one declared attribute: `name__key=` overrides, and `name=` under ''."""

    def __init__(self, overrides):
        self.overrides = overrides


class _Deep(BaseDeclaration):
    """An attribute declared so factory_boy hands it its deep keys, and not wired."""

    # A value passed whole arrives with the deep keys, not in place of them, so factory_bot
    # refuses the two together; factory_boy would drop the deep keys.
    CAPTURE_OVERRIDES = True

    def evaluate_pre(self, instance, step, overrides):
        deep = {k: v for k, v in overrides.items() if k}
        context = super().evaluate_pre(instance, step, deep)
        if "" in overrides:
            whole = overrides[""]
            # Resolved here, where factory_boy resolves a declaration passed in place of this one.
            if isinstance(whole, BaseDeclaration):
                whole = whole.evaluate_pre(instance, step, {})
            context.overrides[""] = whole
        return context

    def evaluate(self, instance, step, extra):
        return _Context(extra)


class _Wired(_Deep, SubFactory):
    """An association: pytest-factoryboy wires `<model>__<name>` to the target model's fixture.

    get_factory() is a declaration-less stand-in with the target's model, so the wiring needs
    only the target's object fixture, never its value fixtures. Evaluating it hands the deep
    keys on, as factory_boy writes them; factory_bot makes the object.
    """

    def __init__(self, model):
        super().__init__(Factory)
        self.model = model

    def get_factory(self):
        meta = type("Meta", (), {"model": self.model})
        return type(f"{self.model.__name__}StandIn", (Factory,), {"Meta": meta})


def _make_class(definition):
    model = definition.resolved_model()
    attributes = _attributes(definition)
    declarations = _declarations(definition, attributes)
    # Each is declared on the class under its own name, so factory_boy hands it its deep keys
    # and pytest-factoryboy wires it; renaming it would lose both.
    for name in declarations:
        if name in ("Meta", "Params") or hasattr(Factory, name):
            kind = "lambda" if _is_lazy(attributes[name]) else "association"
            raise FactoryError(
                f"as_factory_boy({definition.name!r}): {kind} {name!r} has a name"
                " factory_boy's Factory class uses itself, so it can't be declared there."
                " Rename the attribute."
            )

    def delegate(default):
        def run(cls, model_class, *args, **kwargs):
            # Its Meta.model and declarations came from this definition, so it can't follow a new one.
            if _registry.get(name := definition.name) is not definition:
                redefined = f", since redefined. Call as_factory_boy({name!r}) again for the current one."
                why = redefined if name in _registry else _unknown_factory_hint(name)
                raise FactoryError(
                    f"as_factory_boy({name!r}) was made for an earlier {name!r} factory{why}"
                )
            strategy = default
            # factory.build(dict, FACTORY_CLASS=...) swaps the model to ask for attributes.
            if model_class is dict and model is not dict:
                strategy = "attributes_for"
            # A context under another name was read by a declaration; flattened, it would vanish.
            for key, value in kwargs.items():
                if isinstance(value, _Context) and key not in declarations:
                    raise FactoryError(
                        f"as_factory_boy({name!r}): {key}= is a factory_boy declaration reading"
                        " an association or a lambda, which factory_bot makes after factory_boy's"
                        " declarations run. Move it into the factory_bot factory,"
                        f" f.{key} = lambda ...: ..., taking each attribute it reads by name."
                    )
            flat = _flatten(kwargs)
            _refuse_cycle(definition, flat)
            traits, overrides = _translate(definition, flat)
            token = _entered.set(
                (*_entered.get(), (definition, flat, len(_building.get())))
            )
            bridged = _lenient_create.set(
                _lenient_create.get() or f"{factory_class(definition).__name__}.build()"
                if strategy == "create"
                else None
            )
            try:
                return _run(strategy, definition.name, traits, overrides)
            finally:
                _lenient_create.reset(bridged)
                _entered.reset(token)

        return classmethod(run)

    name = "".join(word[:1].upper() + word[1:] for word in definition.name.split("_"))
    return type(
        f"{name}Factory",
        (Factory,),
        {
            "__module__": definition.body.__module__,
            "__doc__": f"factory_bot's {definition.name!r} factory, for factory_boy.",
            "Meta": type("Meta", (), {"model": model}),
            "_build": delegate("build"),
            "_create": delegate("create"),
            **declarations,
        },
    )


def _declarations(definition, attributes):
    """What a deep key can reach, an association or a lambda, declared so factory_boy hands it on.

    A bare association pytest-factoryboy can wire is a SubFactory to its target's model. Plain
    attributes stay off, so factory_boy passes them through and factory_bot computes the rest.
    """
    own = {n: _unwrap(v) for d in definition.lineage() for n, v in d.attributes.items()}
    declarations = {}
    for name, value in attributes.items():
        if isinstance(assoc := own.get(name), _Association):
            model = _wired_model(definition, name, assoc)
            declarations[name] = _Wired(model) if model else _Deep()
        elif _takes_deep_keys(value):
            declarations[name] = _Deep()
    return declarations


def _wired_model(definition, name, association):
    """The model whose fixture builds what this association would, or None to leave it unwired.

    That fixture builds its model's factory plain, so only a bare association to the factory
    named after that fixture qualifies, and never one on this factory's own model, whose
    fixture is this factory's.
    """
    if association.traits or association.overrides:
        return None
    target = association.factory
    if isinstance(target, str):
        if not _registered(target, defining=True):
            raise FactoryError(
                f"as_factory_boy({definition.name!r}): {name} = association({target!r}) names"
                f" a factory not defined yet. Define or import {target!r} before"
                f" as_factory_boy({definition.name!r})."
            )
        model = _registry[target].resolved_model()
        if target != _fixture_name(model):
            return None
    else:
        model = target._meta.model
    if _fixture_name(model) in (None, _fixture_name(definition.resolved_model())):
        return None
    return model


def _fixture_name(model):
    """The model fixture name register() derives from model.__name__, or None with no name."""
    if not hasattr(model, "__name__"):
        return None
    words = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", model.__name__)
    return re.sub(r"([a-z\d])([A-Z])", r"\1_\2", words).replace("-", "_").lower()


def _attributes(definition):
    """Every attribute an override may name, across the lineage and the traits."""
    layers = [*definition.lineage(), *definition.visible_traits().values()]
    return {n: _unwrap(v) for d in layers for n, v in d.attributes.items()}


def _flatten(kwargs, prefix=""):
    """Keys back as factory_boy's caller wrote them: author=_Context({name: x}) is author__name=x.

    A context inside one is the declaration passed back to itself, as pytest-factoryboy does.
    """
    flat = {}
    for key, value in kwargs.items():
        name = f"{prefix}__{key}" if prefix and key else prefix or key
        if isinstance(value, _Context):
            flat.update(_flatten(value.overrides, name))
        else:
            flat[name] = value
    return flat


def _translate(definition, kwargs, passed=()):
    """factory_boy keywords as a factory_bot call, (traits, overrides).

    admin=True applies trait admin and admin=False leaves it off; when admin is also an
    attribute, it is set to the flag as well. author__name= becomes
    author=association(<author's factory>, name=), translated in turn, when the author this
    build makes is an association to a factory_bot factory and nothing passes author= or
    author_id= whole; any other deep key, such as one into the association a lambda makes, is
    left for factory_bot to merge or refuse.
    """
    traits = definition.visible_traits()
    chosen = [k for k, v in kwargs.items() if k in traits and v is True]
    # The layers this build uses, so a deep key reaches the association it makes.
    layers = [*definition.lineage(), *(traits[t] for t in chosen)]
    built = {n: _unwrap(v) for d in layers for n, v in d.attributes.items()}
    attributes = _attributes(definition)
    whole = {*passed, *kwargs}  # what this call, or the association around it, passes
    overrides, deep = {}, {}
    for key, value in kwargs.items():
        head, _, rest = key.partition("__")
        assoc = built.get(head)
        if (
            rest
            and not {head, f"{head}_id"} & whole
            and isinstance(assoc, _Association)
            and isinstance(
                assoc.factory, str
            )  # factory_boy reads its own deep keys and traits
        ):
            deep.setdefault(head, {})[rest] = value
        elif key in traits and isinstance(value, bool):
            if key in attributes:
                overrides[key] = value
        else:
            overrides[key] = value
    for head, context in deep.items():
        assoc = built[head]
        applied, given = _translate(_lookup(assoc.factory), context, assoc.overrides)
        # The body's overrides stay declarations, evaluated as the body wrote them.
        overrides[head] = _Association(
            assoc.factory,
            (*assoc.traits, *applied),
            given,
            assoc.overrides,
            create=assoc.create,
        )
    return chosen, overrides
