"""Campagne d'évaluation : systèmes x domaines x répétitions."""
from __future__ import annotations

import csv
import json
import random
from pathlib import Path
from statistics import mean

import groq

from .ecore import load_package, to_spec
from .export import write_design, write_result
from .llm import QuotaExhausted
from .metrics import compare
from .pipeline import run_system
from .schemas import Design
from .validator import validate

KINDS = ("classes", "attributs", "references")
CRITERIA = ("fidelite", "completude", "lisibilite", "pertinence_ocl", "qualite_justifications")


def load_corpus(root: Path, only=None) -> dict[str, tuple[str, object]]:
    found = {d.name: d for d in sorted(root.iterdir()) if (d / "description.md").exists()}
    unknown = set(only or []) - set(found)
    if unknown:
        raise ValueError(f"domaine inconnu : {', '.join(sorted(unknown))} (corpus : {', '.join(found)})")
    return {n: ((d / "description.md").read_text(encoding="utf-8"), to_spec(load_package(d / "reference.ecore")))
            for n, d in found.items() if not only or n in only}


def row_for(domain, repeat, result, reference, model) -> dict:
    rep = result.report
    row = {"systeme": result.system, "domaine": domain, "repetition": repeat, "valide": int(result.valid)}
    for cat in ("metamodele", "ocl", "instance"):
        # Un métamodèle invalide interrompt la validation : la suite n'est pas acquise.
        row[f"{cat}_ok"] = int(bool(rep) and rep.ok("metamodele") and rep.ok(cat))
    scores = compare(result.design.metamodel, reference) if result.design else {}
    for k in KINDS:
        s = scores.get(k)
        for label, value in (("precision", "precision"), ("rappel", "recall"), ("f1", "f1")):
            row[f"{k}_{label}"] = round(getattr(s, value), 4) if s else 0.0
    cost = result.usage.cost(model)
    row |= {"appels": result.usage.calls, "tokens_entree": result.usage.input_tokens,
            "tokens_sortie": result.usage.output_tokens, "secondes": round(result.usage.seconds, 1),
            "cout_usd": "" if cost is None else round(cost, 6), "erreur": result.error}
    return row


def run_campaign(llm, corpus, systems, repeats, out: Path, max_repairs=3, max_critiques=1, log=print) -> list[dict]:
    """Reprend une campagne interrompue : les exécutions déjà enregistrées dans `out` sont conservées."""
    out.mkdir(parents=True, exist_ok=True)
    config = {"modele": llm.model, "effort": getattr(llm, "effort", None),
              "corrections": max_repairs, "critiques": max_critiques}
    config_file = out / "configuration.json"
    if config_file.exists() and json.loads(config_file.read_text(encoding="utf-8")) != config:
        raise ValueError(f"{out} contient une campagne aux réglages différents : choisir un autre dossier avec -o")
    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")

    # Répétition par répétition : une campagne interrompue reste comparable entre systèmes.
    jobs = [(r, d, s) for r in range(1, repeats + 1) for d in corpus for s in systems]
    complete = True
    for repeat, domain, system in jobs:
        folder = out / domain / f"{system}-{repeat}"
        if (folder / "ligne.json").exists():
            continue
        text, reference = corpus[domain]
        try:
            result = run_system(system, llm, text, max_repairs, max_critiques)
        except QuotaExhausted as exc:
            log(f"\nARRÊT : {exc}. Relancer la même commande pour reprendre.")
            complete = False
            break
        except (groq.APIConnectionError, groq.InternalServerError) as exc:
            # Panne d'infrastructure : exclue des moyennes, ce n'est pas un échec du système évalué.
            log(f"{domain:<17} {system:<13} #{repeat} IGNORÉ, à relancer : {exc}")
            complete = False
            continue
        write_result(result, folder)
        row = row_for(domain, repeat, result, reference, llm.model)
        (folder / "ligne.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        log(f"{domain:<17} {system:<13} #{repeat} valide={'oui' if row['valide'] else 'non'} "
            f"F1 classes={row['classes_f1']:.2f}" + (f"  ÉCHEC : {result.error}" if result.error else ""))

    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob("*/*/ligne.json"))]
    if not rows:
        raise ValueError("aucune exécution n'a abouti")
    _write_csv(out / "resultats.csv", rows)
    (out / "synthese.md").write_text(summary(rows), encoding="utf-8")
    sheet = out / "evaluation_humaine"
    if complete and sheet.exists():
        log(f"{sheet} existe déjà : conservé, pour ne pas écraser des notes")
    elif complete:
        human_sheet(rows, out, sheet)
    return rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # BOM : accents corrects dans Excel
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def summary(rows: list[dict]) -> str:
    """Moyennes par système. Un échec du LLM compte 0 en F1 et en validité."""
    out = ["# Synthèse", "", "| Système | n | Validité | Ecore | OCL | Instance | F1 classes | F1 attributs "
           "| F1 références | Tokens | Temps (s) | Coût équivalent ($) |", "|" + "---|" * 12]
    for system in dict.fromkeys(r["systeme"] for r in rows):
        rs = [r for r in rows if r["systeme"] == system]

        def avg(key):
            return mean(r[key] for r in rs)

        cost = f"{avg('cout_usd'):.4f}" if all(r["cout_usd"] != "" for r in rs) else "n/d"
        cells = [system, len(rs), *(f"{avg(k):.0%}" for k in ("valide", "metamodele_ok", "ocl_ok", "instance_ok")),
                 *(f"{avg(k + '_f1'):.2f}" for k in KINDS),
                 f"{avg('tokens_entree') + avg('tokens_sortie'):.0f}", f"{avg('secondes'):.0f}", cost]
        out.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(out) + "\n"


def human_sheet(rows: list[dict], runs: Path, out: Path) -> None:
    """Grille de Likert (1 à 5) en aveugle : l'évaluateur ne voit pas le système d'origine."""
    items = [f"{r['domaine']}/{r['systeme']}-{r['repetition']}" for r in rows]
    items = [i for i in items if (runs / i / "conception.json").exists()]
    if not items:
        return
    random.shuffle(items)
    sheet, key = [], {}
    for n, item in enumerate(items, 1):
        code = f"M{n:03d}"
        design = Design.model_validate_json((runs / item / "conception.json").read_text(encoding="utf-8"))
        write_design(design, validate(design), out / code)
        sheet.append({"code": code, "domaine": item.split("/")[0], "evaluateur": "",
                      **{c: "" for c in CRITERIA}, "commentaire": ""})
        key[code] = item
    _write_csv(out / "grille.csv", sheet)
    (runs / "cle_anonymat.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
