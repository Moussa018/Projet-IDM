"""Écriture des livrables : .ecore, .ocl, .xmi, justifications et journal."""
from __future__ import annotations

import json
from pathlib import Path

from . import ecore
from .pipeline import Result
from .schemas import Design


def ocl_document(design: Design) -> str:
    out = [f"import '{design.metamodel.name}.ecore'", "", f"package {design.metamodel.name}", ""]
    for c in design.constraints:
        out += [f"-- {' '.join(c.description.split())}", f"context {c.context}", f"inv {c.name}: {c.body}", ""]
    return "\n".join([*out, "endpackage", ""])


def rationale(design: Design) -> str:
    out = [f"# Choix de modélisation : {design.metamodel.name}", ""]
    for d in design.decisions:
        out += [f"## {d.element}", "", f"- **Choix** : {d.choice}", f"- **Alternatives** : {d.alternatives}",
                f"- **Justification** : {d.justification}", ""]
    return "\n".join(out)


def write_design(design: Design, report, out: Path) -> None:
    """Écrit ce qui peut l'être : le .ecore et le .xmi supposent leur partie valide."""
    out.mkdir(parents=True, exist_ok=True)
    name = design.metamodel.name if report.ok("metamodele") else "modele"
    (out / "conception.json").write_text(design.model_dump_json(indent=2), encoding="utf-8")
    (out / f"{name}.ocl").write_text(ocl_document(design), encoding="utf-8")
    (out / "justifications.md").write_text(rationale(design), encoding="utf-8")
    if report.ok("metamodele"):
        pkg = ecore.build_package(design.metamodel)
        ecore.save(out / f"{name}.ecore", [pkg])
        if report.ok("instance"):
            pkg = ecore.build_package(design.metamodel)
            objects = ecore.build_instance(pkg, design.metamodel, design.instance)
            ecore.save(out / "instance.xmi", ecore.roots(objects.values()))


def write_result(result: Result, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    if result.design:
        write_design(result.design, result.report, out)
        (out / "validation.json").write_text(
            json.dumps(result.report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    journal = {"systeme": result.system, "erreur": result.error, "usage": vars(result.usage), "etapes": result.trace}
    (out / "journal.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")
