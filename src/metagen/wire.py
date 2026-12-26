"""Format compact échangé avec le LLM.

Le palier gratuit de Groq limite chaque requête à quelques milliers de tokens, entrée et sortie
comprises : propriétés et valeurs sont donc écrites sur une ligne au lieu d'objets JSON.

    attribut   dateSortie : EDate [0..1]
    référence  chambres : Chambre [0..*] containment opposite service
    valeur     nom = Clinique du Parc        chambres = ch1 ch2
"""
from __future__ import annotations

import re

from pydantic import Field

from .schemas import (Attribute, AttributeValue, ClassSpec, Constraint, Decision, Design, EnumSpec, Index,
                      InstanceObject, Metamodel, Reference, ReferenceValue, Strict)

FEATURE = re.compile(r"\s*(\w+)\s*:\s*(\w+)\s*(?:\[\s*(\d+|\*)\s*(?:\.\.\s*(\d+|\*)\s*)?\])?\s*(.*?)\s*")
OPTIONS = re.compile(r"(containment)?\s*(?:opposite\s+(\w+))?")


class WireClass(Strict):
    name: str
    abstract: bool
    supertypes: list[str]
    attributes: list[str] = Field(description="nom : Type [min..max]")
    references: list[str] = Field(description="nom : Classe [min..max] containment opposite nomOppose")


class WireObject(Strict):
    id: str
    class_name: str
    slots: list[str] = Field(description="propriete = valeur")


class WireDesign(Strict):
    package: str
    enums: list[EnumSpec]
    classes: list[WireClass]
    constraints: list[Constraint]
    instance: list[WireObject]
    decisions: list[Decision]


def _feature(line: str):
    m = FEATURE.fullmatch(line)
    if not m:
        return None
    name, type_, low, high, rest = m.groups()
    if low is None:
        low = high = "1"
    elif high is None:                      # [n] vaut n..n et [*] vaut 0..*
        low, high = ("0", "*") if low == "*" else (low, low)
    if low == "*":
        return None
    return name, type_, int(low), -1 if high == "*" else int(high), rest


def to_design(w: WireDesign) -> Design:
    """Les lignes illisibles sont écartées et signalées dans `syntax_errors`, pour le Validateur."""
    errors: list[str] = []
    classes = []
    for c in w.classes:
        attributes, references = [], []
        for line in c.attributes:
            f = _feature(line)
            if f and not f[4]:
                attributes.append(Attribute(name=f[0], type=f[1], lower=f[2], upper=f[3]))
            else:
                errors.append(f"{c.name} : attribut illisible « {line} », attendu « nom : Type [min..max] »")
        for line in c.references:
            f = _feature(line)
            options = OPTIONS.fullmatch(f[4]) if f else None
            if options:
                references.append(Reference(name=f[0], target=f[1], lower=f[2], upper=f[3],
                                            containment=bool(options[1]), opposite=options[2]))
            else:
                errors.append(f"{c.name} : référence illisible « {line} », attendu "
                              "« nom : Classe [min..max] containment opposite nomOppose »")
        classes.append(ClassSpec(name=c.name, abstract=c.abstract, supertypes=c.supertypes,
                                 attributes=attributes, references=references))
    mm = Metamodel(name=w.package, ns_uri=f"http://metagen/{w.package}", ns_prefix=w.package,
                   enums=w.enums, classes=classes)
    idx = Index(mm)
    instance = []
    for o in w.instance:
        attrs, refs = idx.attributes(o.class_name), idx.references(o.class_name)
        values: dict[str, list[str]] = {}
        for line in o.slots:
            name, sep, value = line.partition("=")
            if not sep:
                errors.append(f"objet {o.id} : valeur illisible « {line} », attendu « propriete = valeur »")
                continue
            slot, value = values.setdefault(name.strip(), []), value.strip()
            if value or getattr(attrs.get(name.strip()), "type", "") == "EString":
                slot.append(value)      # « dateSortie = » : propriété non renseignée
        instance.append(InstanceObject(
            id=o.id, class_name=o.class_name,
            attributes=[AttributeValue(name=n, values=v) for n, v in values.items() if n not in refs],
            references=[ReferenceValue(name=n, targets=re.split(r"[\s,]+", " ".join(v).strip(" ,")) if any(v) else [])
                        for n, v in values.items() if n in refs]))
    return Design(metamodel=mm, constraints=w.constraints, instance=instance, decisions=w.decisions,
                  syntax_errors=errors)


def to_wire(d: Design) -> WireDesign:
    def card(f):
        return "" if (f.lower, f.upper) == (1, 1) else f" [{f.lower}..{'*' if f.upper == -1 else f.upper}]"

    return WireDesign(
        package=d.metamodel.name, enums=d.metamodel.enums, constraints=d.constraints, decisions=d.decisions,
        classes=[WireClass(
            name=c.name, abstract=c.abstract, supertypes=c.supertypes,
            attributes=[f"{a.name} : {a.type}{card(a)}" for a in c.attributes],
            references=[f"{r.name} : {r.target}{card(r)}" + (" containment" if r.containment else "")
                        + (f" opposite {r.opposite}" if r.opposite else "") for r in c.references],
        ) for c in d.metamodel.classes],
        instance=[WireObject(id=o.id, class_name=o.class_name, slots=[
            *(f"{s.name} = {v}" for s in o.attributes for v in s.values),
            *(f"{s.name} = {' '.join(s.targets)}" for s in o.references)]) for o in d.instance])


def to_text(d: Design) -> str:
    return to_wire(d).model_dump_json()
