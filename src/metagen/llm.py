"""Accès à Groq : sorties structurées, respect des quotas, mesure des tokens et du temps."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Protocol, TypeVar

import groq
from pydantic import BaseModel, ValidationError

# Modèles Groq acceptant les schémas JSON stricts.
DEFAULT_MODEL = "openai/gpt-oss-120b"
# Dollars par million de tokens (entrée, sortie), relevés le 2026-12-26. Le palier gratuit ne
# facture rien : le coût calculé est un équivalent au tarif payant, utile pour comparer.
PRICES = {"openai/gpt-oss-120b": (0.33, 0.71), "openai/gpt-oss-20b": (0.17, 0.36), "qwen/qwen3.8-27b": (0.8, 4.0)}
FREE_TPM = 8000         # tokens par minute du palier gratuit ; borne aussi la taille d'une requête
LONGEST_WAIT = 120      # au-delà, c'est le quota journalier qui est atteint

S = TypeVar("S", bound=BaseModel)


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0        # hors attente due aux quotas

    def __add__(self, o: "Usage") -> "Usage":
        return Usage(self.calls + o.calls, self.input_tokens + o.input_tokens,
                     self.output_tokens + o.output_tokens, self.seconds + o.seconds)

    def cost(self, model: str) -> float | None:
        if model not in PRICES:
            return None
        pin, pout = PRICES[model]
        return (self.input_tokens * pin + self.output_tokens * pout) / 1e6


class LLMError(Exception):
    """Aucune sortie exploitable. `usage` garde les tokens déjà consommés."""

    def __init__(self, message: str, usage: Usage):
        super().__init__(message)
        self.usage = usage


class QuotaExhausted(Exception):
    """Quota journalier atteint : ce n'est pas un échec du système évalué."""


class LLM(Protocol):
    model: str

    def generate(self, role: str, system: str, prompt: str, schema: type[S]) -> tuple[S, Usage]: ...


def json_schema(schema: type[BaseModel]) -> dict:
    """Schéma pydantic sans les `title`, qui ne font que consommer des tokens."""
    def clean(node, names=False):
        if isinstance(node, dict):
            return {k: clean(v, k in ("properties", "$defs") and not names)
                    for k, v in node.items() if names or k != "title"}
        return [clean(v) for v in node] if isinstance(node, list) else node

    return clean(schema.model_json_schema())


class GroqLLM:
    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "low", tpm: int = FREE_TPM, attempts: int = 2,
                 client: groq.Groq | None = None, sleep=time.sleep, log=print):
        self.model, self.effort, self.tpm, self.attempts = model, effort, tpm, attempts
        self.client = client or groq.Groq(max_retries=0)    # les reprises sont gérées par `_call`
        self.sleep, self.log = sleep, log

    def generate(self, role, system, prompt, schema):
        total, problem = Usage(), ""
        fmt = {"type": "json_schema",
               "json_schema": {"name": schema.__name__, "strict": True, "schema": json_schema(schema)}}
        # Groq compte entrée + sortie maximale dans la limite par minute (mesuré : un peu plus de
        # 4 caractères par token). Une estimation trop basse est rattrapée par l'erreur 413.
        size = (len(system) + len(prompt) + len(json.dumps(fmt))) // 4
        room = min(self.tpm - size - 100, 32000)
        if room < 1000:
            raise LLMError(f"{role} : requête trop longue pour {self.tpm} tokens par minute", total)
        extra = {"reasoning_effort": self.effort} if "gpt-oss" in self.model else {}
        for _ in range(self.attempts):
            try:
                reply, seconds = self._call(role, total, room, model=self.model, response_format=fmt, **extra,
                                            messages=[{"role": "system", "content": system},
                                                      {"role": "user", "content": prompt}])
            except groq.BadRequestError as exc:
                if "json_validate_failed" not in str(exc):
                    raise
                total += Usage(calls=1)     # Groq ne communique pas les tokens dans ce cas
                problem = f"JSON incomplet ou non conforme (place pour la réponse : {room} tokens)"
                continue
            total += Usage(1, reply.usage.prompt_tokens, reply.usage.completion_tokens, seconds)
            choice = reply.choices[0]
            if choice.finish_reason != "stop":
                problem = f"sortie interrompue ({choice.finish_reason})"
                continue
            try:
                return schema.model_validate_json(choice.message.content or ""), total
            except ValidationError as exc:
                problem = f"sortie hors schéma ({exc.error_count()} erreurs)"
        raise LLMError(f"{role} : {problem} après {self.attempts} essais", total)

    def _call(self, role, total, room, **request):
        """Un appel, en patientant sur les limites par minute et les pannes passagères."""
        failures = 0
        while True:
            start = time.perf_counter()
            try:
                reply = self.client.chat.completions.create(max_completion_tokens=room, **request)
                return reply, time.perf_counter() - start
            except groq.RateLimitError as exc:
                wait = float(exc.response.headers.get("retry-after") or 60)
                if wait > LONGEST_WAIT:
                    raise QuotaExhausted(f"quota Groq atteint pour {self.model}, disponible dans "
                                         f"{wait / 60:.0f} min") from exc
                cause = "limite par minute"
            except (groq.InternalServerError, groq.APIConnectionError) as exc:
                wait, cause = 10 * (failures + 1), f"panne passagère ({type(exc).__name__})"
                if failures >= 5:
                    raise
            except groq.APIStatusError as exc:
                if exc.status_code != 413:
                    raise
                # Notre estimation était trop basse : Groq indique le dépassement exact.
                m = re.search(r"Limit (\d+), Requested (\d+)", str(exc))
                room -= int(m[2]) - int(m[1]) + 50 if m else room
                if room < 1000 or failures >= 5:
                    raise LLMError(f"{role} : requête trop longue pour ce quota Groq", total) from exc
                failures += 1
                continue
            failures += 1
            if failures > 10:
                raise QuotaExhausted(f"limite Groq toujours atteinte après {failures} essais")
            self.log(f"    {role} : {cause}, reprise dans {wait:.0f} s")
            self.sleep(wait + 1)
