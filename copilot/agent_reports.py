"""Verify model-selected claims against the already authorized Athena snapshot.

The model may select observations and cautious investigation suggestions. It may
not write published prose, source identifiers, causal conclusions or timestamps.
Those values are constructed exclusively from server-owned evidence.
"""

import json
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Metric = Literal[
    "samples",
    "failed",
    "redirect_responses",
    "median_total_ms",
    "median_end_to_end_ms",
    "end_to_end_samples",
]
Language = Literal["es", "en"]
Suggestion = Literal["compare_vantages", "inspect_dns_tcp_tls", "inspect_application_traces"]
METRICS = (
    "samples",
    "failed",
    "redirect_responses",
    "median_total_ms",
    "median_end_to_end_ms",
    "end_to_end_samples",
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Claim(StrictModel):
    fact_index: int = Field(ge=0, le=9999)
    metric: Metric
    value: int | float
    query_id: str = Field(min_length=1, max_length=100)


class ModelDraft(StrictModel):
    claims: list[Claim] = Field(max_length=120)
    suggestions: list[Suggestion] = Field(default_factory=list, max_length=3)


class VerifiedObservation(StrictModel):
    fact_index: int
    query_id: str
    metric: Metric
    value: int | float
    target: str
    vantage: str
    mode: str
    measurement_kind: str
    latest: str | None
    evidence_ids: list[str]
    evidence_id_count: int
    confidence: Literal["observed"] = "observed"


class Coverage(StrictModel):
    scope: str
    sample_count: int = Field(ge=0)
    fact_count: int = Field(ge=0)
    eligible_observation_count: int = Field(ge=0)
    published_observation_count: int = Field(ge=0)
    truncated_possible: bool
    model_item_count: int = Field(ge=0)


class Verification(StrictModel):
    status: Literal["verified", "fallback"]
    rejected_model_reports: Literal[0, 1]


class VerifiedReport(StrictModel):
    schema_version: Literal[1] = 1
    language: Language
    query_id: str
    generated_at: str
    window_start: str | None
    window_end: str | None
    observations: list[VerifiedObservation]
    hypotheses: list[str]
    limitations: list[str]
    coverage: Coverage
    verification: Verification


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def evidence_claims(evidence):
    """Only server-computed aggregate fields are eligible, never arbitrary text."""
    claims = []
    for index, fact in enumerate(evidence.get("facts", [])):
        for metric in METRICS:
            value = fact.get(metric)
            if _number(value):
                claims.append(
                    dict(fact_index=index, metric=metric, value=value, query_id=evidence["query_id"])
                )
    return claims


def verify_claims(draft, evidence):
    allowed = {(c["fact_index"], c["metric"]): c["value"] for c in evidence_claims(evidence)}
    seen = set()
    for claim in draft.claims:
        key = (claim.fact_index, claim.metric)
        if (
            claim.query_id != evidence["query_id"]
            or key not in allowed
            or not _number(claim.value)
            or claim.value != allowed[key]
            or key in seen
        ):
            raise ValueError("Unverified observation")
        seen.add(key)
    if allowed and not seen:
        raise ValueError("Missing observations")


def report_from_model(content, evidence, language: Language = "es"):
    """Reject the entire draft on any mismatch, with a safe evidence-only fallback.

    A rejection is a per-response deterministic metric, not a claim that a cloud
    monitoring metric or a paid LLM evaluation has been deployed.
    """
    if not isinstance(evidence.get("query_id"), str) or not evidence["query_id"]:
        raise ValueError("Evidence query provenance required")
    if not isinstance(evidence.get("generated_at"), str):
        raise ValueError("Evidence generation timestamp required")
    rejected = False
    try:
        if not isinstance(content, str) or len(content) > 32000:
            raise ValueError("Invalid model draft")
        draft = ModelDraft.model_validate_json(content)
        verify_claims(draft, evidence)
    except (ValidationError, ValueError, TypeError):
        rejected = True
        draft = ModelDraft(claims=[Claim(**c) for c in evidence_claims(evidence)[:120]], suggestions=[])
    observations = []
    for claim in draft.claims:
        fact = evidence["facts"][claim.fact_index]
        ids = fact.get("evidence_ids", [])
        observations.append(
            VerifiedObservation(
                **claim.model_dump(),
                target=str(fact.get("target", "")),
                vantage=str(fact.get("vantage", "")),
                mode=str(fact.get("mode", "")),
                measurement_kind=str(fact.get("measurement_kind", "first_hop")),
                latest=fact.get("latest"),
                evidence_ids=ids[:10],
                evidence_id_count=fact.get("evidence_id_count", len(ids)),
            )
        )
    limitations = [
        "Synthetic observations describe this snapshot only, not all traffic or application availability.",
        "First-hop redirects do not verify their final destination. Regions do not represent countries.",
        "Missing values are unknown. No root cause, BGP, packet loss or backend-only latency is established.",
        "Observed confidence means exact snapshot matching, not statistical or causal confidence.",
    ]
    if language == "es":
        limitations = [
            "Las observaciones sintéticas describen esta instantánea, no todo el tráfico ni la disponibilidad de la aplicación.",
            "Una redirección de primer salto no verifica el destino final. Una región no representa un país.",
            "Los valores ausentes son desconocidos. No se establece causa raíz, BGP, pérdida de paquetes ni latencia exclusiva del backend.",
            "La confianza observada indica coincidencia exacta con la instantánea, no confianza estadística ni causal.",
        ]
    if evidence.get("truncated_possible"):
        limitations.append(
            "La consulta puede estar truncada; la cobertura es incompleta."
            if language == "es"
            else "The query may be truncated; coverage of the requested window is incomplete."
        )
    if not observations:
        limitations.append(
            "Evidencia agregada insuficiente; sin conclusiones numéricas."
            if language == "es"
            else "Insufficient eligible aggregate evidence; no numeric conclusions."
        )
    suggestions = {
        "compare_vantages": "Compare additional authorized observation points; a vantage effect is unproven.",
        "inspect_dns_tcp_tls": "Inspect DNS/TCP/TLS measurements; a network phase contribution is unproven.",
        "inspect_application_traces": "Inspect application traces; an application contribution is unproven.",
    }
    if language == "es":
        suggestions = {
            "compare_vantages": "Comparar puntos autorizados adicionales; el efecto del punto de observación no está demostrado.",
            "inspect_dns_tcp_tls": "Inspeccionar mediciones DNS/TCP/TLS; la contribución de una fase de red no está demostrada.",
            "inspect_application_traces": "Inspeccionar trazas de aplicación; la contribución de la aplicación no está demostrada.",
        }
    report = VerifiedReport(
        language=language,
        query_id=evidence["query_id"],
        generated_at=evidence["generated_at"],
        window_start=evidence.get("window_start"),
        window_end=evidence.get("window_end"),
        observations=observations,
        hypotheses=[suggestions[s] for s in dict.fromkeys(draft.suggestions)],
        limitations=limitations,
        coverage=Coverage(
            scope=evidence.get("scope", "Server-owned Athena snapshot only"),
            sample_count=sum(f.get("samples", 0) for f in evidence.get("facts", [])),
            fact_count=len(evidence.get("facts", [])),
            eligible_observation_count=len(evidence_claims(evidence)),
            published_observation_count=len(observations),
            truncated_possible=bool(evidence.get("truncated_possible", False)),
            model_item_count=len(evidence.get("items", [])),
        ),
        verification=Verification(
            status="fallback" if rejected else "verified", rejected_model_reports=1 if rejected else 0
        ),
    )
    return report


def render_report(report):
    """Serialize untrusted labels as data; no model-written prose reaches the UI."""
    intro = "Observaciones verificadas" if report.language == "es" else "Verified observations"
    lines = [f"{intro} — query_id: {report.query_id}; {report.generated_at}"]
    for observation in report.observations:
        label = json.dumps(
            dict(
                target=observation.target,
                vantage=observation.vantage,
                mode=observation.mode,
                measurement_kind=observation.measurement_kind,
            ),
            ensure_ascii=True,
        )
        lines.append(f"{label}: {observation.metric}={observation.value}; observed_at={observation.latest}")
    if not report.observations:
        lines.append("Sin evidencia suficiente." if report.language == "es" else "Insufficient evidence.")
    lines.extend(report.hypotheses)
    lines.extend(report.limitations)
    return "\n".join(lines)
