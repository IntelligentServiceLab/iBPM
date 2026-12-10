import hashlib
import json
import logging
import os

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langchain_openai import ChatOpenAI

from .config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, LLM_MODEL_NAME, TEMPERATURE

_CACHE_PATH = os.path.join(os.path.dirname(__file__), "cache", "query_rewrite_cache.json")
LOGGER = logging.getLogger(__name__)


def _load_cache():
    if os.path.exists(_CACHE_PATH):
        try:
            with open(_CACHE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            LOGGER.warning("Ignoring unreadable query-rewrite cache %s: %s", _CACHE_PATH, exc)
    return {}


def _save_cache(cache: dict):
    os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
    with open(_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def _cache_key(user_query: str, model: str) -> str:
    raw = f"{model}||{user_query.strip()}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


class QueryRewriter:

    def __init__(self, persist_cache=True):
        print("Initializing Query Rewriter...")
        self.persist_cache = persist_cache
        self._cache = _load_cache() if persist_cache else {}
        print(f"  [OK] Query rewrite cache loaded ({len(self._cache)} entries) from {_CACHE_PATH}")
        self.llm = ChatOpenAI(
            model=LLM_MODEL_NAME,
            temperature=TEMPERATURE,
            api_key=DEEPSEEK_API_KEY,
            base_url=DEEPSEEK_BASE_URL
        )
        self.prompt = self._build_rewrite_prompt()
        self.chain = self.prompt | self.llm | StrOutputParser()

    def _build_rewrite_prompt(self):
        template = """You are a process description paraphraser. Your task is to rewrite a process description into a clean, standardized version using the EXACT same style as our database.

### DATABASE STYLE RULES:
1. **Opening**: ALWAYS start with a variation of "The following text/description is about the " followed by what it begins with.
2. **Ending**: ALWAYS end with "The process is now complete." or "The process is now completed."
3. **NO BPMN Jargon**: NEVER use "inclusive gateway", "exclusive gateway", "parallel gateway", "converge", "synchronize", "workflow", "concurrent execution".
4. **Parallel tasks**: say "should be done in parallel" or "the process is split into N parallel branches: X and Y"
5. **One-or-more paths**: say "one or more of the following paths should be executed: X, Y"
6. **Either-or choice**: say "if X, then Y should be done, otherwise Z"
7. **After parallel/join**: say "Once all pre-tasks are executed, then ..." or "After all the pre-tasks have been completed, ..."
8. **Transitions**: Use "Once ...", "After ...", "When ... is completed, ...", "Then ...", "Afterwards, ..."
9. **Tone**: Conversational, as if explaining to a colleague. Use "you" occasionally.
10. **Domain** :accounts_receivable_process, budget_preparation_process, churn_rate_prevention_process, client_onboarding_process_for_a_marketing_agency, content_promotion_process, customer_support_process_for_the_ticket_management, final_grades_submission_process, loan_application_process, process_for_optimizing_a_process, purchase_order_workflow and so on.

### STYLE EXAMPLES FROM DATABASE:

Example 1: "The text below is about the loan application process that begins when you provide the previous loan statement to the lender. The next tasks should be completion of the loan application by borrower and receipt of the application by credit department, which should be done in parallel. Once all pre-tasks are executed, then giving the written notice to applicant should be done. Once the written notice is given to the applicant, the underwriting process has to start. After the underwriting process is initiated, one or more of the following paths should be executed: changing the interest rate and approving the loan application. Afterwards, receiving the loans fund needs to be done. The process is now complete."

Example 2: "The text below is about the receivable process that starts with recording the buyer's details.Once the buyer's details are entered, one or more of the following paths should be executed : approval for post credit check review, sending a credit application form to the buyer.Once a credit application form is sent to the buyer, the buyer should be sent your terms of sale.After that, the process is split into two parallel branches : checking customer payment terms and sending the invoice in your accounting software.After all pre-tasks are executed, one or more of the following paths should be executed: digitally recording your activity, establishing monthly contact with your client, making a second physical copy.One or more of the following paths should be executed : recording the sales on the credit of services, recording the sales on credit of goods.The process is now complete."

Example 3: "The following description is about the final grades submission process that begins when you enter results in the canvas gradebook.Then it should be applied to individual individuals after entering results in the Canvas Gradebook.If you apply special grades to individuals, the next task should be reviewing course summary and reviewing grade summary, they should be done in parallel.Once all pre-tasks are executed, then one or more of the following paths should be executed : calculating the grades, and exporting the course summary.When recalculating the grades is completed, you have to export the final grades.Afterwards, the next tasks should be the approval signatures by the course director and submitting results to the SSO. These should be done in parallel.The process is now complete."

### YOUR TASK:
Rewrite the user's query below into a clean paragraph that matches the database style above EXACTLY.
- Preserve ALL activities and flow logic from the original query. Do NOT add or remove any tasks.
- Only change the phrasing/vocabulary to align with the database style.
- Output ONLY the rewritten paragraph, nothing else.

### User Query:
{user_query}

### Rewritten Query:
"""
        return PromptTemplate.from_template(template)

    def rewrite(self, user_query):
        key = _cache_key(user_query, LLM_MODEL_NAME)

        if key in self._cache:
            entry = self._cache[key]
            rewritten = entry["rewritten"]
            print("  [OK] [Cache HIT] Rewritten query loaded from cache.")
            if self.persist_cache:
                print(f"    -> {rewritten[:150]}...")
            return rewritten

        try:
            print(" [Cache MISS] Rewriting query via LLM for semantic alignment...")
            rewritten = self.chain.invoke({"user_query": user_query})
            rewritten = rewritten.strip()
            if self.persist_cache:
                print(f"  [OK] Rewritten query: {rewritten[:150]}...")

            self._cache[key] = {
                "original": user_query,
                "rewritten": rewritten,
                "model": LLM_MODEL_NAME,
            }
            if self.persist_cache:
                _save_cache(self._cache)
                print(f"  [OK] Rewrite result cached -> {_CACHE_PATH}")

            return rewritten
        except Exception as exc:  # noqa: BLE001 - remote provider failure boundary
            print(f"  [ERROR] Query rewrite failed: {exc!s}, using original query." if self.persist_cache else "Query rewrite unavailable; using original query.")
            return user_query

if __name__ == "__main__":
    query = "I need a process where you first record the buyer's details, then send them a credit application form. After that, you generate an invoice and then establish monthly contact with the client. Finally, you record the sales of goods on credit."
    qr = QueryRewriter()
    rewrite = qr.rewrite(query)
    print(rewrite)
