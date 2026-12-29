"""
Check that the credentials in .env (or the environment) actually work.

    python scripts/check_keys.py            # GitHub token, the configured LLM, MongoDB
    python scripts/check_keys.py --all-llms # every LLM provider that has a key set

Each check makes one tiny real call (a 5-token LLM reply, one GitHub API read, one
MongoDB ping) and prints PASS, FAIL or SKIP. Key values are never printed.
Exit code is 1 if any check fails.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402

_TIMEOUT = 30.0
_PROMPT = "Reply with the single word OK."


def _short(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= 200 else text[:200] + "..."


async def check_claude(s) -> str:
    import anthropic

    client = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key, timeout=_TIMEOUT, max_retries=0)
    msg = await client.messages.create(
        model=s.claude_model, max_tokens=5, messages=[{"role": "user", "content": _PROMPT}]
    )
    return f"model={s.claude_model} replied {msg.content[0].text.strip()!r}"


async def _check_openai_compatible(api_key: str, model: str, base_url: str | None = None) -> str:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=_TIMEOUT, max_retries=0)
    resp = await client.chat.completions.create(
        model=model, max_tokens=5, messages=[{"role": "user", "content": _PROMPT}]
    )
    return f"model={model} replied {(resp.choices[0].message.content or '').strip()!r}"


async def check_openai(s) -> str:
    return await _check_openai_compatible(s.openai_api_key, s.openai_model)


async def check_nvidia(s) -> str:
    return await _check_openai_compatible(s.nvidia_api_key, s.nvidia_model, s.nvidia_base_url)


async def check_github(s) -> str:
    from github import Auth, Github

    gh = Github(auth=Auth.Token(s.github_token), timeout=int(_TIMEOUT))
    user = await asyncio.to_thread(lambda: gh.get_user().login)
    remaining, limit = gh.rate_limiting  # filled in from the headers of the call above
    return f"authenticated as {user}, {remaining}/{limit} API calls left this hour"


async def check_mongodb(s) -> str:
    from motor.motor_asyncio import AsyncIOMotorClient

    client = AsyncIOMotorClient(s.mongodb_uri, serverSelectionTimeoutMS=5000)
    try:
        await client.admin.command("ping")
        return f"ping ok, database={s.mongodb_db_name}"
    finally:
        client.close()


LLM_CHECKS = {
    "claude": ("anthropic_api_key", check_claude),
    "openai": ("openai_api_key", check_openai),
    "nvidia": ("nvidia_api_key", check_nvidia),
}


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all-llms", action="store_true", help="check every provider with a key, not just LLM_PROVIDER")
    args = parser.parse_args()
    s = get_settings()

    # (label, setting holding the credential, check, whether a missing value is a failure)
    checks: list[tuple[str, str, object, bool]] = []
    providers = LLM_CHECKS if args.all_llms else {s.llm_provider: LLM_CHECKS[s.llm_provider]}
    for name, (key_field, fn) in providers.items():
        active = name == s.llm_provider
        checks.append((f"LLM {name}" + (" (LLM_PROVIDER)" if active else ""), key_field, fn, active))
    checks.append(("GitHub token", "github_token", check_github, True))
    checks.append(("MongoDB", "mongodb_uri", check_mongodb, True))

    failed = 0
    for label, key_field, fn, required in checks:
        value = getattr(s, key_field)
        if not value or "your_" in value:  # empty, or still the .env.example placeholder
            print(f"{'FAIL' if required else 'SKIP'}  {label:<26} {key_field.upper()} is not set")
            failed += required
            continue
        try:
            print(f"PASS  {label:<26} {await asyncio.wait_for(fn(s), _TIMEOUT + 5)}")
        except Exception as exc:  # report every failure the same way
            failed += 1
            print(f"FAIL  {label:<26} {_short(exc)}")

    print(f"\nAPI_AUTH_TOKEN {'set' if s.api_auth_token else 'NOT set (manual /review routes will reject every call)'}")
    print(f"GITHUB_WEBHOOK_SECRET {'set' if s.github_webhook_secret else 'NOT set (every webhook will be rejected)'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
