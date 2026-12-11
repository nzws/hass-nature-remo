"""Config flow for Nature Remo Cloud."""

import logging
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.util import dt as dt_util

from .api.budget import RateLimitBudget
from .api.client import NatureRemoClient
from .api.errors import AuthError, NatureRemoError, RateLimitError
from .api.models import User
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

TOKEN_URL = "https://home.nature.global/"
BEARER_PREFIX = "bearer "

SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_ACCESS_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
    }
)


def normalize_token(value: str) -> str:
    """Strip whitespace and a pasted "Bearer " prefix."""
    token = value.strip()
    if token.lower().startswith(BEARER_PREFIX):
        token = token[len(BEARER_PREFIX) :].strip()
    return token


class NatureRemoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for an access token and verify it."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the first setup."""
        errors: dict[str, str] = {}
        if user_input is not None:
            token = normalize_token(user_input[CONF_ACCESS_TOKEN])
            user = await self._validate(token, errors)
            if user is not None:
                await self.async_set_unique_id(user.id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user.nickname or "Nature Remo", data={CONF_ACCESS_TOKEN: token}
                )
        return self._form("user", errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication after the token was rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token for the same account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            token = normalize_token(user_input[CONF_ACCESS_TOKEN])
            user = await self._validate(token, errors)
            if user is not None:
                await self.async_set_unique_id(user.id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates={CONF_ACCESS_TOKEN: token}
                )
        return self._form("reauth_confirm", errors)

    def _form(self, step_id: str, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=SCHEMA,
            errors=errors,
            description_placeholders={"token_url": TOKEN_URL},
        )

    async def _validate(self, token: str, errors: dict[str, str]) -> User | None:
        if not token:
            errors["base"] = "invalid_auth"
            return None
        client = NatureRemoClient(
            async_get_clientsession(self.hass), token, RateLimitBudget(dt_util.utcnow)
        )
        try:
            return await client.get_user()
        except AuthError:
            errors["base"] = "invalid_auth"
        except RateLimitError:
            errors["base"] = "rate_limited"
        except NatureRemoError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while validating the access token")
            errors["base"] = "unknown"
        return None
