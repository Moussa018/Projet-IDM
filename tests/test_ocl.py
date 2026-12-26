import pytest

from metagen.ecore import build_instance, build_package
from metagen.ocl import Evaluator, OclError, OclInvalid, compile_invariant
from metagen.pipeline import load_example


@pytest.fixture(scope="module")
def world():
    _, d = load_example()
    objects = build_instance(build_package(d.metamodel), d.metamodel, d.instance)
    return d.metamodel, objects


def run(world, body, obj="f"):
    mm, objects = world
    node = compile_invariant(body, objects[obj].eClass.name, mm)
    return Evaluator(mm, list(objects.values())).holds(node, objects[obj])


@pytest.mark.parametrize("body, expected", [
    ("1 + 2 * 3 = 7", True),
    ("10 - 3 - 2 = 5", True),
    ("7.div(2) = 3 and (-7).div(2) = -3 and (-7).mod(2) = -1", True),
    ("1 = 1.0", True),
    ("not false and true", True),
    ("true or false and false", True),
    ("false implies false", True),
    ("true xor true", False),
    ("'l''ete'.size() = 5", True),
    ("'abc'.substring(1, 2) = 'ab'", True),
    ("nom.matches('Nuits.*')", True),
    ("if nom.size() > 3 then true else false endif", True),
    ("let n : Integer = concerts->size() in n = 2", True),
    ("concerts.artistes->size() = 3", True),                 # collecte implicite : doublons gardés
    ("concerts.artistes->asSet()->size() = 2", True),
    ("concerts->collect(c | c.jauge)->sum() = 9300", True),
    ("concerts.jauge->max() = 4800", True),
    ("concerts->forAll(jauge > 4000)", True),                # variable implicite
    ("concerts->exists(c | c.artistes->size() = 2)", True),
    ("concerts->select(jauge > 4600)->size() = 1", True),
    ("concerts->reject(jauge > 4600)->size() = 1", True),
    ("scenes->isUnique(nom)", True),
    ("artistes->one(genre = Genre::JAZZ)", True),
    ("artistes->any(genre = Genre::JAZZ).nom = 'Trio Mistral'", True),
    ("artistes->any(genre = Genre::ELECTRO).oclIsUndefined()", True),
    ("Concert.allInstances()->size() = 2", True),
    ("scenes->sortedBy(capacite)->first().nom = 'Club'", True),
    ("Set{1, 2, 2}->size() = 2 and Sequence{1, 2, 2}->size() = 3", True),
    ("Set{1, 2}->union(Set{2, 3})->size() = 3", True),
    ("Set{1, 2}->includesAll(Set{1}) and Set{1}->excludes(4)", True),
    ("self.oclIsKindOf(Festival)", True),
    ("scenes->forAll(s | concerts->exists(c | c.scene = s))", False),
    ("concerts->forAll(a, b | a <> b implies a.debut <> b.debut)", True),
])
def test_evaluation(world, body, expected):
    assert run(world, body) is expected


@pytest.mark.parametrize("body, fragment", [
    ("self.inconnu = 1", "inconnu"),
    ("concerts.forAll(c | true)", "attendu"),
    ("concerts.size() > 1", "->"),
    ("nom > 3", "String"),
    ("nom", "Boolean"),
    ("nom = 3", "incompatibles"),
    ("artistes->forAll(genre = Genre::VALSE)", "littéral inconnu"),
    ("concerts->forAll(c | c.jauge)", "Boolean"),
    ("Concert->size() > 0", "allInstances"),
    ("(1 = 1", "attendu"),
    ("1 = 1 1", "inattendu"),
    ("context Festival inv: true", "inattendu"),
    ("concerts->truc()", "inconnue"),
    ("self.oclIsKindOf(Scene)", "héritage"),
    ("nom = #", "inattendu"),
    ("nom->oclIsUndefined()", "avec un point"),
    ("let n := 2 in n = 2", "n'existe pas"),
])
def test_static_errors(world, body, fragment):
    with pytest.raises(OclError, match=".*" + fragment.replace("->", "->")):
        run(world, body)


@pytest.mark.parametrize("body", [
    "1 / 0 = 1", "artistes->any(genre = Genre::ELECTRO).nom = 'x'", "Sequence{1}->at(4) = 1",
])
def test_invalid_values(world, body):
    with pytest.raises(OclInvalid):
        run(world, body)


def test_invalid_operand_is_absorbed(world):
    assert run(world, "1 / 0 = 1 or true")
    assert run(world, "1 / 0 = 1 implies true")
    assert not run(world, "1 / 0 = 1 and false")
