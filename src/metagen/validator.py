"""Agent Validateur : entièrement outillé, aucun appel au LLM.

Étapes : structure Ecore -> construction et aller-retour XMI -> OCL (syntaxe et types)
-> conformité de l'instance -> évaluation des contraintes sur l'instance.
"""
from __future__ import annotations

import re
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import ecore
from .ocl import Evaluator, OclError, OclInvalid, compile_invariant
from .schemas import PRIMITIVES, Constraint, Design, Index, Metamodel

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass
class Issue:
    category: str       # metamodele, ocl, instance
    severity: str       # erreur, alerte
    location: str
    message: str

    def __str__(self):
        return f"[{self.category}/{self.severity}] {self.location} : {self.message}"


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)

    def error(self, category, location, message):
        self.issues.append(Issue(category, "erreur", location, message))

    def warn(self, category, location, message):
        self.issues.append(Issue(category, "alerte", location, message))

    @property
    def errors(self):
        return [i for i in self.issues if i.severity == "erreur"]

    @property
    def warnings(self):
        return [i for i in self.issues if i.severity == "alerte"]

    @property
    def valid(self):
        return not self.errors

    def ok(self, category):
        return not any(i.category == category for i in self.errors)

    def to_dict(self):
        return {"valide": self.valid, "problemes": [asdict(i) for i in self.issues]}


def check_metamodel(mm: Metamodel, rep: Report) -> None:
    def err(where, msg):
        rep.error("metamodele", where, msg)

    def ident(name, where):
        if not IDENT.fullmatch(name):
            err(where, f"nom invalide {name!r} (lettres sans accent, chiffres et _)")

    def bounds(f, where):
        if f.lower < 0 or f.upper == 0 or f.upper < -1 or (f.upper != -1 and f.lower > f.upper):
            err(where, f"multiplicité invalide {f.lower}..{f.upper}")

    ident(mm.name, "package")
    if not mm.ns_uri.strip() or not mm.ns_prefix.strip():
        err("package", "nsURI et nsPrefix sont obligatoires")
    if not mm.classes:
        err("package", "aucune classe")
    for name, n in Counter([c.name for c in mm.classes] + [e.name for e in mm.enums]).items():
        ident(name, name)
        if n > 1:
            err(name, "nom de classificateur dupliqué")
        if name in PRIMITIVES:
            err(name, "nom réservé à un type Ecore")
    for e in mm.enums:
        if not e.literals:
            err(e.name, "énumération sans littéral")
        for lit, n in Counter(e.literals).items():
            ident(lit, e.name)
            if n > 1:
                err(e.name, f"littéral dupliqué {lit}")

    idx = Index(mm)
    for c in mm.classes:
        for s in c.supertypes:
            if s not in idx.classes:
                err(c.name, f"supertype inconnu {s!r}")
            elif idx.conforms(s, c.name):
                err(c.name, f"cycle d'héritage via {s}")
        inherited = [f.name for a in idx.ancestors(c.name)
                     for f in [*idx.classes[a].attributes, *idx.classes[a].references]]
        for name, n in Counter(inherited).items():
            if n > 1:
                err(f"{c.name}.{name}", "propriété définie plusieurs fois (héritage compris)")
        for a in c.attributes:
            where = f"{c.name}.{a.name}"
            ident(a.name, where)
            bounds(a, where)
            if a.type in idx.classes:
                err(where, f"{a.type} est une classe : utiliser une référence")
            elif a.type not in PRIMITIVES and a.type not in idx.enums:
                err(where, f"type inconnu {a.type!r} (permis : {', '.join(PRIMITIVES)} ou une énumération)")
        for r in c.references:
            where = f"{c.name}.{r.name}"
            ident(r.name, where)
            bounds(r, where)
            if r.target not in idx.classes:
                err(where, f"cible inconnue {r.target!r}")
                continue
            if r.opposite:
                opp = next((o for o in idx.classes[r.target].references if o.name == r.opposite), None)
                if not opp:
                    err(where, f"opposé {r.target}.{r.opposite} introuvable")
                elif opp.target != c.name or opp.opposite != r.name:
                    err(where, f"{r.target}.{r.opposite} doit cibler {c.name} avec opposite={r.name!r}")
                elif r.containment and opp.containment:
                    err(where, "les deux extrémités sont en composition")
                elif r.containment and opp.upper != 1:
                    err(where, f"l'opposé d'une composition doit avoir upper=1 ({r.target}.{opp.name})")


def _round_trip(design: Design, rep: Report):
    """Construit, sérialise et recharge le métamodèle, comme le ferait un outil EMF."""
    try:
        pkg = ecore.build_package(design.metamodel)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.ecore"
            ecore.save(path, [pkg])
            if ecore.to_spec(ecore.load_package(path)) != design.metamodel:
                rep.error("metamodele", "XMI", "le métamodèle rechargé diffère de l'original")
        return ecore.build_package(design.metamodel)  # `pkg` reste lié au fichier supprimé
    except Exception as exc:  # toute erreur EMF est un diagnostic, pas un plantage
        rep.error("metamodele", "EMF", f"construction ou sérialisation impossible : {exc}")
        return None


def check_constraints(mm: Metamodel, constraints: list[Constraint], rep: Report):
    idx, compiled = Index(mm), []
    if not constraints:
        rep.error("ocl", "contraintes", "au moins une contrainte OCL est attendue")
    for (ctx, name), n in Counter((c.context, c.name) for c in constraints).items():
        if n > 1:
            rep.error("ocl", f"{ctx}::{name}", "nom de contrainte dupliqué")
    for c in constraints:
        where = f"{c.context}::{c.name}"
        if not IDENT.fullmatch(c.name):
            rep.error("ocl", where, "nom de contrainte invalide")
        if c.context not in idx.classes:
            rep.error("ocl", where, f"classe contexte inconnue {c.context!r}")
            continue
        try:
            compiled.append((c, compile_invariant(c.body, c.context, mm)))
        except OclError as exc:
            rep.error("ocl", where, f"{exc} — dans : {c.body}")
        except RecursionError:
            rep.error("ocl", where, "expression trop imbriquée")
    return compiled


def check_instance(design: Design, rep: Report) -> None:
    """Conformité au métamodèle, sur la description (avant construction EMF)."""
    idx = Index(design.metamodel)
    objects = {o.id: o for o in design.instance}

    def err(where, msg):
        rep.error("instance", where, msg)

    if not objects:
        return err("instance", "modèle instance vide")
    for oid, n in Counter(o.id for o in design.instance).items():
        if n > 1:
            err(oid, "identifiant dupliqué")

    links: dict[tuple[str, str], list[str]] = {}
    for o in design.instance:
        if o.class_name not in idx.classes:
            err(o.id, f"classe inconnue {o.class_name!r}")
            continue
        if idx.classes[o.class_name].abstract:
            err(o.id, f"{o.class_name} est abstraite")
        attrs, refs = idx.attributes(o.class_name), idx.references(o.class_name)
        for slot_name, n in Counter(s.name for s in [*o.attributes, *o.references]).items():
            if n > 1:
                err(f"{o.id}.{slot_name}", "propriété renseignée plusieurs fois")
        given = {}
        for slot in o.attributes:
            where = f"{o.id}.{slot.name}"
            if slot.name not in attrs:
                err(where, f"{o.class_name} n'a pas d'attribut {slot.name!r}")
                continue
            given[slot.name] = len(slot.values)
            spec = attrs[slot.name]
            for v in slot.values:
                if spec.type in idx.enums:
                    if v not in idx.enums[spec.type].literals:
                        err(where, f"{v!r} n'est pas un littéral de {spec.type}")
                else:
                    try:
                        ecore.convert(v, spec.type)
                    except ValueError:
                        err(where, f"{v!r} n'est pas un {spec.type}")
        for a in attrs.values():
            _count(err, f"{o.id}.{a.name}", given.get(a.name, 0), a)
        for slot in o.references:
            where = f"{o.id}.{slot.name}"
            if slot.name not in refs:
                err(where, f"{o.class_name} n'a pas de référence {slot.name!r}")
                continue
            links[o.id, slot.name] = list(dict.fromkeys(slot.targets))
            for t in slot.targets:
                if t not in objects:
                    err(where, f"objet cible inconnu {t!r}")
                elif not idx.conforms(objects[t].class_name, refs[slot.name].target):
                    err(where, f"{t} est un {objects[t].class_name}, {refs[slot.name].target} attendu")
    if not rep.ok("instance"):
        return

    # Une extrémité suffit : on complète l'autre avant de compter.
    for (oid, rname), targets in list(links.items()):
        ref = idx.references(objects[oid].class_name)[rname]
        if ref.opposite:
            for t in targets:
                back = links.setdefault((t, ref.opposite), [])
                if oid not in back:
                    back.append(oid)
    parents: dict[str, list[str]] = {}
    for o in design.instance:
        for r in idx.references(o.class_name).values():
            targets = links.get((o.id, r.name), [])
            _count(err, f"{o.id}.{r.name}", len(targets), r)
            if r.containment:
                for t in targets:
                    parents.setdefault(t, []).append(o.id)
    for child, owners in parents.items():
        if len(owners) > 1:
            err(child, f"contenu par plusieurs objets : {', '.join(owners)}")
        seen, cur = set(), child
        while cur in parents and cur not in seen:
            seen.add(cur)
            cur = parents[cur][0]
        if cur in seen:
            err(child, "cycle de composition")
    top = [o for o in objects if o not in parents]
    if len(top) > 1:
        rep.warn("instance", "racine", f"plusieurs objets racines : {', '.join(top)}")


def _count(err, where, n, spec):
    if n < spec.lower or (spec.upper != -1 and n > spec.upper):
        upper = "*" if spec.upper == -1 else spec.upper
        err(where, f"{n} valeur(s), multiplicité {spec.lower}..{upper}")


def evaluate_constraints(design: Design, compiled, objects, rep: Report) -> None:
    evaluator = Evaluator(design.metamodel, list(objects.values()))
    for c, node in compiled:
        where = f"{c.context}::{c.name}"
        targets = [(i, o) for i, o in objects.items() if evaluator.is_kind(o, c.context)]
        if not targets:
            rep.warn("ocl", where, "jamais exercée : aucun objet de cette classe dans l'instance")
        for oid, obj in targets:
            try:
                if not evaluator.holds(node, obj):
                    rep.error("instance", oid, f"viole la contrainte {where} : {c.body}")
            except OclInvalid as exc:
                rep.error("ocl", where, f"résultat invalide sur {oid} : {exc}")


def smells(mm: Metamodel, rep: Report) -> None:
    """Défauts détectables sans LLM ; transmis au Critique, jamais bloquants."""
    idx = Index(mm)
    used = {r.target for c in mm.classes for r in c.references}
    parents = {s for c in mm.classes for s in c.supertypes}
    enum_used = {a.type for c in mm.classes for a in c.attributes}
    for c in mm.classes:
        family = set(idx.ancestors(c.name))
        if not idx.references(c.name) and not family & used and c.name not in parents:
            rep.warn("metamodele", c.name, "classe isolée (aucune référence)")
        if c.abstract and c.name not in parents:
            rep.warn("metamodele", c.name, "classe abstraite sans sous-classe")
        if len(c.attributes) + len(c.references) > 12:
            rep.warn("metamodele", c.name, "classe surchargée (plus de 12 propriétés)")
    for e in mm.enums:
        if e.name not in enum_used:
            rep.warn("metamodele", e.name, "énumération inutilisée")
    if mm.classes and not any(r.containment for c in mm.classes for r in c.references):
        rep.warn("metamodele", "package", "aucune composition : pas de racine naturelle")
    for parent in parents:
        kids = [c for c in mm.classes if parent in c.supertypes]
        if len(kids) > 1:
            shared = set.intersection(*({(a.name, a.type) for a in k.attributes} for k in kids))
            for name, _ in sorted(shared):
                rep.warn("metamodele", parent, f"attribut {name!r} répété dans toutes les sous-classes")


def validate(design: Design) -> Report:
    rep = Report()
    for message in design.syntax_errors:
        rep.error("metamodele", "syntaxe", message)
    check_metamodel(design.metamodel, rep)
    if not rep.valid:
        return rep  # le reste n'a pas de sens sur un métamodèle incohérent
    smells(design.metamodel, rep)
    if not design.decisions:
        rep.warn("metamodele", "justifications", "aucun choix de modélisation justifié")
    pkg = _round_trip(design, rep)
    compiled = check_constraints(design.metamodel, design.constraints, rep)
    check_instance(design, rep)
    if pkg is None or not rep.ok("instance"):
        return rep
    try:
        objects = ecore.build_instance(pkg, design.metamodel, design.instance)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "i.xmi"
            ecore.save(path, ecore.roots(objects.values()))
            loaded = ecore.load_instance(path, pkg)
            count = sum(1 + sum(1 for _ in o.eAllContents()) for o in loaded)
            if count != len(objects):
                rep.error("instance", "XMI", f"{count} objets relus sur {len(objects)}")
        objects = ecore.build_instance(pkg, design.metamodel, design.instance)
    except Exception as exc:
        rep.error("instance", "EMF", f"construction ou sérialisation impossible : {exc}")
        return rep
    evaluate_constraints(design, compiled, objects, rep)
    return rep
