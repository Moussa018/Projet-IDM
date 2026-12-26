"""Précision, rappel et F1 d'un métamodèle généré face à une référence.

Conventions (à citer dans le rapport) :
- noms comparés sans casse, accent ni ponctuation ; similarité >= 0,8 acceptée ;
- appariement un à un, du plus similaire au moins similaire ;
- un attribut compte s'il est dans la classe appariée, ou dans un ancêtre ou descendant de celle-ci
  (le placer plus haut dans la hiérarchie n'est pas une erreur) ;
- une référence est comparée par ses extrémités, sans tenir compte de son nom ni de son sens ; deux
  références opposées forment une seule association.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .schemas import Index, Metamodel

THRESHOLD = 0.8


@dataclass
class Score:
    tp: int
    generated: int
    expected: int

    @property
    def precision(self):
        return self.tp / self.generated if self.generated else 0.0

    @property
    def recall(self):
        return self.tp / self.expected if self.expected else 0.0

    @property
    def f1(self):
        total = self.generated + self.expected
        return 2 * self.tp / total if total else 0.0


def normalize(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name)
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in plain if not unicodedata.combining(c)).lower())


def similarity(a: str, b: str) -> float:
    a, b = normalize(a), normalize(b)
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def _match(left, right, score) -> list[tuple]:
    pairs = sorted(((score(a, b), i, j) for i, a in enumerate(left) for j, b in enumerate(right)),
                   key=lambda p: (-p[0], p[1], p[2]))
    used_l, used_r, out = set(), set(), []
    for s, i, j in pairs:
        if s >= THRESHOLD and i not in used_l and j not in used_r:
            used_l.add(i)
            used_r.add(j)
            out.append((left[i], right[j]))
    return out


def associations(mm: Metamodel) -> list[tuple[str, str, str]]:
    out, seen = [], set()
    for c in mm.classes:
        for r in c.references:
            if (c.name, r.name) not in seen:
                seen.add((c.name, r.name))
                if r.opposite:
                    seen.add((r.target, r.opposite))
                out.append((c.name, r.name, r.target))
    return out


def compare(gen: Metamodel, ref: Metamodel) -> dict[str, Score]:
    gi, ri = Index(gen), Index(ref)
    classes = _match([c.name for c in gen.classes], [c.name for c in ref.classes], similarity)
    to_ref = dict(classes)

    def related(g: str, r: str) -> bool:
        """g correspond à r, à un ancêtre ou à un descendant de r."""
        for a in [g, *(c for c in gi.classes if gi.conforms(c, g) or gi.conforms(g, c))]:
            m = to_ref.get(a)
            if m == r or (a == g and m and (ri.conforms(m, r) or ri.conforms(r, m))):
                return True
        return False

    def attr_score(a, b):
        return similarity(a[1], b[1]) if related(a[0], b[0]) else 0

    def ref_score(a, b):
        ends = (related(a[0], b[0]) and related(a[2], b[2])) or (related(a[0], b[2]) and related(a[2], b[0]))
        if not ends:
            return 0
        exact = {to_ref.get(a[0]), to_ref.get(a[2])} == {b[0], b[2]}
        return THRESHOLD + (0.1 if exact else 0) + 0.1 * similarity(a[1], b[1])  # départage seulement

    g_attrs = [(c.name, a.name) for c in gen.classes for a in c.attributes]
    r_attrs = [(c.name, a.name) for c in ref.classes for a in c.attributes]
    g_refs, r_refs = associations(gen), associations(ref)
    return {
        "classes": Score(len(classes), len(gen.classes), len(ref.classes)),
        "attributs": Score(len(_match(g_attrs, r_attrs, attr_score)), len(g_attrs), len(r_attrs)),
        "references": Score(len(_match(g_refs, r_refs, ref_score)), len(g_refs), len(r_refs)),
    }
