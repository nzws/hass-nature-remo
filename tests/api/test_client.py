"""Tests for the API client."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.nature_remo_cloud.api.budget import RateLimitBudget
from custom_components.nature_remo_cloud.api.client import AirConChange, NatureRemoClient
from custom_components.nature_remo_cloud.api.errors import (
    ApiError,
    AuthError,
    ConnectionFailedError,
    RateLimitError,
    RequestRejectedError,
)
from custom_components.nature_remo_cloud.api.models import AirConAppliance, OtherAppliance
from tests.conftest import load_fixture

BASE = "https://api.nature.global"
AIRCON_URL = f"{BASE}/2/appliances/a1/aircon_settings"


@pytest.fixture
async def client(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> NatureRemoClient:
    return NatureRemoClient(
        async_get_clientsession(hass), "token-abc", RateLimitBudget(dt_util.utcnow)
    )


def last_call(mock: AiohttpClientMocker) -> tuple[str, str, Any, Any]:
    method, url, data, headers = mock.mock_calls[-1]
    return method, str(url), data, headers


async def test_get_appliances_sends_bearer_and_parses(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/appliances", json=load_fixture("appliances"))

    aircon, ir = await client.get_appliances()

    assert isinstance(aircon, AirConAppliance)
    assert isinstance(ir, OtherAppliance)
    method, url, _, headers = last_call(aioclient_mock)
    assert (method, url) == ("GET", f"{BASE}/1/appliances")
    assert headers["Authorization"] == "Bearer token-abc"


async def test_get_devices_and_user(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", json=load_fixture("devices"))
    aioclient_mock.get(f"{BASE}/1/users/me", json=load_fixture("user"))

    devices = await client.get_devices()
    user = await client.get_user()

    assert [d.id for d in devices] == ["device-1", "device-2"]
    assert user.id == "user-1"


async def test_headers_update_budget(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{BASE}/1/devices",
        json=[],
        headers={
            "X-Rate-Limit-Limit": "30",
            "X-Rate-Limit-Remaining": "21",
            "X-Rate-Limit-Reset": "1796985300",
        },
    )

    await client.get_devices()

    assert client.budget.remaining == 21
    assert client.budget.reset_at == datetime.fromtimestamp(1796985300, UTC)


async def test_missing_or_bad_limit_headers_are_ignored(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", json=[], headers={"X-Rate-Limit-Remaining": "many"})

    await client.get_devices()

    assert client.budget.remaining is None


async def test_update_aircon_form_fields(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON_URL, json={**load_fixture("appliances")[0], "id": "a1"})

    result = await client.update_aircon(
        "a1",
        AirConChange(mode="cool", temperature="22", power_on=True, extras={"powerful": "on"}),
    )

    assert isinstance(result, AirConAppliance)
    method, url, data, _ = last_call(aioclient_mock)
    assert (method, url) == ("POST", AIRCON_URL)
    assert data == {
        "operation_mode": "cool",
        "temperature": "22",
        "button": "",
        "extra.powerful": "on",
    }


async def test_update_aircon_power_off_sends_button(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON_URL, json={**load_fixture("appliances")[0], "id": "a1"})

    await client.update_aircon("a1", AirConChange(power_on=False))

    assert last_call(aioclient_mock)[2] == {"button": "power-off"}


async def test_empty_string_values_are_sent(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON_URL, json={**load_fixture("appliances")[0], "id": "a1"})

    await client.update_aircon("a1", AirConChange(volume="", direction="swing", direction_h=""))

    assert last_call(aioclient_mock)[2] == {
        "air_volume": "",
        "air_direction": "swing",
        "air_direction_h": "",
    }


async def test_send_signal_path(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/1/signals/s1/send", json={})

    await client.send_signal("s1")

    assert last_call(aioclient_mock)[:2] == ("POST", f"{BASE}/1/signals/s1/send")


async def test_send_tv_button_form(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/1/appliances/a1/tv", json={"input": "t"})

    await client.send_tv_button("a1", "vol-up")

    assert last_call(aioclient_mock)[2] == {"button": "vol-up"}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"power": "on", "brightness": "100", "last_button": "on"}, True),
        ({"power": "off", "brightness": "100", "last_button": "off"}, False),
        ({}, None),
    ],
)
async def test_send_light_button_returns_power(
    client: NatureRemoClient,
    aioclient_mock: AiohttpClientMocker,
    body: dict[str, str],
    expected: bool | None,
) -> None:
    aioclient_mock.post(f"{BASE}/1/appliances/a1/light", json=body)

    assert await client.send_light_button("a1", "on") is expected
    assert last_call(aioclient_mock)[2] == {"button": "on"}


async def test_401_raises_auth_error(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", status=401, json={"code": 401001})

    with pytest.raises(AuthError):
        await client.get_devices()


async def test_429_raises_rate_limit_with_reset(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{BASE}/1/devices",
        status=429,
        text="Too Many Requests",
        headers={"X-Rate-Limit-Remaining": "0", "X-Rate-Limit-Reset": "1796985300"},
    )

    with pytest.raises(RateLimitError) as excinfo:
        await client.get_devices()

    assert excinfo.value.reset_at == datetime.fromtimestamp(1796985300, UTC)
    assert client.budget.remaining == 0


async def test_400_raises_request_rejected(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON_URL, status=400, json={"message": "bad"})

    with pytest.raises(RequestRejectedError) as excinfo:
        await client.update_aircon("a1", AirConChange(mode="x"))

    assert excinfo.value.status == 400


async def test_500_raises_api_error(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", status=500, text="oops")

    with pytest.raises(ApiError) as excinfo:
        await client.get_devices()

    assert excinfo.value.status == 500
    assert not isinstance(excinfo.value, RequestRejectedError)


@pytest.mark.parametrize("exc", [TimeoutError(), aiohttp.ClientConnectionError("down")])
async def test_transport_failure_raises_connection_failed(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", exc=exc)

    with pytest.raises(ConnectionFailedError):
        await client.get_devices()


async def test_502_html_raises_api_error(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{BASE}/1/appliances", status=502, text="<html><body>Bad Gateway</body></html>"
    )

    with pytest.raises(ApiError) as excinfo:
        await client.get_appliances()

    assert excinfo.value.status == 502


async def test_200_non_json_raises_api_error(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/appliances", text="<html>maintenance</html>")

    with pytest.raises(ApiError):
        await client.get_appliances()


async def test_200_wrong_shape_raises_api_error(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/appliances", json={"message": "unexpected"})
    aioclient_mock.post(AIRCON_URL, json=["not", "an", "appliance"])

    with pytest.raises(ApiError):
        await client.get_appliances()
    with pytest.raises(ApiError):
        await client.update_aircon("a1", AirConChange(mode="cool"))


@pytest.mark.parametrize(
    ("identifier", "path"),
    [
        ("../devices/victim/delete?", "..%2Fdevices%2Fvictim%2Fdelete%3F"),
        ("../appliances/x/delete#", "..%2Fappliances%2Fx%2Fdelete%23"),
        ("a b", "a%20b"),
    ],
)
async def test_ids_cannot_change_the_request_path(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker, identifier: str, path: str
) -> None:
    aioclient_mock.post(f"{BASE}/1/signals/{path}/send", json={})
    aioclient_mock.post(
        f"{BASE}/2/appliances/{path}/aircon_settings",
        json={**load_fixture("appliances")[0], "id": identifier},
    )
    aioclient_mock.post(f"{BASE}/1/appliances/{path}/light", json={})
    aioclient_mock.post(f"{BASE}/1/appliances/{path}/tv", json={})

    await client.send_signal(identifier)
    await client.update_aircon(identifier, AirConChange(mode="cool"))
    await client.send_light_button(identifier, "on")
    await client.send_tv_button(identifier, "power")

    assert [call[1].raw_path for call in aioclient_mock.mock_calls] == [
        f"/1/signals/{path}/send",
        f"/2/appliances/{path}/aircon_settings",
        f"/1/appliances/{path}/light",
        f"/1/appliances/{path}/tv",
    ]


async def test_redirects_are_not_followed(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(
        f"{BASE}/1/signals/s1/send",
        status=307,
        headers={"Location": "/1/appliances/victim/delete"},
    )

    with (
        patch.object(client._session, "request", wraps=client._session.request) as request,
        pytest.raises(ApiError) as excinfo,
    ):
        await client.send_signal("s1")

    assert excinfo.value.status == 307
    assert request.call_args.kwargs["allow_redirects"] is False


async def test_undecodable_error_body_still_maps_the_status(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", status=401, content=b"\xff\xfe\xfa")

    with pytest.raises(AuthError):
        await client.get_devices()


async def test_429_without_headers_blocks_the_budget(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/1/devices", status=429)

    with pytest.raises(RateLimitError) as excinfo:
        await client.get_devices()

    assert client.budget.remaining == 0
    assert client.budget.reset_at is not None
    assert excinfo.value.reset_at == client.budget.reset_at


@pytest.mark.parametrize(
    "body",
    [
        {"id": "a1"},
        {**load_fixture("appliances")[1], "id": "a1"},
        {**load_fixture("appliances")[0], "id": "another"},
    ],
)
async def test_write_response_must_be_the_requested_aircon(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker, body: dict[str, Any]
) -> None:
    aioclient_mock.post(AIRCON_URL, json=body)

    with pytest.raises(ApiError):
        await client.update_aircon("a1", AirConChange(mode="cool"))


@pytest.mark.parametrize("reset", ["99999999999999999999", "-99999999999999999999", "1e400"])
async def test_out_of_range_reset_header_does_not_break_the_response(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker, reset: str
) -> None:
    aioclient_mock.get(
        f"{BASE}/1/devices",
        status=401,
        headers={"X-Rate-Limit-Remaining": "5", "X-Rate-Limit-Reset": reset},
    )

    with pytest.raises(AuthError):
        await client.get_devices()


@pytest.mark.parametrize("identifier", [".", "..", ""])
async def test_dot_ids_are_refused_without_a_request(
    client: NatureRemoClient, aioclient_mock: AiohttpClientMocker, identifier: str
) -> None:
    """Dots survive percent-encoding and a server may normalize them away."""
    with pytest.raises(ApiError):
        await client.send_signal(identifier)
    with pytest.raises(ApiError):
        await client.update_aircon(identifier, AirConChange(mode="cool"))

    assert aioclient_mock.mock_calls == []
