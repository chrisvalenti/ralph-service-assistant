import pytest

from ralph.cli_retrieval import CliSourceSpec, EnterpriseCliRetriever, _is_read_only_spec, _normalize_cli_results, _read_only_specs


def test_normalize_glean_style_results():
    data = {
        "data": {
            "results": [
                {
                    "document": {
                        "id": "doc1",
                        "title": "FAQ - NVIDIA Password",
                        "url": "https://servicenow.example.com/kb",
                        "metadata": {
                            "owner": {"name": "IAM"},
                            "updateTime": "2026-04-29T21:39:55Z",
                            "datasource": "servicenow",
                        },
                    },
                    "snippets": [{"text": "If your account is locked, reset your password."}],
                }
            ]
        }
    }

    sources = _normalize_cli_results("glean", data, limit=3)

    assert len(sources) == 1
    assert sources[0].title == "FAQ - NVIDIA Password"
    assert sources[0].owner_team == "IAM"
    assert sources[0].snippet == "If your account is locked, reset your password."


def test_normalize_prefers_document_results_over_nested_snippets():
    data = {
        "data": {
            "results": [
                {
                    "document": {
                        "id": "doc1",
                        "title": "Account KB",
                        "url": "https://docs.example/account",
                    },
                    "snippets": [
                        {"text": "Snippet one", "url": "https://docs.example/account#one"},
                        {"text": "Snippet two", "url": "https://docs.example/account#two"},
                        {"text": "Snippet three", "url": "https://docs.example/account#three"},
                    ],
                }
            ]
        }
    }

    sources = _normalize_cli_results("glean", data, limit=3)

    assert len(sources) == 1
    assert sources[0].title == "Account KB"
    assert sources[0].url == "https://docs.example/account"


@pytest.mark.asyncio
async def test_cli_retriever_skips_when_identity_not_allowed():
    retriever = EnterpriseCliRetriever(
        (CliSourceSpec("fake", ("false",)),),
        allowed_identities={"allowed@example.com"},
    )

    sources = await retriever.search("login issue", "other@example.com")

    assert sources == ()


def test_read_only_spec_allowlist_blocks_write_like_commands():
    assert _is_read_only_spec(CliSourceSpec("glean", ("glean-cli", "search", "--query", "{query}")))
    assert _is_read_only_spec(CliSourceSpec("sharepoint", ("sharepoint-cli", "search", "--query", "{query}")))
    assert _is_read_only_spec(CliSourceSpec("confluence", ("confluence-cli", "page", "find", "{query}")))
    assert _is_read_only_spec(CliSourceSpec("rovo", ("rovo-cli", "--json", "search", "{query}")))
    assert not _is_read_only_spec(CliSourceSpec("databricks", ("databricks-cli", "genie-conversation", "start")))
    assert not _is_read_only_spec(CliSourceSpec("servicenow", ("servicenow-cli", "create", "incident")))
    assert not _is_read_only_spec(CliSourceSpec("shell", ("bash", "-lc", "anything")))


def test_retrieval_uses_every_configured_read_only_source():
    specs = (
        CliSourceSpec("glean", ("glean-cli", "search", "--query", "{query}")),
        CliSourceSpec("sharepoint", ("sharepoint-cli", "search", "--query", "{query}")),
        CliSourceSpec("rovo", ("rovo-cli", "--json", "search", "{query}")),
        CliSourceSpec("databricks", ("databricks-cli", "genie-conversation", "start")),
    )

    routed = _read_only_specs(specs)

    assert tuple(spec.name for spec in routed) == ("glean", "sharepoint", "rovo")


@pytest.mark.asyncio
async def test_cli_retriever_routes_sources_by_intent(monkeypatch):
    specs = (
        CliSourceSpec("glean", ("glean-cli", "search", "--query", "{query}")),
        CliSourceSpec("sharepoint", ("sharepoint-cli", "search", "--query", "{query}")),
        CliSourceSpec("rovo", ("rovo-cli", "--json", "search", "{query}")),
    )
    retriever = EnterpriseCliRetriever(
        specs,
        allowed_identities={"user@example.com"},
    )
    called: list[str] = []

    async def fake_run_spec(spec, query):
        called.append(spec.name)
        return []

    monkeypatch.setattr(retriever, "_run_spec", fake_run_spec)

    await retriever.search("Users windows system won't turn on or boot", "user@example.com")

    assert called == ["glean"]


@pytest.mark.asyncio
async def test_cli_retriever_uses_endpoint_sources_for_peripheral_issue(monkeypatch):
    specs = (
        CliSourceSpec("glean", ("glean-cli", "search", "--query", "{query}")),
        CliSourceSpec("sharepoint", ("sharepoint-cli", "search", "--query", "{query}")),
        CliSourceSpec("confluence", ("confluence-cli", "page", "find", "{query}")),
        CliSourceSpec("rovo", ("rovo-cli", "--json", "search", "{query}")),
    )
    retriever = EnterpriseCliRetriever(
        specs,
        allowed_identities={"user@example.com"},
    )
    called: list[str] = []

    async def fake_run_spec(spec, query):
        called.append(spec.name)
        return []

    monkeypatch.setattr(retriever, "_run_spec", fake_run_spec)

    await retriever.search("camera error 0xA00F429F WindowsShowFailed", "user@example.com")

    assert called == ["glean", "confluence", "rovo"]
