import json
from pathlib import Path

import groq
import groq._base_client
import pytest

from metagen import prompts
from metagen.demo import ScriptedLLM, broken_example, demo_llm
from metagen.evaluation import load_corpus, run_campaign
from metagen.llm import GroqLLM, LLMError, QuotaExhausted, Usage, json_schema
from metagen.metrics import compare
from metagen.pipeline import MultiAgent, load_example, run_system
from metagen.schemas import Analysis, Critique, Defect
from metagen.validator import validate
from metagen.wire import WireDesign, to_design, to_text, to_wire

http = groq._base_client.httpx      # la bibliothèque HTTP utilisée par le SDK installé

TEXT, GOOD = load_example()
ANALYSIS = Analysis(concepts=[], business_rules=[], ambiguities=[])
OK = Critique(defects=[], summary="")
MAJOR = Critique(summary="", defects=[
    Defect(severity="majeur", element="Scene", defect="manque", refactoring="ajouter")])


def agents(result):
    return [s["agent"] for s in result.trace]


def test_errors_go_back_to_designer():
    llm = demo_llm()
    result = run_system("multi-agents", llm, TEXT)
    assert result.valid and result.usage.calls == 4
    assert agents(result) == ["analyste", "concepteur", "validateur", "concepteur", "validateur", "critique"]
    repair_prompt = llm.calls[2][1]
    assert '<retours source="validateur">' in repair_prompt
    assert "Festival::jaugesPositives" in repair_prompt and "Concert::finApresDebut" in repair_prompt


def test_repair_budget_is_respected():
    llm = ScriptedLLM([ANALYSIS, *[broken_example()] * 3])
    result = MultiAgent(llm, max_repairs=2).run(TEXT)
    assert not result.valid and not llm.responses and result.design


def test_major_defect_triggers_refactoring():
    result = run_system("multi-agents", ScriptedLLM([ANALYSIS, GOOD, MAJOR, GOOD]), TEXT)
    assert result.valid
    assert agents(result)[-3:] == ["critique", "concepteur", "validateur"]


def test_minor_defects_are_not_sent_to_designer():
    mixed = Critique(summary="", defects=[*MAJOR.defects, Defect(
        severity="mineur", element="Artiste", defect="style", refactoring="créer une classe Pays")])
    llm = ScriptedLLM([ANALYSIS, GOOD, mixed, GOOD])
    run_system("multi-agents", llm, TEXT)
    assert "manque" in llm.calls[3][1] and "Pays" not in llm.calls[3][1]


def test_failed_refactoring_keeps_last_valid_version():
    llm = ScriptedLLM([ANALYSIS, GOOD, MAJOR, broken_example(), broken_example()])
    result = MultiAgent(llm, max_repairs=1).run(TEXT)
    assert result.valid and result.design == GOOD


def test_llm_failure_keeps_usage_and_valid_version():
    llm = ScriptedLLM([ANALYSIS, GOOD, LLMError("panne", Usage(2, 10, 5, 1.0))])
    result = run_system("multi-agents", llm, TEXT)
    assert result.valid and result.error == "panne" and result.usage.calls == 4


def test_ablation_without_critic():
    assert "critique" not in agents(run_system("sans-critique", ScriptedLLM([ANALYSIS, GOOD]), TEXT))


def test_metrics():
    ref = GOOD.metamodel
    assert all(s.f1 == 1 for s in compare(ref, ref).values())
    gen = ref.model_copy(deep=True)
    gen.classes = [c for c in gen.classes if c.name != "Artiste"]
    for c in gen.classes:
        c.references = [r for r in c.references if r.target != "Artiste"]
    s = compare(gen, ref)
    assert (s["classes"].precision, s["classes"].recall) == (1, 0.75)
    assert (s["references"].tp, s["references"].expected) == (3, 5)
    assert (s["attributs"].tp, s["attributs"].expected) == (6, 8)


CORPUS = Path(__file__).parents[1] / "corpus"


def quiet(_):
    pass


def test_campaign_stops_on_quota_then_resumes(tmp_path):
    corpus = load_corpus(CORPUS, ["bibliotheque", "clinique"])
    systems = ["zero-shot", "few-shot"]
    first = ScriptedLLM([GOOD, GOOD, GOOD, QuotaExhausted("fini")])
    assert len(run_campaign(first, corpus, systems, 2, tmp_path, log=quiet)) == 3
    assert not (tmp_path / "evaluation_humaine").exists()

    second = ScriptedLLM([GOOD] * 5)
    rows = run_campaign(second, corpus, systems, 2, tmp_path, log=quiet)
    assert len(rows) == 8 and not second.responses and all(r["valide"] for r in rows)
    assert "| zero-shot | 4 | 100% |" in (tmp_path / "synthese.md").read_text(encoding="utf-8")
    blind = "".join(p.read_text(encoding="utf-8-sig") for p in (tmp_path / "evaluation_humaine").rglob("*.*"))
    assert "zero-shot" not in blind and len(json.loads((tmp_path / "cle_anonymat.json").read_text())) == 8

    grid = tmp_path / "evaluation_humaine" / "grille.csv"
    grid.write_text("notes", encoding="utf-8")
    run_campaign(ScriptedLLM([]), corpus, systems, 2, tmp_path, log=quiet)
    assert grid.read_text(encoding="utf-8") == "notes"
    with pytest.raises(ValueError, match="réglages"):
        run_campaign(ScriptedLLM([]), corpus, systems, 2, tmp_path, max_repairs=1, log=quiet)


# --- Format compact ---
def test_wire_round_trip():
    assert to_design(to_wire(GOOD)).model_dump(exclude={"metamodel": {"ns_uri"}}) == \
        GOOD.model_dump(exclude={"metamodel": {"ns_uri"}})
    for _, reference in load_corpus(CORPUS).values():
        d = GOOD.model_copy(update={"metamodel": reference, "instance": []})
        assert to_design(to_wire(d)).metamodel.classes == reference.classes


def test_empty_value_means_unset():
    wire = to_wire(GOOD)
    wire.classes[3].attributes.append("annulation : EDate [0..1]")
    next(o for o in wire.instance if o.id == "c1").slots.append("annulation = ")
    assert validate(to_design(wire)).valid


def test_unreadable_line_is_sent_back_to_designer():
    wire = to_wire(GOOD)
    wire.classes[1].attributes[0] = "EString nom"
    wire.classes[3].references[0] = "scene : Scene [1..1] composite"
    llm = ScriptedLLM([ANALYSIS, wire, GOOD, OK])
    assert run_system("multi-agents", llm, TEXT).valid
    assert "« EString nom »" in llm.calls[2][1] and "composite »" in llm.calls[2][1]


# --- Client Groq contre un serveur HTTP factice ---
def answer(text, stop="stop"):
    return 200, {}, {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                     "choices": [{"index": 0, "finish_reason": stop, "message": {"role": "assistant", "content": text}}],
                     "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}}


def failure(status, message, **headers):
    return status, headers, {"error": {"message": message, "type": "x", "code": "x"}}


def fake_llm(replies, seen=None, waits=None):
    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        status, headers, body = replies.pop(0)
        return http.Response(status, headers=headers, json=body)

    client = groq.Groq(api_key="test", max_retries=0, http_client=http.Client(transport=http.MockTransport(handler)))
    return GroqLLM(client=client, sleep=(waits if waits is not None else []).append, log=quiet)


FINE = to_wire(GOOD).model_dump_json()


def test_groq_request_and_token_count():
    seen = []
    design, usage = fake_llm([answer("{", "length"), answer(FINE)], seen).generate("r", "sys", "texte", WireDesign)
    assert to_design(design).metamodel.classes == GOOD.metamodel.classes
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (2, 200, 100)
    spec = seen[0]["response_format"]["json_schema"]
    assert spec["strict"] and seen[0]["max_completion_tokens"] < 8000

    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for v in node.values():
                yield from objects(v)
        elif isinstance(node, list):
            for v in node:
                yield from objects(v)
    # Exigences du mode strict de Groq
    assert all(o["additionalProperties"] is False and set(o["required"]) == set(o["properties"])
               for o in objects(spec["schema"]))


def test_groq_waits_for_minute_limit():
    waits = []
    replies = [failure(429, "TPM", **{"retry-after": "12"}), failure(503, "panne"), answer(FINE)]
    _, usage = fake_llm(replies, waits=waits).generate("r", "s", "p", WireDesign)
    assert waits == [13, 21] and usage.calls == 1


def test_groq_daily_quota():
    with pytest.raises(QuotaExhausted):
        fake_llm([failure(429, "TPD", **{"retry-after": "3600"})]).generate("r", "s", "p", WireDesign)


def test_groq_shrinks_oversized_request():
    seen = []
    replies = [failure(413, "Request too large: Limit 8000, Requested 8400"), answer(FINE)]
    fake_llm(replies, seen).generate("r", "s", "p", WireDesign)
    assert seen[0]["max_completion_tokens"] - seen[1]["max_completion_tokens"] == 450


@pytest.mark.parametrize("replies", [[answer("{}"), answer("{}")],
                                     [failure(400, "json_validate_failed"), failure(400, "json_validate_failed")]])
def test_groq_unusable_output(replies):
    with pytest.raises(LLMError) as exc:
        fake_llm(replies).generate("r", "s", "p", WireDesign)
    assert exc.value.usage.calls == 2


@pytest.mark.parametrize("domain", [p.name for p in sorted(CORPUS.iterdir())])
def test_worst_prompt_fits_free_tier(domain):
    """Une correction (le plus long prompt) doit laisser la place de réécrire la conception."""
    text, reference = load_corpus(CORPUS, [domain])[domain]
    # Conception fictive réaliste : référence du domaine, 8 contraintes, 14 objets, 4 justifications.
    d = GOOD.model_copy(update={"metamodel": reference, "constraints": GOOD.constraints * 2,
                                "instance": GOOD.instance * 2, "decisions": GOOD.decisions + GOOD.decisions[:1]})
    analysis = "- Concept (classe) : une définition courte du concept\n" * 25
    feedback = ["[ocl/erreur] Concert::regle : propriété inconnue sur Concert (disponibles : a, b, c)"] * 4
    prompt = prompts.revise(text, analysis, to_text(d), feedback, "validateur")
    used = (len(prompt) + len(prompts.DESIGNER) + len(json.dumps(json_schema(WireDesign)))) // 3
    assert 8000 - used - 100 > len(to_text(d)) / 3
