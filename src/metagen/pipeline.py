"""Orchestration LangGraph des quatre agents, et baselines « LLM seul ».

    Analyste -> Concepteur -> Validateur --valide--> Critique --rien de majeur--> fin
                    ^             | erreurs             | défauts majeurs
                    +-------------+---------------------+
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from . import prompts
from .llm import LLM, LLMError, Usage
from .schemas import Analysis, Critique, Design
from .validator import Report, validate
from .wire import WireDesign, to_design, to_text


@dataclass
class Result:
    system: str
    design: Optional[Design] = None
    report: Optional[Report] = None
    usage: Usage = field(default_factory=Usage)
    trace: list[dict] = field(default_factory=list)
    error: str = ""

    @property
    def valid(self) -> bool:
        return self.report is not None and self.report.valid


class State(TypedDict, total=False):
    text: str
    analysis: Analysis
    design: Design
    report: Report
    critique: Critique
    feedback: list[str]
    feedback_source: str
    best: tuple[Design, Report]     # dernière version valide
    repairs: int
    critiques: int


class MultiAgent:
    """`max_repairs` : corrections permises par cycle ; `max_critiques` : passages du Critique."""

    def __init__(self, llm: LLM, max_repairs: int = 3, max_critiques: int = 1, on_step=None):
        self.llm, self.max_repairs, self.max_critiques = llm, max_repairs, max_critiques
        self.on_step = on_step or (lambda step: None)

        g = StateGraph(State)
        g.add_node("analyste", self.analyst)
        g.add_node("concepteur", self.designer)
        g.add_node("validateur", self.validator)
        g.add_node("critique", self.critic)
        g.add_edge(START, "analyste")
        g.add_edge("analyste", "concepteur")
        g.add_edge("concepteur", "validateur")
        g.add_conditional_edges("validateur", self.after_validation, ["concepteur", "critique", END])
        g.add_conditional_edges("critique", self.after_critique, ["concepteur", END])
        self.graph = g.compile()

    def log(self, agent, usage=None, **details):
        step = {"agent": agent, **details}
        if usage:
            self.result.usage += usage
            step |= {"tokens_entree": usage.input_tokens, "tokens_sortie": usage.output_tokens,
                     "secondes": round(usage.seconds, 2)}
        self.result.trace.append(step)
        self.on_step(step)

    # --- nœuds ---
    def analyst(self, s: State) -> State:
        analysis, usage = self.llm.generate("analyste", prompts.ANALYST, prompts.domain(s["text"]), Analysis)
        self.log("analyste", usage, sortie=analysis.model_dump())
        return {"analysis": analysis, "feedback": [], "repairs": 0, "critiques": 0}

    def designer(self, s: State) -> State:
        analysis = prompts.analysis_text(s["analysis"])
        if s["feedback"]:
            prompt = prompts.revise(s["text"], analysis, to_text(s["design"]),
                                    s["feedback"], s["feedback_source"])
        else:
            prompt = prompts.design(s["text"], analysis)
        wire, usage = self.llm.generate("concepteur", prompts.DESIGNER, prompt, WireDesign)
        design = to_design(wire)
        self.log("concepteur", usage, sortie=design.model_dump(), motif=s.get("feedback_source", "initial"))
        return {"design": design}

    def validator(self, s: State) -> State:
        report = validate(s["design"])
        self.log("validateur", valide=report.valid, problemes=[str(i) for i in report.issues])
        out: State = {"report": report}
        if report.valid:
            out |= {"best": (s["design"], report), "repairs": 0}
        elif s["repairs"] < self.max_repairs:
            out |= {"repairs": s["repairs"] + 1, "feedback_source": "validateur",
                    "feedback": [str(i) for i in report.errors]}
        else:
            out |= {"feedback": []}     # budget épuisé
        return out

    def critic(self, s: State) -> State:
        critique, usage = self.llm.generate(
            "critique", prompts.CRITIC,
            prompts.critique(s["text"], to_text(s["design"]), [str(w) for w in s["report"].warnings]),
            Critique)
        self.log("critique", usage, sortie=critique.model_dump())
        return {"critique": critique, "critiques": s["critiques"] + 1, "feedback_source": "critique",
                # Les défauts mineurs restent au journal : les appliquer fait inventer des concepts.
                "feedback": [f"[{d.severity}] {d.element} : {d.defect} -> {d.refactoring}"
                             for d in critique.defects if d.severity == "majeur"]}

    # --- transitions ---
    def after_validation(self, s: State) -> str:
        if s["report"].valid:
            return "critique" if s["critiques"] < self.max_critiques else END
        return "concepteur" if s["feedback"] else END

    def after_critique(self, s: State) -> str:
        return "concepteur" if s["feedback"] else END

    def run(self, text: str, system: str = "multi-agents") -> Result:
        """Non réentrant : une instance par exécution simultanée."""
        self.result = Result(system)
        state: State = {"text": text}
        limit = 10 + 2 * (self.max_repairs + 1) * (self.max_critiques + 1) + self.max_critiques
        try:
            for state in self.graph.stream(state, {"recursion_limit": limit}, stream_mode="values"):
                pass
        except LLMError as exc:
            self.result.usage += exc.usage
            self.result.error = str(exc)
        # Une révision ratée ne doit pas faire perdre une version valide antérieure.
        if "best" in state:
            self.result.design, self.result.report = state["best"]
        elif "design" in state:
            self.result.design = state["design"]
            self.result.report = state.get("report") or validate(state["design"])
        return self.result


def load_example() -> tuple[str, Design]:
    raw = resources.files("metagen").joinpath("data", "exemple.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    return data["description"], Design.model_validate(data["design"])


def run_baseline(llm: LLM, text: str, system: str) -> Result:
    """LLM seul, un appel. Le validateur mesure le résultat mais ne le corrige pas."""
    prompt = prompts.domain(text)
    if system == "few-shot":
        example_text, example = load_example()
        prompt = prompts.few_shot(text, example_text, to_text(example))
    result = Result(system)
    try:
        wire, result.usage = llm.generate(system, prompts.BASELINE, prompt, WireDesign)
        result.design = to_design(wire)
        result.report = validate(result.design)
    except LLMError as exc:
        result.usage, result.error = exc.usage, str(exc)
    result.trace.append({"agent": system, "tokens_entree": result.usage.input_tokens,
                         "tokens_sortie": result.usage.output_tokens})
    return result


SYSTEMS = ("multi-agents", "sans-critique", "few-shot", "zero-shot")


def run_system(name: str, llm: LLM, text: str, max_repairs=3, max_critiques=1, on_step=None) -> Result:
    if name in ("zero-shot", "few-shot"):
        return run_baseline(llm, text, name)
    if name == "sans-critique":
        max_critiques = 0
    return MultiAgent(llm, max_repairs, max_critiques, on_step).run(text, name)
