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
    _lookup,
    _registry,
    _run,
    _unknown_factory_hint,
    _unwrap,
)

_classes: weakref.WeakKeyDictionary[_Definition, type] = weakref.WeakKeyDictionary()


def factory_class(definition: _Definition) -> type:
    if definition in _classes:
        return _classes[definition]
    cls = _make_class(definition)
    # A string target not defined yet is left unwired, so rebuild until every one is.
    own = (_unwrap(v) for d in definition.lineage() for v in d.attributes.values())
    targets = [v.factory for v in own if isinstance(v, _Association)]
    if all(t in _registry for t in targets if isinstance(t, str)):
        _classes[definition] = cls
    return cls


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
    """The `name__key=` overrides factory_boy handed to one association."""

    def __init__(self, overrides):
        self.overrides = overrides


class _Refusal:
    """A stand-in for a value factory_bot computes: its repr says so, and using it raises that."""

    def __repr__(self):
        return f"<{self._message}>"

    def _refuse(self, *args):
        raise FactoryError(self._message)

    # Comparisons stay: pytest-factoryboy compares fixture values while generating fixtures.
    __bool__ = __str__ = __format__ = _refuse

    def __getattr__(self, name):
        if name.startswith("__"):  # copy and pickle probe for optional hooks
            raise AttributeError(name)
        raise FactoryError(self._message)


class _Default(_Refusal, BaseDeclaration):
    """A plain attribute, declared so pytest-factoryboy makes its `<model>__<name>` fixture.

    It evaluates to an _Unset, which the class drops: factory_bot computes the value. The
    fixture's value is this declaration itself, so a test that uses it gets an error saying so.
    """

    def __init__(self, definition, name):
        super().__init__()
        self._factory, self._attr = definition.name, name
        prefix = _fixture_name(definition.resolved_model()) or self._factory
        self._message = (
            f"{prefix}__{name}: as_factory_boy({self._factory!r}) computes this in factory_bot;"
            f" read {prefix}.{name}, or parametrize {prefix}__{name} to set it,"
            f" with {prefix} replaced by the _name given to register(), if any"
        )

    def evaluate(self, instance, step, extra) -> object:
        if extra:
            keys = ", ".join(f"{self._attr}__{key}" for key in extra)
            raise FactoryError(
                f"{keys}: {self._attr} is a plain attribute in factory_bot's {self._factory!r}"
                " factory, not an association, so it takes no deep keys"
            )
        return _Unset(self._factory, self._attr)


class _Unset(_Refusal):
    """A value factory_bot computes: the class drops it, and any other use of it raises.

    Only a factory_boy subclass's declaration, or stub(), can read one.
    """

    def __init__(self, factory, name):
        self._attr = name
        self._message = (
            f"factory_bot computes {factory}.{name}, so factory_boy can't read it:"
            f" pass {name} to register()/the factory_boy class, or move the declaration that"
            " reads it into the factory_bot factory"
        )

    _refuse = _Refusal._refuse
    __eq__ = __iter__ = __len__ = __hash__ = __getitem__ = __contains__ = _refuse
    __lt__ = __le__ = __gt__ = __ge__ = _refuse
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = _refuse


def _computed_dropped(kwargs):
    """The keywords less the values factory_bot computes, which can't be used for another."""
    kept = {}
    for key, value in kwargs.items():
        if not isinstance(value, _Unset):
            kept[key] = value
        elif value._attr != key:
            raise FactoryError(value._message)
    return kept


class _Deep(_Default):
    """An association declared so factory_boy hands it its deep keys, and not wired."""

    def evaluate(self, instance, step, extra):
        return _Context(extra)


class _Wired(SubFactory):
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

    def evaluate(self, instance, step, extra):
        return _Context(extra)


def _make_class(definition):
    model = definition.resolved_model()
    attributes = _attributes(definition)
    associations = [n for n, v in attributes.items() if isinstance(v, _Association)]
    # Each association is declared on the class under its own name, so factory_boy hands it
    # its deep keys and pytest-factoryboy wires it; renaming it would lose both.
    for name in associations:
        if name in ("Meta", "Params") or hasattr(Factory, name):
            raise FactoryError(
                f"as_factory_boy({definition.name!r}): association {name!r} has a name"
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
            flat = _flatten(_computed_dropped(kwargs))
            _refuse_cycle(definition, flat)
            traits, overrides = _translate(definition, flat)
            token = _entered.set(
                (*_entered.get(), (definition, flat, len(_building.get())))
            )
            try:
                return _run(strategy, definition.name, traits, overrides)
            finally:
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
            **_declarations(definition, attributes),
        },
    )


def _declarations(definition, attributes):
    """What pytest-factoryboy reads: the factory's own attributes, as factory_boy declares them.

    A trait's attributes stay off it, like a factory_boy Trait's, except an association, which
    factory_boy must still hand its deep keys.
    """
    own = {n: _unwrap(v) for d in definition.lineage() for n, v in d.attributes.items()}
    declarations = {}
    for name, value in attributes.items():
        if isinstance(own.get(name), _Association):
            model = _wired_model(definition, own[name])
            declarations[name] = _Wired(model) if model else _Deep(definition, name)
        elif isinstance(value, _Association):
            declarations[name] = _Deep(definition, name)
        elif (
            name in own
            and name not in ("Meta", "Params")
            and not hasattr(Factory, name)
        ):
            declarations[name] = _Default(definition, name)
    return declarations


def _wired_model(definition, association):
    """The model whose fixture builds what this association would, or None to leave it unwired.

    That fixture builds its model's factory plain, so only a bare association to the factory
    named after that fixture qualifies, and never one on this factory's own model, whose
    fixture is this factory's. A string naming a factory not defined yet can't be checked.
    """
    if association.traits or association.overrides:
        return None
    target = association.factory
    if isinstance(target, str):
        if target not in _registry:
            return None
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


def _flatten(kwargs):
    """Deep keys back as factory_boy's caller wrote them: author=_Context({name: x}) is author__name=x."""
    flat = {}
    for key, value in kwargs.items():
        if not isinstance(value, _Context):
            flat[key] = value
            continue
        for sub, v in value.overrides.items():
            flat[f"{key}__{sub}"] = v
    return flat


def _translate(definition, kwargs):
    """factory_boy keywords as a factory_bot call, (traits, overrides).

    admin=True applies trait admin and admin=False leaves it off; when admin is also an
    attribute, it is set to the flag as well. author__name= becomes
    author=association(<author's factory>, name=), translated in turn, when author is an
    association; any other deep key is left for factory_bot to refuse.
    """
    traits = definition.visible_traits()
    attributes = _attributes(definition)
    chosen, overrides, deep = [], {}, {}
    for key, value in kwargs.items():
        head, _, rest = key.partition("__")
        if (
            rest
            and head not in kwargs
            and isinstance(attributes.get(head), _Association)
        ):
            deep.setdefault(head, {})[rest] = value
        elif key in traits and isinstance(value, bool):
            if value:
                chosen.append(key)
            if key in attributes:
                overrides[key] = value
        else:
            overrides[key] = value
    for head, context in deep.items():
        overrides[head] = _associate(attributes[head], context)
    return chosen, overrides


def _associate(assoc, context):
    if not isinstance(
        assoc.factory, str
    ):  # factory_boy reads its own deep keys and traits
        return _Association(assoc.factory, assoc.traits, {**assoc.overrides, **context})
    traits, overrides = _translate(_lookup(assoc.factory), context)
    # The body's overrides stay declarations, evaluated as the body wrote them.
    return _Association(
        assoc.factory, (*assoc.traits, *traits), overrides, assoc.overrides
    )
