from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

import groq

from .evaluation import load_corpus, run_campaign
from .export import write_result
from .llm import DEFAULT_MODEL, FREE_TPM, GroqLLM, QuotaExhausted
from .pipeline import SYSTEMS, load_example, run_system
from .schemas import Design
from .validator import validate


def show(step: dict) -> None:
    agent = step["agent"]
    if agent == "validateur":
        errors = [p for p in step["problemes"] if "/erreur]" in p]
        print(f"[validateur] {'valide' if step['valide'] else f'{len(errors)} erreur(s)'}")
        for e in errors:
            print("   ", e)
    elif agent == "critique":
        print(f"[critique] {len(step['sortie']['defects'])} défaut(s)")
        for d in step["sortie"]["defects"]:
            print(f"    [{d['severity']}] {d['element']} : {d['defect']}")
    else:
        print(f"[{agent}] terminé")


def connect(a) -> GroqLLM:
    """Clé lue dans GROQ_API_KEY, sinon dans le fichier .env du dossier courant."""
    env = Path(".env")
    if not os.environ.get("GROQ_API_KEY") and env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "GROQ_API_KEY":
                os.environ["GROQ_API_KEY"] = value.strip().strip("\"'")
    if not os.environ.get("GROQ_API_KEY"):
        raise ValueError("clé Groq absente. Copier .env.example vers .env et y coller la clé créée sur "
                         "https://console.groq.com/keys (sans clé : metagen demo)")
    return GroqLLM(a.modele, a.effort, a.tpm)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="metagen")
    sub = p.add_subparsers(dest="cmd", required=True)

    llm_opts = argparse.ArgumentParser(add_help=False)
    llm_opts.add_argument("--modele", default=DEFAULT_MODEL)
    llm_opts.add_argument("--effort", default="low", choices=["low", "medium", "high"],
                          help="effort de raisonnement ; au-delà de low, le quota gratuit devient étroit")
    llm_opts.add_argument("--tpm", type=int, default=FREE_TPM, help="limite Groq en tokens par minute")
    llm_opts.add_argument("--corrections", type=int, default=3, help="corrections maximales par cycle")
    llm_opts.add_argument("--critiques", type=int, default=1, help="passages maximaux du Critique")

    g = sub.add_parser("generer", parents=[llm_opts], help="générer un métamodèle depuis un texte")
    g.add_argument("fichier", type=Path)
    g.add_argument("--systeme", choices=SYSTEMS, default="multi-agents")
    g.add_argument("-o", "--sortie", type=Path)

    e = sub.add_parser("evaluer", parents=[llm_opts], help="comparer les systèmes sur le corpus")
    e.add_argument("--corpus", type=Path, default=Path("corpus"))
    e.add_argument("--domaines", nargs="+")
    e.add_argument("--systemes", nargs="+", choices=SYSTEMS, default=list(SYSTEMS))
    e.add_argument("--repetitions", type=int, default=1)
    e.add_argument("-o", "--sortie", type=Path, help="même dossier = reprise de la campagne")

    v = sub.add_parser("valider", help="valider un fichier conception.json, sans LLM")
    v.add_argument("fichier", type=Path)

    d = sub.add_parser("demo", help="dérouler la boucle avec un LLM simulé, sans clé API")
    d.add_argument("-o", "--sortie", type=Path, default=Path("sorties/demo"))

    a = p.parse_args(argv)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        if a.cmd == "valider":
            report = validate(Design.model_validate_json(a.fichier.read_text(encoding="utf-8")))
            for issue in report.issues:
                print(issue)
            print("VALIDE" if report.valid else "INVALIDE")
            return 0 if report.valid else 1
        if a.cmd == "evaluer":
            out = a.sortie or Path("sorties") / f"evaluation-{a.modele.split('/')[-1]}"
            run_campaign(connect(a), load_corpus(a.corpus, a.domaines), a.systemes, a.repetitions, out,
                         a.corrections, a.critiques)
            print("\n" + (out / "synthese.md").read_text(encoding="utf-8"))
            print(f"Résultats dans {out}")
            return 0
        if a.cmd == "demo":
            from .demo import demo_llm
            print("LLM SIMULÉ : réponses écrites d'avance, seule la validation est réelle.\n")
            out, result = a.sortie, run_system("multi-agents", demo_llm(), load_example()[0], on_step=show)
        else:
            out = a.sortie or Path("sorties") / f"{a.fichier.stem}-{stamp}"
            result = run_system(a.systeme, connect(a), a.fichier.read_text(encoding="utf-8"),
                                a.corrections, a.critiques, show)
    except QuotaExhausted as exc:
        print(f"Arrêt : {exc}", file=sys.stderr)
        return 2
    except (groq.AuthenticationError, groq.PermissionDeniedError) as exc:
        print(f"Clé Groq refusée : {exc}", file=sys.stderr)
        return 2
    except groq.APIStatusError as exc:
        print(f"Erreur de Groq ({exc.status_code}) : {exc}", file=sys.stderr)
        return 2
    except groq.APIConnectionError as exc:
        print(f"Groq injoignable : {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    write_result(result, out)
    u = result.usage
    print(f"\n{'VALIDE' if result.valid else 'INVALIDE'} - {u.calls} appel(s), {u.input_tokens} tokens en entrée, "
          f"{u.output_tokens} en sortie, {u.seconds:.0f} s\nLivrables dans {out}")
    if result.error:
        print(f"Échec du LLM : {result.error}", file=sys.stderr)
    return 0 if result.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
