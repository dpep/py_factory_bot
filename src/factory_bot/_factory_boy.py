"""The factory_boy class as_factory_boy() returns. Importing this module imports factory_boy."""

import weakref

from factory.base import Factory
from factory.declarations import BaseDeclaration

from ._core import _Association, _Definition, _lookup, _run, _unwrap

_classes: weakref.WeakKeyDictionary[_Definition, type] = weakref.WeakKeyDictionary()


def factory_class(definition: _Definition) -> type:
    if definition not in _classes:
        _classes[definition] = _make_class(definition)
    return _classes[definition]


class _Context:
    """The `name__key=` overrides factory_boy handed to one association."""

    def __init__(self, overrides):
        self.overrides = overrides


class _Deep(BaseDeclaration):
    """Declares an association to factory_boy, which hands over its deep keys only for declared names."""

    def evaluate(self, instance, step, extra):
        return _Context(extra)


def _make_class(definition):
    model = definition.resolved_model()
    attributes = _attributes(definition)

    def delegate(default):
        def run(cls, model_class, *args, **kwargs):
            strategy = default
            # factory.build(dict, FACTORY_CLASS=...) swaps the model to ask for attributes.
            if model_class is dict and model is not dict:
                strategy = "attributes_for"
            traits, overrides = _translate(definition, _flatten(kwargs))
            return _run(strategy, definition.name, traits, overrides)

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
            **{
                n: _Deep() for n, v in attributes.items() if isinstance(v, _Association)
            },
        },
    )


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
        for sub, v in getattr(value, "overrides", {}).items():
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
