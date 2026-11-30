import json
import re

import pytest

from smok.connections import native
from smok.process import ProcessResult


class AccountRpc:
    def __init__(self, account):
        self.account = account

    async def call(self, method, params):
        assert method == "account/read" and params == {"refreshToken": False}
        return {"account": self.account}


@pytest.mark.asyncio
async def test_codex_identity_is_opaque_stable_and_account_plan_bound():
    account = {"type": "chatgpt", "email": "private@example.test", "planType": "pro"}
    first = await native.codex_account(AccountRpc(account))
    assert first["authenticated"] and first["auth_kind"] == "subscription"
    identity = first["context_identity"]
    assert re.fullmatch(r"[0-9a-f]{64}", identity)
    assert "private" not in json.dumps(first)
    assert await native.codex_account(AccountRpc({**account, "token": "SECRET"})) == first
    for field, value in (("email", "other@example.test"), ("planType", "team")):
        changed = await native.codex_account(AccountRpc({**account, field: value}))
        assert changed["context_identity"] != identity


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "account",
    [
        None,
        [],
        {},
        {"type": "apiKey", "email": "private@example.test"},
        {"type": "chatgpt", "planType": "pro"},
        {"type": "chatgpt", "email": "bad\nvalue"},
        {"type": "chatgpt", "email": "x" * 1025},
    ],
)
async def test_codex_no_persistent_identity_without_verified_subscription_identity(account):
    assert "context_identity" not in await native.codex_account(AccountRpc(account))


@pytest.mark.asyncio
async def test_claude_only_returns_opaque_identity_and_auth_state(tmp_path, monkeypatch):
    data = {
        "loggedIn": True,
        "authMethod": "claude.ai",
        "apiProvider": "firstParty",
        "email": "private@example.test",
        "orgId": "private-org",
        "subscriptionType": "max",
        "accessToken": "SECRET",
        "configDirectory": "/private/config",
    }

    async def capture(*args, **kwargs):
        return ProcessResult(
            output=json.dumps(data).encode(), code=0, truncated=False, timed_out=False
        )

    monkeypatch.setattr(native, "capture", capture)
    status = await native.claude_account(["claude"], tmp_path)
    assert set(status) == {"authenticated", "auth_kind", "context_identity"}
    assert status["authenticated"] and status["auth_kind"] == "subscription"
    assert re.fullmatch(r"[0-9a-f]{64}", status["context_identity"])
    assert "private" not in json.dumps(status) and "SECRET" not in json.dumps(status)
    original = status["context_identity"]
    data["orgId"] = "other-org"
    assert (await native.claude_account(["claude"], tmp_path))["context_identity"] != original
    data["orgId"] = "private-org"
    data["subscriptionType"] = "pro"
    assert (await native.claude_account(["claude"], tmp_path))["context_identity"] != original


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes, code",
    [
        ({"loggedIn": False}, 0),
        ({}, 1),
        ({"authMethod": "api_key"}, 0),
        ({"authMethod": "none"}, 0),
        ({"authMethod": "unexpected"}, 0),
        ({"email": None}, 0),
    ],
)
async def test_claude_identity_requires_current_authenticated_subscription(
    tmp_path, monkeypatch, changes, code
):
    data = {"authMethod": "claude.ai", "email": "private@example.test", **changes}

    async def capture(*args, **kwargs):
        return ProcessResult(
            output=json.dumps(data).encode(), code=code, truncated=False, timed_out=False
        )

    monkeypatch.setattr(native, "capture", capture)
    assert "context_identity" not in await native.claude_account(["claude"], tmp_path)


def test_identity_uses_reported_ids_without_email_and_changes_with_provider():
    account = {"accountId": "account-a", "orgId": "org-a", "planType": "pro"}
    first = native._context_identity("codex", account)
    assert re.fullmatch(r"[0-9a-f]{64}", first)
    assert first != native._context_identity("claude-code", account)
    assert first != native._context_identity("codex", {**account, "accountId": "account-b"})
    assert native._context_identity("codex", {"orgId": "org-a", "planType": "pro"}) is None
