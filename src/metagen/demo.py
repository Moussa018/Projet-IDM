"""LLM simulé pour voir la boucle tourner sans clé API.

Ses réponses sont écrites d'avance : il ne mesure rien et ne doit jamais servir à l'évaluation.
"""
from __future__ import annotations

from .llm import Usage
from .pipeline import load_example
from .schemas import Analysis, Concept, Critique, Defect, Design
from .wire import to_wire


class ScriptedLLM:
    model = "simulation"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def generate(self, role, system, prompt, schema):
        self.calls.append((role, prompt))
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Design):
            answer = to_wire(answer)
        assert isinstance(answer, schema), f"{role} attend {schema.__name__}"
        return answer, Usage(calls=1)


def broken_example() -> Design:
    """L'exemple avec deux erreurs OCL typiques d'un LLM."""
    _, good = load_example()
    bad = good.model_copy(deep=True)
    bad.constraints[0].body = "self.fin > self.dateDebut"               # propriété inexistante
    bad.constraints[1].body = "self.concerts.forAll(c | c.jauge > 0)"   # '.' au lieu de '->'
    return bad


def demo_llm() -> ScriptedLLM:
    _, good = load_example()
    analysis = Analysis(
        concepts=[Concept(name="Concert", kind="classe", definition="Représentation programmée",
                          evidence="Chaque concert a lieu sur une scène")],
        business_rules=["Un concert finit après son début"], ambiguities=[])
    critique = Critique(summary="Modèle fidèle au texte.", defects=[
        Defect(severity="mineur", element="Artiste.nom", defect="Homonymes possibles",
               refactoring="Ajouter un identifiant si le besoin se confirme")])
    return ScriptedLLM([analysis, broken_example(), good, critique])
