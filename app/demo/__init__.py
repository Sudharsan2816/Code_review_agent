"""
Offline demo of the review agent.

Runs the real LangGraph pipeline (fetch -> LLM -> parse -> ground -> persist -> post/hold)
with local stand-ins for the three external systems, so the agent can be shown
with no GitHub token, no LLM key and no MongoDB:

* ``LocalDiffGitHub``  serves a pull request from a local ``.diff`` file and records
  "posted" comments in memory instead of calling GitHub.
* ``ScriptedLLM``      returns a fixed, realistic model answer for the bundled sample
  diff. It deliberately includes two hallucinated findings so the grounding step can be
  seen dropping them. Pass ``live_llm=True`` to use the configured real provider.
* ``InMemoryDB``       implements the same methods as ``DatabaseService`` with a dict.

Only the edges of the system are replaced; the graph, prompt, grounding, verdict logic
and markdown rendering are the production code.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.services.github_service import PRDiff
from app.services.llm.base import BaseLLMClient

SAMPLE_DIFF_PATH = Path(__file__).with_name("sample_pr.diff")
DEMO_REPO = "demo/shop-api"
DEMO_PR_NUMBER = 1


def _files_from_diff(diff_text: str) -> list[dict]:
    """Summarise a unified diff the way GitHubService does for a real PR."""
    files: list[dict] = []
    current: dict | None = None
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            current = {"filename": line[6:], "status": "modified", "additions": 0, "deletions": 0}
            files.append(current)
        elif current and line.startswith("+") and not line.startswith("+++"):
            current["additions"] += 1
        elif current and line.startswith("-") and not line.startswith("---"):
            current["deletions"] += 1
    for f in files:
        f["changes"] = f["additions"] + f["deletions"]
    return files


class LocalDiffGitHub:
    """GitHubService stand-in: reads a local diff, keeps posted comments in memory."""

    def __init__(self, diff_path: Path = SAMPLE_DIFF_PATH, title: str | None = None) -> None:
        self._diff_path = Path(diff_path)
        self._title = title or "Add orders lookup, totals and payment charge"
        self.posted_comments: list[dict] = []

    def fetch_pr_diff(self, repo_name: str, pr_number: int) -> PRDiff:
        diff_text = self._diff_path.read_text(encoding="utf-8")
        return PRDiff(
            repo=repo_name,
            pr_number=pr_number,
            pr_title=self._title,
            pr_url=f"https://github.com/{repo_name}/pull/{pr_number}",
            author="demo-dev",
            base_branch="main",
            head_branch="feature/orders",
            files_changed=_files_from_diff(diff_text),
            diff_text=diff_text,
        )

    def post_review_comment(self, repo_name: str, pr_number: int, body: str) -> str:
        url = f"https://github.com/{repo_name}/pull/{pr_number}#demo-comment-{len(self.posted_comments) + 1}"
        self.posted_comments.append({"repo": repo_name, "pr_number": pr_number, "body": body, "url": url})
        return url


# A realistic model answer for sample_pr.diff. The last security item and the README
# "debug" claim are hallucinations: they cite code that is not in the diff, and the
# grounding step (app/services/review_grounding.py) must drop both.
SCRIPTED_REVIEW = {
    "bugs": [
        {
            "file": "app/orders.py",
            "line": 23,
            "evidence": "totals.append(row[0])",
            "description": "fetchone() returns None for an unknown order id, so row[0] raises TypeError.",
            "severity": "medium",
        },
        {
            "file": "app/orders.py",
            "line": 29,
            "evidence": 'resp = requests.post("https://payments.example.com/charge"',
            "description": "HTTP call to the payment provider has no timeout and can hang the worker.",
            "severity": "medium",
        },
    ],
    "security": [
        {
            "file": "app/orders.py",
            "line": 14,
            "evidence": "query = f\"SELECT * FROM orders WHERE customer = '{customer_name}'\"",
            "description": "SQL injection: user input is interpolated directly into the SQL string.",
            "severity": "critical",
        },
        {
            "file": "app/orders.py",
            "line": 5,
            "evidence": 'PAYMENT_API_KEY = "pay_live_DEMO_FAKE_KEY_0000"',
            "description": "Live payment API key is hard-coded and will be committed to git history.",
            "severity": "high",
        },
        {
            "file": "app/routes.py",
            "line": 12,
            "evidence": "@app.route('/admin', methods=['GET', 'POST'])",
            "description": "Admin route has no authentication check.",
            "severity": "high",
        },
    ],
    "performance": [
        {
            "file": "app/orders.py",
            "line": 22,
            "evidence": 'row = conn.execute("SELECT total FROM orders WHERE id = ?", (order_id,)).fetchone()',
            "description": "N+1 queries: one round-trip per order id; use a single WHERE id IN (...) query.",
            "severity": "medium",
        }
    ],
    "code_quality": [
        {
            "file": "app/orders.py",
            "line": 31,
            "evidence": "except:  # ignore payment errors",
            "description": "Bare except swallows every error, including KeyboardInterrupt, and hides payment failures.",
            "severity": "medium",
        },
        {
            "file": "README.md",
            "line": 6,
            "evidence": "Run pip install -r requirments.txt and then start the server.",
            "description": "Typo in setup instruction: requirments.txt should be requirements.txt.",
            "severity": "low",
        },
        {
            "file": "README.md",
            "line": 6,
            "evidence": "and then start the server.",
            "description": "Server is started with debug=True, exposing an interactive debugger in production.",
            "severity": "high",
        },
    ],
    "suggested_fixes": [
        {
            "file": "app/orders.py",
            "issue": "SQL injection in find_orders",
            "original": "query = f\"SELECT * FROM orders WHERE customer = '{customer_name}'\"",
            "improved": 'return conn.execute("SELECT * FROM orders WHERE customer = ?", (customer_name,)).fetchall()',
            "explanation": "Parameterised queries let the driver escape input, so it can never change the SQL.",
        },
        {
            "file": "app/orders.py",
            "issue": "Hard-coded payment key",
            "original": 'PAYMENT_API_KEY = "pay_live_DEMO_FAKE_KEY_0000"',
            "improved": 'PAYMENT_API_KEY = os.environ["PAYMENT_API_KEY"]',
            "explanation": "Load secrets from the environment or a secret manager, and rotate the leaked key.",
        },
    ],
    "scores": {"quality": 5, "security": 2, "performance": 6},
    "final_verdict": "REQUEST_CHANGES",
    "summary": "Critical SQL injection and a leaked live key; several robustness issues.",
}


class ScriptedLLM(BaseLLMClient):
    """LLM stand-in that answers with SCRIPTED_REVIEW, fenced like a real model reply."""

    def __init__(self, review: dict | None = None) -> None:
        self._review = review or SCRIPTED_REVIEW
        self.prompts: list[str] = []

    async def generate_review(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return "Here is my review.\n```json\n" + json.dumps(self._review, indent=2) + "\n```"


class InMemoryDB:
    """DatabaseService stand-in backed by dicts (same method names and return shapes)."""

    def __init__(self) -> None:
        self.reviews: dict[str, dict] = {}
        self.claims: set[str] = set()

    async def claim_review(self, key: str) -> bool:
        if key in self.claims:
            return False
        self.claims.add(key)
        return True

    async def release_review_claim(self, key: str) -> None:
        self.claims.discard(key)

    async def save_review(self, review) -> str:
        review_id = uuid.uuid4().hex[:24]
        doc = review.model_dump(mode="json")
        doc["_id"] = review_id
        doc["created_at"] = datetime.now(timezone.utc).isoformat()
        self.reviews[review_id] = doc
        return review_id

    async def get_review(self, review_id: str) -> dict | None:
        doc = self.reviews.get(review_id)
        return dict(doc) if doc else None

    async def update_review_approval(self, review_id: str, approved_by: str, posted: bool) -> bool:
        doc = self.reviews.get(review_id)
        if not doc:
            return False
        doc.update(
            approved_by=approved_by,
            posted_to_github=posted,
            approved_at=datetime.now(timezone.utc).isoformat(),
        )
        return True

    async def list_reviews(self, repo: str | None = None, limit: int = 20, skip: int = 0) -> list[dict]:
        docs = [d for d in self.reviews.values() if not repo or d["repo"] == repo]
        docs.sort(key=lambda d: d["created_at"], reverse=True)
        return [dict(d) for d in docs[skip : skip + limit]]


def build_demo_service(live_llm: bool = False, diff_path: Path | None = None):
    """A ReviewService wired to the local stand-ins (optionally with the real LLM)."""
    from app.services.review_service import ReviewService

    llm = None if live_llm else ScriptedLLM()
    github = LocalDiffGitHub(diff_path) if diff_path else LocalDiffGitHub()
    return ReviewService(github=github, llm=llm, db=InMemoryDB())
