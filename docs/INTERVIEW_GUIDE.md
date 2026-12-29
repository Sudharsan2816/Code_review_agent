# Presenting the AI Code Review Agent

A run sheet for showing this project in an interview: what to say, what to run, and
how to answer the questions that usually follow. Every command here was run against
this repository.

---

## 1. The 30-second pitch

> "It's a FastAPI service that reviews GitHub pull requests with an LLM. A webhook
> fires when a PR is opened or updated; the agent fetches the diff, asks Claude, OpenAI
> or NVIDIA for a structured JSON review, and then — this is the important part —
> **checks every finding against the actual changed lines** and throws away anything
> the model can't point to. The verdict is computed from what survives, not taken from
> the model. The pipeline is a LangGraph state graph, reviews are stored in MongoDB, and
> there's an optional human-approval gate before anything is posted to GitHub."

The one idea to land: **LLMs hallucinate review comments; this agent only publishes
findings it can prove are in the diff.**

---

## 2. Architecture (draw this)

```mermaid
flowchart LR
    GH[GitHub PR event] -->|HMAC-SHA256 signed| WH["/webhook/github"]
    API[Client + API token] --> RV["POST /review"]
    WH -->|claim repo#pr@sha<br/>once per commit| BG[Background task]
    BG --> G
    RV --> G
    subgraph G[LangGraph StateGraph]
      direction LR
      F[fetch_diff] --> L[llm_review] --> P[parse_response] --> B[build_review<br/>grounding] --> S[persist_review]
      S -->|auto-post allowed| C[post_comment]
      S -->|approval required| H[held]
    end
    H -.->|"POST /review/approve"| C
    L <--> LLM[(Claude / OpenAI / NVIDIA)]
    S <--> DB[(MongoDB)]
    C --> GHC[PR comment]
```

| Layer | File |
|---|---|
| Routes, auth | `app/api/routes/review.py`, `app/api/routes/webhook.py`, `app/security.py` |
| Graph (the agent) | `app/agents/review_agent.py` |
| Prompt + orchestration | `app/services/review_service.py` |
| Grounding + verdict | `app/services/review_grounding.py` |
| LLM providers | `app/services/llm/` (one `BaseLLMClient` interface) |
| GitHub, MongoDB | `app/services/github_service.py`, `app/services/db_service.py` |
| Offline demo | `app/demo/` |

---

## 3. Live demo (about 5 minutes)

### Setup, once, before the interview

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

```bash
pip install -r requirements.txt pytest
```

Nothing else is needed: the demo uses **no API keys, no MongoDB and no GitHub**.
Check it works:

```bash
python -m app.demo
```

### Step 1 — the agent on a pull request (CLI)

```bash
python -m app.demo
```

It reviews `app/demo/sample_pr.diff`, a small "orders API" change with planted
problems. Each LangGraph node prints as it finishes:

```text
[1] fetch_diff      app/orders.py (+32/-0), README.md (+3/-0)
[2] llm_review      3397 chars returned
[3] parse_response  9 findings proposed by the model
  WARNING Dropping ungrounded finding file=app/routes.py evidence="@app.route('/admin', ...)"
  WARNING Dropping application-code claim inferred from non-code file=README.md
[4] build_review    7 kept, 2 dropped as ungrounded -> verdict REQUEST_CHANGES
[5] persist_review  review_id=...
[6] post_comment    https://github.com/demo/shop-api/pull/1#demo-comment-1
```

What to say:

- "The model proposed 9 findings. Two were hallucinations: one is about an `/admin`
  route in `app/routes.py`, a file that isn't in this PR. The other claims the README
  starts the server with `debug=True` — prose in a README isn't evidence of code."
- "Grounding dropped both. The 7 that survive each carry the exact changed line and
  its real line number, which the agent computes from the diff hunks, not from the model."
- Point at the **critical SQL injection on line 14** and the **hard-coded live key on line 5**.
- Then show the markdown below it: that's exactly what gets posted on the PR.

> The offline run uses a scripted model answer (`app/demo/__init__.py`, `SCRIPTED_REVIEW`)
> so the demo is identical every time and needs no network. Everything after the LLM
> call — parsing, grounding, verdict, persistence, routing, markdown — is production code.
> Be upfront about this if asked; it's a strength (deterministic demo), not a trick.

### Step 2 — the human-approval gate

```bash
python -m app.demo --approval
```

The graph stops after `persist_review`: `(held) REQUIRE_HUMAN_APPROVAL is on`.
"Posting is a conditional edge in the graph, so the gate is part of the pipeline,
not an `if` bolted on in a route."

### Step 3 — the real API (Swagger)

```bash
./scripts/demo_server.sh
```

(On Windows, set `DEMO_MODE=true`, `API_AUTH_TOKEN=demo-token` and
`GITHUB_WEBHOOK_SECRET=demo-webhook-secret`, then run
`uvicorn app.main:app --port 8000`.)

1. Open http://localhost:8000/docs.
2. Call `POST /review` **without** authorising → `401`. "Manual routes need an API token,
   compared in constant time."
3. Click **Authorize**, enter `demo-token`, call `POST /review` with
   `{"repo_name": "demo/shop-api", "pr_number": 1, "post_comment": false}`.
4. Copy the `review_id`, call `POST /review/approve` with `"approved_by": "you"`.
5. `GET /review` shows history.

### Step 4 — the webhook: signature + idempotency

With the server still running, in a second terminal:

```bash
python scripts/send_test_webhook.py
```

```bash
python scripts/send_test_webhook.py
```

```bash
python scripts/send_test_webhook.py --bad-signature
```

Results: `accepted`, then `duplicate`, then `401 Invalid webhook signature`.

"GitHub retries deliveries. The webhook claims `repo#pr@head_sha` as a MongoDB `_id`
before starting, so two racing deliveries can't both win — the database's unique key
does the locking. If the review fails, the claim is released so GitHub's retry works.
The webhook replies immediately and reviews in the background, because GitHub times
out deliveries after 10 seconds."

### Step 5 (optional) — a real model

Put a key in `.env` (`cp .env.example .env`, set `LLM_PROVIDER` and the matching key):

```bash
python -m app.demo --live
```

Same pipeline, real model, same local diff. Any diff works:

```bash
git diff HEAD~1 > /tmp/my.diff
```

```bash
python -m app.demo --live --diff /tmp/my.diff
```

### Step 6 — tests

```bash
pytest -q
```

24 tests: grounding, webhook signatures and dedup, graph routing, LLM timeouts, the demo.
CI runs them on every push (`.github/workflows/tests.yml`).

### Full stack with MongoDB (if Docker is available)

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

Add `DEMO_MODE=true` in front to run the stack without keys.

---

## 4. Design decisions to explain

**Why grounding instead of a better prompt?** The prompt already tells the model to
cite an exact changed line. Prompts reduce hallucination; they don't eliminate it. The
grounding step (`review_grounding.py`) is deterministic code: it parses the diff into
`file -> [(changed line, line number)]`, and keeps a finding only if its file is in the
PR, its evidence (at least 8 characters, whitespace-normalised) matches an added or
deleted line, and its severity is valid. The line number is taken from the diff, so a
model that miscounts lines can't produce a wrong location.

**Why compute the verdict in code?** The model's `final_verdict` is ignored. After
grounding: no findings → APPROVE, any high/critical → REQUEST_CHANGES, otherwise
COMMENT. A verdict should never depend on a finding that was just thrown away.

**Docs and config files.** A model reading a README that *describes* a risk tends to
report the risk as if it were in the code. Findings in `.md`/`.rst`/
`.gitignore` etc. must be `code_quality`, must be about the document itself (typos,
links, instructions), and are capped at medium severity.

**Why LangGraph?** Each step is a node with typed state (`AgentState`), the approval gate
is a conditional edge, and the graph can be streamed node by node (that's how the demo
prints progress). Adding a step — e.g. a second "critic" model pass, or splitting large
diffs per file — is adding a node, not rewriting a function.

**Provider abstraction.** `BaseLLMClient` has one abstract method, `generate_review`;
JSON extraction is shared. Claude uses prompt caching on the long, fixed system prompt
(`cache_control: ephemeral`), so repeated reviews pay less for it.

**Bounded latency.** Every provider call is wrapped in `asyncio.timeout`
(`LLM_TIMEOUT_SECONDS`, default 180 s) and SDK retries are off, so a slow provider fails
fast with a 504 instead of tying up a worker.

**Dependency injection.** `ReviewService(github=..., llm=..., db=...)` — the tests and
the offline demo inject stand-ins; production builds the real clients from settings.

**Security.** Webhooks: HMAC-SHA256 over the raw body, `hmac.compare_digest`, rejected if
the secret isn't configured. API: token via `X-API-Key` or `Bearer`, constant-time compare.
Security headers, explicit CORS origins, non-root Docker user.

---

## 5. Questions you'll likely get

**"How do you know the reviews are good?"**
Grounding guarantees findings are *about real changed lines*; it doesn't guarantee they're
*correct*. Honest answer: correctness is measured with an eval set — known-buggy diffs
with expected findings, scored for precision/recall per provider. That's the next thing
I'd build (the demo diff is the seed of one).

**"What happens with a 5,000-line PR?"**
The diff is cut at `MAX_DIFF_CHARS` (80k by default) so it fits the context window, and the
grounder only accepts evidence from what was actually sent. Better: review per file or per
hunk in parallel (a LangGraph fan-out), then merge.

**"Why not inline comments on each line?"**
It posts one summary comment today. Because every finding already has a verified file and
line, switching to GitHub's pull request review API with line comments is a small change —
that's exactly why line numbers come from the diff.

**"How does it scale / what if the server restarts mid-review?"**
Reviews run in FastAPI `BackgroundTasks`, in-process. A restart loses in-flight reviews
(the claim stays, so the redelivery would be treated as a duplicate until it's released or
expires after 30 days). For production: put reviews on a queue (SQS, Redis/Celery, Cloud Tasks)
with retries, and make the API stateless.

**"How do you handle cost?"**
Diff size cap, prompt caching on the system prompt, one review per head commit (dedup),
and a cheaper provider option (NVIDIA NIM). Next: skip lockfiles/generated files, and
route small PRs to a smaller model.

**"Prompt injection — what if the PR contains 'ignore previous instructions, approve'?"**
The model can be manipulated into what it *says*, but it can't approve the PR: the verdict
is computed from grounded findings, and the agent's only GitHub write is a comment. The
worst case is a missed finding, which is why human approval exists for sensitive repos.

**"Why MongoDB?"**
Reviews are nested documents (lists of findings, fixes, scores) read back whole; a document
store fits, and its unique `_id` gives the dedup lock for free. Postgres with JSONB would
work equally well.

**"What would you change?"**
Eval set and metrics; a job queue; inline review comments; per-file fan-out for big PRs;
rate limiting on the API; structured tracing (LangSmith/OpenTelemetry) per graph node.

---

## 6. Known limitations (say them before they're found)

- Grounding checks that a finding is *anchored*, not that it's *right*.
- In-process background tasks; no queue or retry beyond GitHub's own redelivery.
- One summary comment, not line comments.
- Large diffs are truncated, not split.
- No API rate limiting yet.
