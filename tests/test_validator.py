"""Chaque défaut injecté dans un modèle valide doit être détecté, dans la bonne catégorie."""
from pathlib import Path

import pytest

from metagen import ecore
from metagen.export import write_design
from metagen.pipeline import load_example
from metagen.schemas import Attribute, ClassSpec, Reference
from metagen.validator import Report, check_metamodel, validate

CORPUS = sorted((Path(__file__).parents[1] / "corpus").iterdir())


@pytest.fixture
def d():
    return load_example()[1]


def cls(d, name):
    return next(c for c in d.metamodel.classes if c.name == name)


def obj(d, oid):
    return next(o for o in d.instance if o.id == oid)


def slot(slots, name):
    return next(s for s in slots if s.name == name)


def test_example_is_valid(d):
    assert validate(d).issues == []


MUTATIONS = {
    "type inconnu": ("metamodele", lambda d: setattr(cls(d, "Scene").attributes[0], "type", "Texte")),
    "cible inconnue": ("metamodele", lambda d: setattr(cls(d, "Concert").references[0], "target", "Salle")),
    "cycle heritage": ("metamodele", lambda d: (cls(d, "Scene").supertypes.append("Artiste"),
                                                cls(d, "Artiste").supertypes.append("Scene"))),
    "propriete dupliquee": ("metamodele", lambda d: cls(d, "Scene").attributes.append(cls(d, "Scene").attributes[0])),
    "multiplicite": ("metamodele", lambda d: setattr(cls(d, "Scene").attributes[0], "upper", 0)),
    "oppose absent": ("metamodele", lambda d: setattr(cls(d, "Concert").references[0], "opposite", "concerts")),
    "nom invalide": ("metamodele", lambda d: setattr(d.metamodel.enums[0], "name", "Genre musical")),
    "aucune contrainte": ("ocl", lambda d: d.constraints.clear()),
    "contexte inconnu": ("ocl", lambda d: setattr(d.constraints[0], "context", "Salle")),
    "ocl mal type": ("ocl", lambda d: setattr(d.constraints[0], "body", "self.fin + 1 > 2")),
    "contrainte violee": ("instance", lambda d: setattr(slot(obj(d, "c1").attributes, "jauge"), "values", ["6000"])),
    "chevauchement": ("instance", lambda d: setattr(slot(obj(d, "c1").attributes, "fin"), "values",
                                                    ["2026-07-10T22:30:00"])),
    "entier attendu": ("instance", lambda d: setattr(slot(obj(d, "s1").attributes, "capacite"), "values", ["mille"])),
    "litteral inconnu": ("instance", lambda d: setattr(slot(obj(d, "a1").attributes, "genre"), "values", ["VALSE"])),
    "attribut requis": ("instance", lambda d: obj(d, "s1").attributes.pop()),
    "reference requise": ("instance", lambda d: obj(d, "c1").references.clear()),
    "cible mal typee": ("instance", lambda d: setattr(slot(obj(d, "c1").references, "scene"), "targets", ["a1"])),
    "cible absente": ("instance", lambda d: setattr(slot(obj(d, "c1").references, "scene"), "targets", ["zz"])),
    "classe abstraite": ("instance", lambda d: setattr(cls(d, "Scene"), "abstract", True)),
    "instance vide": ("instance", lambda d: d.instance.clear()),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_defect_is_detected(d, name):
    category, mutate = MUTATIONS[name]
    mutate(d)
    report = validate(d)
    assert not report.valid
    assert {i.category for i in report.errors} == {category}, [str(i) for i in report.errors]


def test_double_container(d):
    festival2 = obj(d, "f").model_copy(deep=True, update={"id": "f2"})
    d.instance.append(festival2)
    assert any("contenu par plusieurs" in i.message for i in validate(d).errors)


def test_one_side_of_opposite_is_enough(d):
    """La multiplicité de l'extrémité non renseignée est déduite de l'autre."""
    slot(cls(d, "Festival").references, "scenes").opposite = "festival"
    cls(d, "Scene").references.append(
        Reference(name="festival", target="Festival", containment=False, lower=1, upper=1, opposite="scenes"))
    assert validate(d).errors == []


def test_unexercised_constraint_is_reported(d):
    d.metamodel.classes.append(ClassSpec(name="Sponsor", abstract=False, supertypes=[], references=[],
                                         attributes=[Attribute(name="don", type="EInt", lower=1, upper=1)]))
    d.constraints.append(d.constraints[0].model_copy(update={"context": "Sponsor", "body": "don > 0"}))
    messages = " ".join(i.message for i in validate(d).warnings)
    assert "jamais exercée" in messages and "classe isolée" in messages


def test_exported_files_reload(d, tmp_path):
    write_design(d, validate(d), tmp_path)
    pkg = ecore.load_package(tmp_path / "festival.ecore")
    assert ecore.to_spec(pkg) == d.metamodel
    (root,) = ecore.load_instance(tmp_path / "instance.xmi", pkg)
    assert root.nom == "Nuits du Port"
    assert root.concerts[0].debut.hour == 20
    assert root.concerts[1].artistes[1].genre.name == "JAZZ"
    assert "inv finApresDebut: self.fin > self.debut" in (tmp_path / "festival.ocl").read_text(encoding="utf-8")


@pytest.mark.parametrize("folder", CORPUS, ids=lambda p: p.name)
def test_corpus_reference(folder):
    report = Report()
    check_metamodel(ecore.to_spec(ecore.load_package(folder / "reference.ecore")), report)
    assert report.valid, [str(i) for i in report.errors]
    assert (folder / "description.md").read_text(encoding="utf-8").strip()


def test_corpus_keeps_opposites():
    folder = next(p for p in CORPUS if p.name == "bibliotheque")
    refs = {(c.name, r.name): r.opposite for c in ecore.to_spec(ecore.load_package(folder / "reference.ecore")).classes
            for r in c.references}
    assert refs["Ouvrage", "exemplaires"] == "ouvrage" and refs["Auteur", "ouvrages"] == "auteurs"


def test_corpus_size():
    assert len(CORPUS) >= 6
