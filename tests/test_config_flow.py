"""Tests for the config flow."""

from typing import Any

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.nature_remo_cloud.const import DOMAIN
from tests.conftest import USER_URL, load_fixture, mock_api


@pytest.fixture(autouse=True)
def api(aioclient_mock: AiohttpClientMocker) -> None:
    mock_api(aioclient_mock)


async def start(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    flow_id: str = result["flow_id"]
    return flow_id


async def submit(hass: HomeAssistant, flow_id: str, token: str) -> Any:
    return await hass.config_entries.flow.async_configure(flow_id, {CONF_ACCESS_TOKEN: token})


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await submit(hass, await start(hass), "token-abc")

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test User"
    assert result["data"] == {CONF_ACCESS_TOKEN: "token-abc"}
    assert result["result"].unique_id == "user-1"


async def test_token_is_normalized(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    result = await submit(hass, await start(hass), "  Bearer abc \n")

    assert result["data"] == {CONF_ACCESS_TOKEN: "abc"}
    user_calls = [call for call in aioclient_mock.mock_calls if str(call[1]) == USER_URL]
    assert user_calls[0][3]["Authorization"] == "Bearer abc"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"exc": aiohttp.ClientConnectionError()}, "cannot_connect"),
        ({"status": 500}, "cannot_connect"),
        ({"status": 429}, "rate_limited"),
        ({"exc": RuntimeError("boom")}, "unknown"),
    ],
)
async def test_errors_then_recover(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    kwargs: dict[str, Any],
    error: str,
) -> None:
    flow_id = await start(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(USER_URL, **kwargs)

    result = await submit(hass, flow_id, "token-abc")

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_api(aioclient_mock)
    result = await submit(hass, flow_id, "token-abc")
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_empty_token_is_invalid(hass: HomeAssistant) -> None:
    result = await submit(hass, await start(hass), "   ")

    assert result["errors"] == {"base": "invalid_auth"}


async def test_duplicate_account_aborts(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, data={CONF_ACCESS_TOKEN: "old"}, unique_id="user-1").add_to_hass(
        hass
    )

    result = await submit(hass, await start(hass), "token-abc")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def start_reauth(hass: HomeAssistant) -> tuple[MockConfigEntry, str]:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ACCESS_TOKEN: "old"}, unique_id="user-1")
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    return entry, result["flow_id"]


async def test_reauth_updates_token(hass: HomeAssistant) -> None:
    entry, flow_id = await start_reauth(hass)

    result = await submit(hass, flow_id, "new-token")
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == {CONF_ACCESS_TOKEN: "new-token"}


async def test_reauth_wrong_account_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry, flow_id = await start_reauth(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(USER_URL, json={**load_fixture("user"), "id": "someone-else"})

    result = await submit(hass, flow_id, "new-token")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data == {CONF_ACCESS_TOKEN: "old"}


async def test_reauth_invalid_token_shows_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _entry, flow_id = await start_reauth(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(USER_URL, status=401)

    result = await submit(hass, flow_id, "bad")

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}
