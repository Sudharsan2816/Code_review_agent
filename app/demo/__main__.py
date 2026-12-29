"""
Run the review agent end to end from the command line.

    python -m app.demo                      # offline: sample diff, scripted LLM, in-memory DB
    python -m app.demo --live               # same, but the real LLM from .env reviews the diff
    python -m app.demo --diff my_change.diff --live
    python -m app.demo --approval           # show the human-approval gate holding the comment

Every node of the LangGraph pipeline is printed as it finishes.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from loguru import logger

from app.demo import DEMO_PR_NUMBER, DEMO_REPO, build_demo_service
from app.utils.markdown import review_to_markdown

_RULE = "-" * 72
_CATEGORIES = ("bugs", "security", "performance", "code_quality")


def _count_raw(parsed: dict) -> int:
    return sum(len(parsed.get(c) or []) for c in _CATEGORIES)


async def _run(args: argparse.Namespace) -> int:
    service = build_demo_service(live_llm=args.live, diff_path=args.diff)
    if args.approval:
        service._settings = service._settings.model_copy(update={"require_human_approval": True})

    from app.agents.review_agent import build_review_graph

    graph = build_review_graph(service)
    provider = service._settings.llm_provider if args.live else "scripted (offline)"
    print(_RULE)
    print(f"AI Code Review Agent demo | repo={DEMO_REPO} pr=#{DEMO_PR_NUMBER} | llm={provider}")
    if args.diff and not args.live:
        print("note: the scripted answer is written for the sample PR, so on another diff")
        print("      grounding drops its findings. Add --live to review this diff with a real model.")
    print(_RULE)

    state: dict = {}
    step = 0
    async for update in graph.astream(
        {"repo": DEMO_REPO, "pr_number": DEMO_PR_NUMBER, "post_comment": True, "logs": []},
        stream_mode="updates",
    ):
        for node, delta in update.items():
            step += 1
            state.update({k: v for k, v in delta.items() if k != "logs"})
            detail = ""
            if node == "fetch_diff":
                files = state["pr_diff"].files_changed
                detail = ", ".join(f"{f['filename']} (+{f['additions']}/-{f['deletions']})" for f in files)
            elif node == "llm_review":
                detail = f"{len(state['raw_llm_response'])} chars returned"
            elif node == "parse_response":
                detail = f"{_count_raw(state['parsed_data'])} findings proposed by the model"
            elif node == "build_review":
                review = state["review"]
                kept = sum(len(getattr(review, c)) for c in _CATEGORIES)
                dropped = _count_raw(state["parsed_data"]) - kept
                detail = f"{kept} kept, {dropped} dropped as ungrounded -> verdict {review.final_verdict.value}"
            elif node == "persist_review":
                detail = f"review_id={state['review_id']}"
            elif node == "post_comment":
                detail = service._github.posted_comments[-1]["url"]
            print(f"[{step}] {node:<15} {detail}")

    review = state["review"]
    if "post_comment" not in update:
        print(f"[{step + 1}] {'(held)':<15} REQUIRE_HUMAN_APPROVAL is on: comment not posted, waiting for POST /review/approve")

    print(_RULE)
    print(
        f"Verdict: {review.final_verdict.value} | scores quality={review.scores.quality} "
        f"security={review.scores.security} performance={review.scores.performance}"
    )
    print(_RULE)
    print(review_to_markdown(review))

    if args.out:
        Path(args.out).write_text(review_to_markdown(review), encoding="utf-8")
        print(f"Markdown comment written to {args.out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the code review agent on a local diff.")
    parser.add_argument("--live", action="store_true", help="use the real LLM provider configured in .env")
    parser.add_argument("--diff", type=Path, help="path to a unified diff (default: bundled sample PR)")
    parser.add_argument("--approval", action="store_true", help="turn on the human-approval gate")
    parser.add_argument("--out", help="also write the PR comment markdown to this file")
    parser.add_argument("--verbose", action="store_true", help="show every log line")
    args = parser.parse_args()

    # Keep the console readable: warnings show grounding drops ("Dropping ungrounded finding").
    logger.remove()
    logger.add(sys.stderr, level="DEBUG" if args.verbose else "WARNING", format="  <yellow>{level}</yellow> {message}")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
