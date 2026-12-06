import pytest

from agent_ecosystem.research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchPolicyDenied,
    ResearchSource,
    ResearchSourceRegistry,
    canonicalize_source_url,
)


def allowed_policy(**kwargs):
    return ResearchPolicy(
        allowed_domains=frozenset({"example.org"}),
        **kwargs,
    )


def test_research_url_normalization_removes_fragment_and_normalizes_host():
    assert canonicalize_source_url("HTTPS://Example.ORG/a#section") == "https://example.org/a"


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "javascript:alert(1)",
    "http://localhost/admin",
    "http://127.0.0.1/",
    "http://192.168.1.10/",
    "http://user:password@example.org/",
])
def test_research_rejects_unsafe_urls(url):
    with pytest.raises(ResearchPolicyDenied):
        canonicalize_source_url(url)


def test_research_requires_robots_and_terms_approval():
    policy = allowed_policy()
    with pytest.raises(ResearchPolicyDenied, match="Robots"):
        policy.authorize_url("https://example.org/article")
    with pytest.raises(ResearchPolicyDenied, match="terms"):
        policy.authorize_url(
            "https://example.org/article",
            robots=PermissionStatus.ALLOWED,
        )


def test_research_registry_preserves_citation_provenance_and_deduplicates():
    policy = allowed_policy()
    registry = ResearchSourceRegistry()
    source = ResearchSource(
        url="https://Example.org/article#top",
        title="Example article",
        publisher="Example Publisher",
        content="Evidence text",
        robots_status=PermissionStatus.ALLOWED,
        terms_status=PermissionStatus.ALLOWED,
    )
    first = registry.add(source, policy)
    second = registry.add(source, policy)

    assert first.citation_id == second.citation_id
    assert first.url == "https://example.org/article"
    assert first.publisher == "Example Publisher"
    assert registry.find_duplicate_content("Evidence text") == first
    assert len(registry.list_sources()) == 1


def test_research_registry_enforces_document_size_limit():
    policy = allowed_policy(max_document_bytes=4)
    source = ResearchSource(
        url="https://example.org/article",
        title="Oversized",
        content="12345",
        robots_status=PermissionStatus.ALLOWED,
        terms_status=PermissionStatus.ALLOWED,
    )
    with pytest.raises(ResearchPolicyDenied, match="size"):
        ResearchSourceRegistry().add(source, policy)


@pytest.mark.parametrize("url", [
    "https://example.org:8443/private-service",
    "http://example.org:8080/admin",
])
def test_research_rejects_non_standard_ports(url):
    with pytest.raises(ResearchPolicyDenied, match="ports"):
        canonicalize_source_url(url)
