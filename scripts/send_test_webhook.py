"""
Send a signed GitHub ``pull_request`` webhook to a running agent.

Shows the webhook path end to end: HMAC-SHA256 signature check, the trigger-action
filter and the once-per-head-commit dedup. Run it twice with the same --sha to see
the second delivery answered as a duplicate.

    python scripts/send_test_webhook.py                        # signed, accepted
    python scripts/send_test_webhook.py                        # same sha -> duplicate
    python scripts/send_test_webhook.py --sha 2222222          # new commit -> accepted
    python scripts/send_test_webhook.py --bad-signature        # rejected with 401

Uses only the standard library. The secret defaults to GITHUB_WEBHOOK_SECRET.
"""

import argparse
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request


def build_payload(repo: str, pr_number: int, sha: str, action: str) -> dict:
    owner, name = repo.split("/", 1)
    user = {"login": "demo-dev", "id": 1}
    return {
        "action": action,
        "number": pr_number,
        "pull_request": {
            "number": pr_number,
            "title": "Add orders lookup, totals and payment charge",
            "html_url": f"https://github.com/{repo}/pull/{pr_number}",
            "state": "open",
            "user": user,
            "head": {"sha": sha, "ref": "feature/orders"},
            "base": {"ref": "main"},
        },
        "repository": {"id": 1, "name": name, "full_name": repo, "html_url": f"https://github.com/{repo}"},
        "sender": user,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8000/webhook/github")
    parser.add_argument("--secret", default=os.environ.get("GITHUB_WEBHOOK_SECRET", "demo-webhook-secret"))
    parser.add_argument("--repo", default="demo/shop-api")
    parser.add_argument("--pr", type=int, default=1)
    parser.add_argument("--sha", default="1111111111111111111111111111111111111111")
    parser.add_argument("--action", default="opened")
    parser.add_argument("--bad-signature", action="store_true", help="sign with the wrong secret")
    args = parser.parse_args()

    body = json.dumps(build_payload(args.repo, args.pr, args.sha, args.action)).encode()
    secret = "wrong-secret" if args.bad_signature else args.secret
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    request = urllib.request.Request(
        args.url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": signature,
        },
    )
    try:
        with urllib.request.urlopen(request) as response:
            print(response.status, response.read().decode())
    except urllib.error.HTTPError as exc:
        print(exc.code, exc.read().decode())


if __name__ == "__main__":
    main()
