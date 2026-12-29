"""The offline demo runs the production graph and grounding on the bundled sample PR."""

import asyncio

from fastapi.testclient import TestClient

from app.demo import SCRIPTED_REVIEW, build_demo_service


def test_demo_review_keeps_grounded_findings_and_drops_hallucinations():
    service = build_demo_service()
    review, review_id = asyncio.run(
        service.run_review("demo/shop-api", 1, post_comment=False)
    )

    proposed = sum(len(SCRIPTED_REVIEW[c]) for c in ("bugs", "security", "performance", "code_quality"))
    kept = review.bugs + review.security + review.performance + review.code_quality
    assert proposed - len(kept) == 2  # the /admin route and the README "debug" claim

    files = {item.file for item in kept}
    assert "app/routes.py" not in files
    assert review.final_verdict.value == "REQUEST_CHANGES"
    assert {i.severity for i in review.security} == {"critical", "high"}
    assert next(i for i in review.security if i.severity == "critical").line == 14
    readme = [i for i in review.code_quality if i.file == "README.md"]
    assert len(readme) == 1 and readme[0].line == 6 and "Typo" in readme[0].description
    assert review_id in service._db.reviews


def test_demo_api_review_and_approval(monkeypatch):
    from app import dependencies
    from app.config import get_settings
    from app.main import app

    monkeypatch.setenv("API_AUTH_TOKEN", "demo-token")
    get_settings.cache_clear()
    service = build_demo_service()
    service._settings = service._settings.model_copy(update={"require_human_approval": True})
    app.dependency_overrides[dependencies.get_review_service] = lambda: service
    try:
        client = TestClient(app)
        headers = {"Authorization": "Bearer demo-token"}
        resp = client.post("/review", json={"repo_name": "demo/shop-api", "pr_number": 1}, headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["review"]["posted_to_github"] is False
        assert service._github.posted_comments == []

        resp = client.post(
            "/review/approve",
            json={"review_id": body["review_id"], "approved_by": "alice"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert len(service._github.posted_comments) == 1
        assert client.get(f"/review/{body['review_id']}", headers=headers).json()["approved_by"] == "alice"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
