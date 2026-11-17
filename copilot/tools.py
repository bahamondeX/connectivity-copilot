"""Local read-only LangChain tool; never accepts SQL or target URLs."""

from langchain_core.tools import tool

from .diagnosis import diagnose
from .store import Store


def evidence_tool(store: Store):
    @tool
    def connectivity_evidence(limit: int = 100) -> dict:
        """Return bounded connectivity measurements and explicit attribution limits."""
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be 1..500")
        return diagnose(store.rows(limit))

    return connectivity_evidence
