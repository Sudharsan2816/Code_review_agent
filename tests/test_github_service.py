"""GitHubService starts with or without a token."""

from app.config import get_settings
from app.services.github_service import GitHubService


def test_github_service_starts_without_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    get_settings.cache_clear()
    try:
        GitHubService()  # used to raise AssertionError inside PyGithub
    finally:
        get_settings.cache_clear()


def test_github_service_uses_token_when_set(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_example")
    get_settings.cache_clear()
    try:
        service = GitHubService()
        assert service._gh.requester.auth.token == "ghp_example"
    finally:
        get_settings.cache_clear()
