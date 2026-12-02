"""Alta de Fogar en Home Assistant: dirección del gateway y código de emparejamiento."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    CannotConnect,
    GatewayTooOld,
    InvalidCode,
    NotAFogarGateway,
    async_get_gateway_info,
    async_pair,
    clean_code,
    normalize_url,
)
from .const import (
    CONF_CLIENT_ID,
    CONF_GATEWAY_NAME,
    CONF_SCOPES,
    CONF_TOKEN,
    CONF_URL,
    DOMAIN,
    SCOPE_BRIDGE,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema({vol.Required(CONF_URL): str})
STEP_PAIR_SCHEMA = vol.Schema({vol.Required("code"): str})


class FogarConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow de Fogar."""

    VERSION = 2  # 2: `token` y `scopes` (gateway 5.0)

    def __init__(self) -> None:
        self._url: str | None = None
        self._gateway_name: str = "Fogar"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paso 1: dónde está el gateway (en casa o en una VPS)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
                info = await async_get_gateway_info(
                    async_get_clientsession(self.hass), url
                )
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except NotAFogarGateway:
                errors["base"] = "not_fogar"
            else:
                self._url = url
                self._gateway_name = info.name or urlsplit(url).hostname or "Fogar"
                return await self.async_step_pair()
        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paso 2: el código de 6 cifras que enseña el gateway (`fogar-gw pair` o el panel)."""
        assert self._url is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            code = clean_code(user_input["code"])
            if code is None:
                errors["code"] = "code_format"
            else:
                try:
                    pairing = await async_pair(
                        async_get_clientsession(self.hass),
                        self._url,
                        code,
                        self.hass.config.location_name or "Home Assistant",
                    )
                except InvalidCode:
                    errors["code"] = "invalid_code"
                except GatewayTooOld:
                    errors["base"] = "gateway_too_old"
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                else:
                    if SCOPE_BRIDGE not in pairing.scopes:
                        # Crear la entrada solo llevaría a un 4011 en cada conexión.
                        errors["base"] = "missing_bridge_scope"
                    else:
                        data = {
                            CONF_URL: self._url,
                            CONF_CLIENT_ID: pairing.client_id,
                            CONF_TOKEN: pairing.token,
                            CONF_SCOPES: list(pairing.scopes),
                            CONF_GATEWAY_NAME: pairing.gateway_name,
                        }
                        if self.source == "reauth":
                            return self.async_update_reload_and_abort(
                                # data_updates: conserva lo demás de la entrada (el id del usuario «Fogar»).
                                self._get_reauth_entry(), data_updates=data
                            )
                        return self.async_create_entry(
                            title=pairing.gateway_name, data=data
                        )
        return self.async_show_form(
            step_id="pair",
            data_schema=STEP_PAIR_SCHEMA,
            errors=errors,
            description_placeholders={"gateway": self._gateway_name},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """La clave dejó de valer (4010/4200): se vuelve a emparejar con la misma URL."""
        self._url = entry_data[CONF_URL]
        self._gateway_name = entry_data.get(CONF_GATEWAY_NAME, "Fogar")
        return await self.async_step_pair()
