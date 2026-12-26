"""Passerelle entre les schémas et EMF (PyEcore) : .ecore et instances .xmi."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pyecore.ecore as E
from pyecore.resources import URI, ResourceSet

from .schemas import (Attribute, ClassSpec, EnumSpec, Index, InstanceObject, Metamodel,
                      PRIMITIVES, Reference)


def parse_date(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=None)


# PyEcore 0.15 relit les EDate comme de simples chaînes et les écrit dans un format
# qu'EMF ne sait pas lire : on fixe les deux conversions.
E.EDate.from_string = parse_date
E.EDate.to_string = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}+0000"


def convert(text: str, type_name: str):
    """Convertit une valeur textuelle ; lève ValueError si elle n'est pas du type voulu."""
    if type_name == "EString":
        return text
    if type_name in ("EInt", "ELong"):
        value = int(text)
        bits = 31 if type_name == "EInt" else 63
        if not -(2**bits) <= value < 2**bits:
            raise ValueError("hors limites")
        return value
    if type_name in ("EFloat", "EDouble"):
        return float(text)
    if type_name == "EBoolean":
        if text.lower() not in ("true", "false"):
            raise ValueError("booléen attendu")
        return text.lower() == "true"
    if type_name == "EDate":
        return parse_date(text)
    raise ValueError(f"type inconnu {type_name}")


def build_package(mm: Metamodel) -> E.EPackage:
    pkg = E.EPackage(mm.name, nsURI=mm.ns_uri, nsPrefix=mm.ns_prefix)
    types = {}
    for enum in mm.enums:
        types[enum.name] = E.EEnum(enum.name, literals=enum.literals)
    for c in mm.classes:
        types[c.name] = E.EClass(c.name, abstract=c.abstract)
    pkg.eClassifiers.extend(types.values())
    refs = {}
    for c in mm.classes:
        cls = types[c.name]
        cls.eSuperTypes.extend(types[s] for s in c.supertypes)
        for a in c.attributes:
            etype = types[a.type] if a.type in types else getattr(E, a.type)
            cls.eStructuralFeatures.append(
                E.EAttribute(a.name, etype, lower=a.lower, upper=a.upper, unique=a.upper == 1))
        for r in c.references:
            ref = E.EReference(r.name, types[r.target], lower=r.lower, upper=r.upper,
                               containment=r.containment)
            cls.eStructuralFeatures.append(ref)
            refs[c.name, r.name] = ref
    for c in mm.classes:
        for r in c.references:
            if r.opposite:
                ref = refs[c.name, r.name]
                ref.eOpposite = refs[r.target, r.opposite]
                # PyEcore ne marque pas eOpposite comme renseigné et l'omettrait du fichier.
                ref._isset[E.EReference.eOpposite_] = None
    return pkg


def build_instance(pkg: E.EPackage, mm: Metamodel, objects: list[InstanceObject]) -> dict[str, E.EObject]:
    """Construit les objets. Suppose l'instance déjà contrôlée par le validateur."""
    idx = Index(mm)
    built = {o.id: pkg.getEClassifier(o.class_name)() for o in objects}
    for o in objects:
        attrs, refs = idx.attributes(o.class_name), idx.references(o.class_name)
        for slot in o.attributes:
            spec = attrs[slot.name]
            if spec.type in idx.enums:
                enum = pkg.getEClassifier(spec.type)
                values = [enum.getEEnumLiteral(v) for v in slot.values]
            else:
                values = [convert(v, spec.type) for v in slot.values]
            _assign(built[o.id], slot.name, values, spec.upper)
        for slot in o.references:
            _assign(built[o.id], slot.name, [built[t] for t in slot.targets], refs[slot.name].upper)
    return built


def _assign(obj, name, values, upper):
    if upper == 1:
        if values:
            obj.eSet(name, values[0])
        return
    current = obj.eGet(name)
    for v in values:
        if not isinstance(v, E.EObject) or v not in current:  # l'opposé a pu déjà l'ajouter
            current.append(v)


def roots(objects) -> list[E.EObject]:
    return [o for o in objects if o.eContainer() is None]


def save(path: Path, contents: list[E.EObject]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    resource = ResourceSet().create_resource(URI(str(path)))
    resource.extend(contents)
    resource.save()


def load_package(path: Path) -> E.EPackage:
    return ResourceSet().get_resource(URI(str(path))).contents[0]


def load_instance(path: Path, pkg: E.EPackage) -> list[E.EObject]:
    rset = ResourceSet()
    rset.metamodel_registry[pkg.nsURI] = pkg
    return list(rset.get_resource(URI(str(path))).contents)


def to_spec(pkg: E.EPackage) -> Metamodel:
    """Opération inverse de `build_package`, pour lire les références du corpus."""
    enums, classes = [], []
    for c in pkg.eClassifiers:
        if isinstance(c, E.EEnum):
            enums.append(EnumSpec(name=c.name, literals=[lit.name for lit in c.eLiterals]))
        elif isinstance(c, E.EClass):
            classes.append(ClassSpec(
                name=c.name, abstract=bool(c.abstract), supertypes=[s.name for s in c.eSuperTypes],
                attributes=[Attribute(name=a.name, type=a.eType.name, lower=a.lowerBound, upper=a.upperBound)
                            for a in c.eStructuralFeatures if isinstance(a, E.EAttribute)],
                references=[Reference(name=r.name, target=r.eType.name, containment=bool(r.containment),
                                      lower=r.lowerBound, upper=r.upperBound,
                                      opposite=r.eOpposite.name if r.eOpposite else None)
                            for r in c.eStructuralFeatures if isinstance(r, E.EReference)]))
    return Metamodel(name=pkg.name, ns_uri=pkg.nsURI, ns_prefix=pkg.nsPrefix, enums=enums, classes=classes)


__all__ = ["PRIMITIVES", "build_instance", "build_package", "convert", "load_instance",
           "load_package", "roots", "save", "to_spec"]
