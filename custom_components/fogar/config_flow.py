"""Alta de Fogar en Home Assistant: dirección del gateway y código de emparejamiento."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import (
    CannotConnect,
    GatewayTooOld,
    InvalidCode,
    NotAFogarGateway,
    async_get_gateway_info,
    async_pair,
    clean_code,
    describe_error,
    url_candidates,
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
        reasons: list[str] = []
        if user_input is not None:
            try:
                candidates = url_candidates(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                session = async_get_clientsession(self.hass)
                for url in candidates:
                    try:
                        info = await async_get_gateway_info(session, url)
                    except (CannotConnect, NotAFogarGateway) as err:
                        errors["base"] = (
                            "cannot_connect" if isinstance(err, CannotConnect) else "not_fogar"
                        )
                        reasons.append(f"{url}: {describe_error(err)}")
                        _LOGGER.warning("Alta de Fogar: %s → %s", url, describe_error(err))
                    else:
                        errors = {}
                        break
            if not errors:
                if info.gateway_id:
                    # Mismo `unique_id` que por descubrimiento: no se vuelve a ofrecer.
                    await self.async_set_unique_id(info.gateway_id)
                    self._abort_if_unique_id_configured(updates={CONF_URL: url})
                else:
                    # Gateway anterior a la 5.2, sin id fijo: al menos no dos veces la misma URL
                    # (dos entradas en el mismo gateway se echarían una a otra con 4201).
                    self._async_abort_entries_match({CONF_URL: url})
                self._url = url
                self._gateway_name = info.name or urlsplit(url).hostname or "Fogar"
                return await self.async_step_pair()
        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
            description_placeholders={"error": "; ".join(reasons)},
        )

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paso 2: el código de 6 cifras que enseña el gateway (`fogar-gw pair` o el panel)."""
        assert self._url is not None
        errors: dict[str, str] = {}
        reason = ""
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
                except CannotConnect as err:
                    errors["base"] = "cannot_connect"
                    reason = f"{self._url}: {describe_error(err)}"
                    _LOGGER.warning("Emparejado con Fogar: %s", reason)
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
            description_placeholders={"gateway": self._gateway_name, "error": reason},
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """El gateway se anuncia por mDNS (`_fogar-gateway._tcp`, 5.2): solo falta el código."""
        props = discovery_info.properties
        gateway_id = props.get("gateway_id")
        if not gateway_id:
            # Anterior a la 5.2: sin identificador fijo no se ofrece (§ «Anuncio mDNS»).
            return self.async_abort(reason="no_gateway_id")
        scheme = "https" if props.get("https") == "1" else "http"
        host = discovery_info.host
        if ":" in host:  # IPv6
            host = f"[{host}]"
        url = f"{scheme}://{host}:{discovery_info.port}"
        await self.async_set_unique_id(gateway_id)
        # Sin `updates`: el `gateway_id` es público y el anuncio no está autenticado; si
        # cambiara la URL guardada, cualquiera en la LAN se llevaría el token de «ha».
        self._abort_if_unique_id_configured()
        try:
            info = await async_get_gateway_info(async_get_clientsession(self.hass), url)
        except (CannotConnect, NotAFogarGateway) as err:
            _LOGGER.warning("Descubrimiento de Fogar: %s → %s", url, describe_error(err))
            return self.async_abort(
                reason="cannot_connect" if isinstance(err, CannotConnect) else "not_fogar",
                description_placeholders={"error": f"{url}: {describe_error(err)}"},
            )
        if info.gateway_id != gateway_id:
            # La dirección anunciada llega a otro gateway: no se fía.
            return self.async_abort(
                reason="not_fogar",
                description_placeholders={"error": f"{url}: es otro gateway"},
            )
        self._url = url
        # «Fogar Gateway (mi-servidor)» → lo que se enseña en «Descubiertos».
        name = discovery_info.name.split("._fogar-gateway", 1)[0] or "Fogar"
        self._gateway_name = name
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_pair()

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """La clave dejó de valer (4010/4200): se vuelve a emparejar con la misma URL."""
        self._url = entry_data[CONF_URL]
        self._gateway_name = entry_data.get(CONF_GATEWAY_NAME, "Fogar")
        return await self.async_step_pair()
