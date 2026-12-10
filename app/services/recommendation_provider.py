"""Replaceable recommendation providers for the FlowSeek assistant."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal, Protocol

from app.schemas import ProcessCapabilities, ProcessRecommendation
from app.services.recommender import RecommendationBackendError

TOKEN_RE = re.compile(r"[a-z0-9]+")
STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "business",
    "by",
    "for",
    "from",
    "in",
    "is",
    "it",
    "model",
    "of",
    "on",
    "or",
    "process",
    "the",
    "to",
    "with",
}


class RecommendationProvider(Protocol):
    """Common search boundary implemented by demo and future Model2Text providers."""

    provider_name: str

    def recommend(
        self, query: str, top_k: int = 1, rerank: bool = False
    ) -> list[ProcessRecommendation]: ...

    def classify(
        self, query: str, candidates: list[ProcessRecommendation] | None = None
    ) -> DeterministicRecommendationStatus: ...


DeterministicRecommendationStatus = Literal[
    "recommended", "low_match", "empty_candidates", "no_effective_candidate"
]


@dataclass(frozen=True)
class _MockRule:
    status: DeterministicRecommendationStatus
    process_id: str | None = None
    title: str | None = None


def _normalize_query(value: str) -> str:
    """Normalize only case, whitespace, and basic punctuation for fixed fixtures."""

    return " ".join(re.sub(r"[\u3001\uff0c\u3002\uff01\uff1f,.!?;:]+", " ", value.casefold()).split())


class DeterministicMockRecommendationProvider:
    """Fixed demo mapping used to exercise UI states without semantic scoring."""

    provider_name = "deterministic_mock"
    decision_source = "deterministic_mock"
    calibration_status = "uncalibrated"

    _rules: ClassVar[dict[str, _MockRule]] = {
        "accounts receivable invoicing": _MockRule(
            "recommended", "accounts_receivable_process_0.gv", "Accounts Receivable Process"
        ),
        "\u5e94\u6536\u8d26\u6b3e\u5f00\u7968": _MockRule(
            "recommended", "accounts_receivable_process_0.gv", "Accounts Receivable Process"
        ),
        "accounts receivable": _MockRule(
            "recommended", "accounts_receivable_process_0.gv", "Accounts Receivable Process"
        ),
        "\u5e94\u6536\u8d26\u6b3e": _MockRule(
            "recommended", "accounts_receivable_process_0.gv", "Accounts Receivable Process"
        ),
        "budget preparation": _MockRule(
            "recommended", "budget_preparation_process_0.gv", "Budget Preparation Process"
        ),
        "\u9884\u7b97\u7f16\u5236": _MockRule(
            "recommended", "budget_preparation_process_0.gv", "Budget Preparation Process"
        ),
        "send invoices and collect customer payments": _MockRule(
            "low_match", "accounts_receivable_process_0.gv", "Accounts Receivable Process"
        ),
        "plan approval for a lunar research expedition": _MockRule("no_effective_candidate"),
    }

    def __init__(self, dataset_dir: str, max_bytes: int = 2_000_000) -> None:
        self.dataset_dir = Path(dataset_dir)
        self.max_bytes = max_bytes

    def classify(
        self, query: str, candidates: list[ProcessRecommendation] | None = None
    ) -> DeterministicRecommendationStatus:
        del candidates
        return self._rules.get(_normalize_query(query), _MockRule("empty_candidates")).status

    def recommend(
        self, query: str, top_k: int = 1, rerank: bool = False
    ) -> list[ProcessRecommendation]:
        del rerank
        rule = self._rules.get(_normalize_query(query))
        if rule is None or rule.process_id is None or top_k < 1:
            return []
        from app.services.auth_context import principal
        if principal.get() is not None:
            from app.core.config import get_settings
            from app.services.baseline_catalog import catalog
            try:
                manifest, _ = catalog(get_settings())
            except (ValueError, OSError) as exc:
                raise RecommendationBackendError('Public examples are not admitted') from exc
            if rule.process_id not in {row['process_id'] for row in manifest['items']}:
                return []
        path = self.dataset_dir / rule.process_id
        if not path.is_file():
            raise RecommendationBackendError(f"Demo process is unavailable: {rule.process_id}")
        if path.stat().st_size > self.max_bytes:
            raise RecommendationBackendError(f"Demo process is too large: {rule.process_id}")
        return [
            ProcessRecommendation(
                process_id=rule.process_id,
                title=rule.title,
                rank=1,
                score=0.0,
                provider=self.provider_name,
                score_semantics="deterministic_fixture",
                notation="workflow_graph",
                notation_confidence=1.0,
                source_format="dot",
                capabilities=ProcessCapabilities(
                    preview=True, edit=False, export=["dot"], source_export=["dot"]
                ),
                detail_url=f"/v1/process-models/{rule.process_id}",
            )
        ]


def _tokens(value: str) -> set[str]:
    return {token for token in TOKEN_RE.findall(value.lower()) if token not in STOP_WORDS}


class DemoRepositoryProvider:
    """Deterministic lexical search over immutable repository DOT/GV sources."""

    provider_name = "demo_repository"

    def __init__(self, dataset_dir: str, max_bytes: int = 2_000_000) -> None:
        self.dataset_dir = Path(dataset_dir)
        self.max_bytes = max_bytes
        self._catalog: list[tuple[str, set[str], str | None]] | None = None

    def _load_catalog(self) -> list[tuple[str, set[str], str | None]]:
        if self._catalog is not None:
            return self._catalog
        if not self.dataset_dir.is_dir():
            raise RecommendationBackendError(
                f"Demo process repository does not exist: {self.dataset_dir}"
            )
        catalog: list[tuple[str, set[str], str | None]] = []
        for path in sorted(
            (item for item in self.dataset_dir.iterdir() if item.suffix.lower() in {".gv", ".dot"}),
            key=lambda item: item.name.lower(),
        ):
            if path.stat().st_size > self.max_bytes:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            terms = _tokens(path.stem.replace("_", " ")) | _tokens(content)
            description_match = re.search(
                r'fontsize\s*=\s*15\s+label\s*=\s*"(.*?)"', content, re.DOTALL | re.IGNORECASE
            )
            description = None
            if description_match:
                description = " ".join(description_match.group(1).replace(r"\n", " ").split())
            catalog.append((path.name, terms, description))
        self._catalog = catalog
        return catalog

    def recommend(
        self, query: str, top_k: int = 1, rerank: bool = False
    ) -> list[ProcessRecommendation]:
        """Return a stable lexical Top-1, or no result when no query term overlaps."""

        del rerank
        query_terms = _tokens(query)
        if not query_terms:
            return []
        ranked: list[tuple[float, str, str | None]] = []
        from app.services.auth_context import principal
        allowed = None
        if principal.get() is not None:
            from app.core.config import get_settings
            from app.services.baseline_catalog import catalog
            allowed = {row['process_id'] for row in catalog(get_settings())[0]['items']}
        for process_id, terms, description in self._load_catalog():
            if allowed is not None and process_id not in allowed:
                continue
            overlap = query_terms & terms
            if not overlap:
                continue
            score = len(overlap) / len(query_terms)
            ranked.append((score, process_id, description))
        ranked.sort(key=lambda item: (-item[0], item[1].lower()))
        return [
            ProcessRecommendation(
                process_id=process_id,
                rank=index,
                score=score,
                provider=self.provider_name,
                score_semantics="demo_lexical_rank",
                description=description,
                notation="workflow_graph",
                notation_confidence=1.0,
                source_format="dot",
                capabilities=ProcessCapabilities(
                    preview=True,
                    edit=False,
                    export=["dot"],
                    source_export=["dot"],
                ),
                detail_url=f"/v1/process-models/{process_id}",
            )
            for index, (score, process_id, description) in enumerate(ranked[: min(top_k, 1)], 1)
        ]
