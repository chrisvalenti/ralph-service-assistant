import pytest

from ralph.identity import IdentityMapper, IdentityMappingError


class FakeSlackClient:
    async def users_info(self, user):
        return {
            "ok": True,
            "user": {
                "id": user,
                "profile": {
                    "email": "rudy.soto@nvidia.com",
                },
            },
        }


class ExternalSlackClient:
    async def users_info(self, user):
        return {
            "ok": True,
            "user": {
                "id": user,
                "profile": {
                    "email": "guest@example.com",
                },
            },
        }


@pytest.mark.asyncio
async def test_identity_mapper_uses_static_map():
    mapper = IdentityMapper({"U123": "user@example.com"})

    assert await mapper.resolve("U123") == "user@example.com"


@pytest.mark.asyncio
async def test_identity_mapper_fails_closed_without_mapping():
    mapper = IdentityMapper({}, enable_slack_identity_lookup=False)

    with pytest.raises(IdentityMappingError):
        await mapper.resolve("U123")


@pytest.mark.asyncio
async def test_identity_mapper_resolves_internal_slack_profile_email():
    mapper = IdentityMapper({})

    assert await mapper.resolve("U456", slack_client=FakeSlackClient()) == "rudy.soto@nvidia.com"


@pytest.mark.asyncio
async def test_identity_mapper_rejects_external_slack_profile_email():
    mapper = IdentityMapper({})

    with pytest.raises(IdentityMappingError):
        await mapper.resolve("U456", slack_client=ExternalSlackClient())
