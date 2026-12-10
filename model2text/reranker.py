import re

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langchain_openai import ChatOpenAI

from .config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, LLM_MODEL_NAME, TEMPERATURE_RERANK


class ProcessReranker:

    def __init__(self, *, strict=False):
        self.strict = strict
        print(f"Initializing Listwise Reranker with LLM: {LLM_MODEL_NAME}...")
        self.llm = ChatOpenAI(
            model=LLM_MODEL_NAME,
            temperature=TEMPERATURE_RERANK,
            api_key=DEEPSEEK_API_KEY,
            base_url=DEEPSEEK_BASE_URL,
            timeout=45,
            max_retries=0,
        )
        self.prompt = self._build_listwise_prompt()
        self.chain = self.prompt | self.llm | StrOutputParser()

    def _build_listwise_prompt(self):
        template = """You are an expert Business Process Model ranker. I will provide you with {num} business process descriptions, each indicated by a numerical identifier []. Your task is to rank them based on their relevance to the given query.

### Evaluation Dimensions:
1. **Activity Overlap**: How many key activities (tasks) mentioned in the query also appear in the candidate?
2. **Control Flow Similarity**: Do the control flow patterns match? (e.g., parallel vs sequential, exclusive vs inclusive gateways, loop structures)
3. **Process Structure Completeness**: Does the candidate cover the same overall structure and flow order as described in the query?

### Query:
{query}

### Candidate Processes:
{candidates}

### Instructions:
- Rank ALL {num} processes from MOST relevant to LEAST relevant to the query.
- Consider all three evaluation dimensions holistically.
- Output ONLY the ranking as a sequence of identifiers, separated by " > ".
- Example output format: [3] > [1] > [5] > [2] > [4]
- You MUST include ALL {num} identifiers in your ranking. Do not skip any.

### Ranking:
"""
        return PromptTemplate.from_template(template)

    def rerank(self, user_query, candidate_list):
        n = len(candidate_list)
        if n == 0:
            return []

        print(f"Listwise Reranking {n} candidates...")

        working_list = self._rank_window(user_query, list(candidate_list))

        results = []
        for rank, candidate in enumerate(working_list):
            result = dict(candidate)
            result.update(
                score=float(candidate.get("score", 0.0)),
                embedding_score=float(candidate.get("score", 0.0)),
                rerank_position=rank + 1,
                llm_audit_score=round(10.0 * (n - rank) / n, 2),
                reasoning=f"Listwise rank #{rank + 1}/{n}",
            )
            results.append(result)

        return results

    def _rank_window(self, query, candidates):
        n = len(candidates)

        candidate_lines = []
        for i, c in enumerate(candidates, 1):
            text = c["text"]
            if len(text) > 800:
                text = text[:800] + "..."
            candidate_lines.append(f"[{i}] {text}")
        candidates_text = "\n\n".join(candidate_lines)

        try:
            result_text = self.chain.invoke({
                "num": n,
                "query": query,
                "candidates": candidates_text,
            })

            print(f"  LLM output: {result_text.strip()[:120]}...")

            ranked_indices = self._parse_ranking(result_text, n)
            ranked_candidates = [candidates[i] for i in ranked_indices]

            print(f"  [OK] Window ({n} candidates) ranked successfully")
            return ranked_candidates

        except Exception as exc:  # noqa: BLE001 - remote provider failure boundary
            if self.strict:
                raise RuntimeError("DeepSeek reranking failed; retry manually.") from None
            print(f"  [ERROR] Listwise ranking failed: {exc}, keeping original order")
            return candidates

    def _parse_ranking(self, output_text, expected_count):
        if self.strict and not re.fullmatch(r'\s*\[\d+\](?:\s*>\s*\[\d+\])*\s*', output_text):
            raise ValueError("Invalid reranking format")
        numbers = re.findall(r'\[?(\d+)\]?', output_text)
        if self.strict and (
            len(numbers) != expected_count
            or {int(value) for value in numbers} != set(range(1, expected_count + 1))
        ):
            raise ValueError("Invalid reranking permutation")
        indices = []
        seen = set()

        for num_str in numbers:
            idx = int(num_str) - 1
            if 0 <= idx < expected_count and idx not in seen:
                indices.append(idx)
                seen.add(idx)

        if len(indices) < expected_count:
            if self.strict:
                raise ValueError("Incomplete reranking output")
            missing = [i for i in range(expected_count) if i not in seen]
            indices.extend(missing)
            if missing:
                print(f"  [WARN] LLM omitted {len(missing)} candidates, "
                      f"appended to tail: {[m+1 for m in missing]}")

        return indices[:expected_count]
