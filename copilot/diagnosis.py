from datetime import datetime, timezone
from statistics import median
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class State(TypedDict, total=False):
    rows: list
    report: dict


def assess(state):
    rows = state["rows"]
    facts = []
    for target, vantage, mode, measurement_kind in sorted(
        {(r["target"], r["vantage"], r["mode"], r.get("measurement_kind") or "first_hop") for r in rows}
    ):
        group = [
            r
            for r in rows
            if (r["target"], r["vantage"], r["mode"], r.get("measurement_kind") or "first_hop")
            == (target, vantage, mode, measurement_kind)
        ]
        durations = [r["total_ms"] for r in group if r.get("total_ms") is not None]
        complete_durations = [r["end_to_end_ms"] for r in group if r.get("end_to_end_ms") is not None]
        newest = max(r["observed_at"] for r in group)
        age = max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(newest)).total_seconds())
        facts.append(
            dict(
                target=target,
                vantage=vantage,
                mode=mode,
                measurement_kind=measurement_kind,
                samples=len(group),
                failed=sum(r["status"] != "ok" for r in group),
                median_total_ms=median(durations) if durations else None,
                median_end_to_end_ms=median(complete_durations) if complete_durations else None,
                end_to_end_samples=len(complete_durations),
                latest=newest,
                stale=age > 900,
                evidence_ids=[r["id"] for r in group],
            )
        )
    return {
        "report": dict(
            mode="deterministic_langgraph_no_llm",
            facts=facts,
            conclusion="Insufficient evidence for root cause attribution.",
            limitations=[
                "One observation point does not represent a country.",
                "median_total_ms is legacy curl transfer time, excluding the separate DNS lookup.",
                "median_end_to_end_ms includes DNS and process overhead; missing historical values are not reconstructed.",
                "Post-TLS TTFB includes network and server time; it is not backend-only latency.",
                "No BGP causal attribution, jitter, packet loss or user-experience claim from HTTP alone.",
                "Replay and live samples are grouped separately; rows are a bounded recent window.",
            ],
            next_steps=[
                "Compare additional authorized vantages and application traces.",
                "Inspect DNS/TCP/TLS phases before attributing delay to the backend.",
            ],
        )
    }


def build_graph():
    graph = StateGraph(State)
    graph.add_node("evidence_assessment", assess)
    graph.add_edge(START, "evidence_assessment")
    graph.add_edge("evidence_assessment", END)
    return graph.compile()


def diagnose(rows):
    return build_graph().invoke({"rows": rows})["report"]
