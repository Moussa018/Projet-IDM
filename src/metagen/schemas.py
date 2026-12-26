"""Structures échangées entre agents.

Les agents ne produisent pas de XMI : ils remplissent ces schémas, et `ecore.py`
construit les artefacts EMF. Les erreurs restantes sont donc des erreurs de
modélisation, pas des erreurs de syntaxe XML.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

PRIMITIVES = ("EString", "EInt", "ELong", "EFloat", "EDouble", "EBoolean", "EDate")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Analyste ---------------------------------------------------------------
class Concept(Strict):
    name: str
    kind: Literal["classe", "attribut", "relation", "enumeration"]
    definition: str
    evidence: str = Field(description="Extrait court du texte source (moins de 10 mots)")


class Analysis(Strict):
    concepts: list[Concept]
    business_rules: list[str] = Field(description="Règles métier candidates à une contrainte OCL")
    ambiguities: list[str] = Field(description="Points flous du texte et interprétation retenue")


# --- Concepteur -------------------------------------------------------------
class Attribute(Strict):
    name: str
    type: str = Field(description=f"Un de {', '.join(PRIMITIVES)}, ou le nom d'une énumération")
    lower: int
    upper: int = Field(description="-1 pour *")


class Reference(Strict):
    name: str
    target: str
    containment: bool
    lower: int
    upper: int = Field(description="-1 pour *")
    opposite: Optional[str] = Field(description="Nom de la référence opposée dans la cible, ou null")


class ClassSpec(Strict):
    name: str
    abstract: bool
    supertypes: list[str]
    attributes: list[Attribute]
    references: list[Reference]


class EnumSpec(Strict):
    name: str
    literals: list[str]


class Metamodel(Strict):
    name: str
    ns_uri: str
    ns_prefix: str
    enums: list[EnumSpec]
    classes: list[ClassSpec]


class Constraint(Strict):
    context: str = Field(description="Nom de la classe contexte")
    name: str
    body: str = Field(description="Expression OCL booléenne seule, sans 'context' ni 'inv'")
    description: str


class AttributeValue(Strict):
    name: str
    values: list[str] = Field(description="Valeurs sous forme de texte, une seule si upper=1")


class ReferenceValue(Strict):
    name: str
    targets: list[str] = Field(description="Identifiants des objets cibles")


class InstanceObject(Strict):
    id: str
    class_name: str
    attributes: list[AttributeValue]
    references: list[ReferenceValue]


class Decision(Strict):
    element: str
    choice: str
    alternatives: str
    justification: str


class Design(Strict):
    metamodel: Metamodel
    constraints: list[Constraint]
    instance: list[InstanceObject]
    decisions: list[Decision]
    syntax_errors: list[str] = []       # lignes du LLM que `wire.py` n'a pas su lire


# --- Critique ---------------------------------------------------------------
class Defect(Strict):
    severity: Literal["majeur", "mineur"]
    element: str
    defect: str
    refactoring: str


class Critique(Strict):
    defects: list[Defect]
    summary: str


# --- Consultation du métamodèle ---------------------------------------------
class Index:
    """Accès rapide au métamodèle, héritage compris (tolère les cycles)."""

    def __init__(self, mm: Metamodel):
        self.mm = mm
        self.classes = {c.name: c for c in mm.classes}
        self.enums = {e.name: e for e in mm.enums}

    def ancestors(self, name: str) -> list[str]:
        """La classe elle-même, puis tous ses ancêtres."""
        seen: list[str] = []
        todo = [name]
        while todo:
            n = todo.pop(0)
            if n in self.classes and n not in seen:
                seen.append(n)
                todo += self.classes[n].supertypes
        return seen

    def conforms(self, sub: str, sup: str) -> bool:
        return sup in self.ancestors(sub)

    def attributes(self, name: str) -> dict[str, Attribute]:
        return {a.name: a for c in self.ancestors(name) for a in self.classes[c].attributes}

    def references(self, name: str) -> dict[str, Reference]:
        return {r.name: r for c in self.ancestors(name) for r in self.classes[c].references}
