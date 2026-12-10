"""Core Model2Text research components used by the recommendation service.

Implementations live in this package. Thin modules at the repository root
remain as compatibility shims for the original command-line scripts.
"""

__all__ = [
    "config",
    "metrics",
    "narrative_generator",
    "pipeline",
    "query_rewriter",
    "reranker",
    "retriever",
]
