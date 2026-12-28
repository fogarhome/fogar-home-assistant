"""Fogar setup in Home Assistant: gateway address and pairing code."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from urllib.parse import urlsplit

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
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
    is_insecure,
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
    """Fogar config flow."""

    VERSION = 2  # 2: `token` and `scopes` (gateway 5.0)

    def __init__(self) -> None:
        self._url: str | None = None
        # Manual flow: the entry of the same gateway whose address is being changed.
        self._moving: ConfigEntry | None = None
        self._gateway_name: str = "Fogar"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: where the gateway is (at home or on a VPS)."""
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
                        _LOGGER.warning("Fogar setup: %s → %s", url, describe_error(err))
                        if isinstance(err.__cause__, aiohttp.ClientConnectorCertificateError):
                            # Something answered with TLS and a certificate that is not valid:
                            # never retry the same address without encryption.
                            errors["base"] = "tls_error"
                            break
                    else:
                        errors = {}
                        break
            if not errors:
                if info.gateway_id:
                    # Same `unique_id` as discovery uses: it is not offered again.
                    await self.async_set_unique_id(info.gateway_id)
                    moving = self.hass.config_entries.async_entry_for_domain_unique_id(
                        DOMAIN, info.gateway_id
                    )
                    if moving is not None and moving.source == SOURCE_IGNORE:
                        moving = None  # an ignored gateway is set up from scratch
                    if moving is not None and moving.data[CONF_URL] == url:
                        return self.async_abort(reason="already_configured")
                    if (
                        moving is not None
                        and urlsplit(moving.data[CONF_URL]).scheme == "https"
                        and urlsplit(url).scheme != "https"
                    ):
                        # An https gateway does not move to http: that would be the attacker's
                        # move, not the owner's.
                        return self.async_show_form(
                            step_id="user",
                            data_schema=STEP_USER_SCHEMA,
                            errors={"base": "https_required"},
                            description_placeholders={"error": ""},
                        )
                    # A new address for a gateway already set up: only with a new code. The
                    # stored token never goes to whoever answers there.
                    self._moving = moving
                else:
                    # Gateway older than 5.2, without a stable id: at least not the same URL twice
                    # (two entries on the same gateway would kick each other out with 4201).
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
        """Step 2: the 6-digit code the gateway shows (`fogar-gw pair` or the web panel)."""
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
                    _LOGGER.warning("Fogar pairing: %s", reason)
                else:
                    if SCOPE_BRIDGE not in pairing.scopes:
                        # Creating the entry would only lead to a 4011 on every connection.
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
                                # data_updates: keeps the rest of the entry (the "Fogar" user id).
                                self._get_reauth_entry(), data_updates=data
                            )
                        # The entry may have been deleted while the code was being typed.
                        if self._moving is not None and (
                            moving := self.hass.config_entries.async_get_entry(self._moving.entry_id)
                        ):
                            return self.async_update_reload_and_abort(
                                moving, data_updates=data, reason="address_updated"
                            )
                        return self.async_create_entry(
                            title=pairing.gateway_name, data=data
                        )
        return self.async_show_form(
            # Over http the step says so: the code and the token would travel in clear.
            step_id="pair_insecure" if is_insecure(self._url) else "pair",
            data_schema=STEP_PAIR_SCHEMA,
            errors=errors,
            description_placeholders={
                "gateway": self._gateway_name,
                "url": self._url,
                "error": reason,
            },
        )

    async_step_pair_insecure = async_step_pair

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """The gateway announces itself over mDNS (`_fogar-gateway._tcp`, 5.2): only the code is missing."""
        props = discovery_info.properties
        gateway_id = props.get("gateway_id")
        if not gateway_id:
            # Older than 5.2: without a stable identifier it is not offered (§ "mDNS announcement").
            return self.async_abort(reason="no_gateway_id")
        scheme = "https" if props.get("https") == "1" else "http"
        host = discovery_info.host
        if ":" in host:  # IPv6
            host = f"[{host}]"
        url = f"{scheme}://{host}:{discovery_info.port}"
        await self.async_set_unique_id(gateway_id)
        # No `updates`: the `gateway_id` is public and the announcement is not authenticated; if
        # it changed the stored URL, anyone on the LAN could walk off with the "ha" token.
        self._abort_if_unique_id_configured()
        try:
            info = await async_get_gateway_info(async_get_clientsession(self.hass), url)
        except (CannotConnect, NotAFogarGateway) as err:
            _LOGGER.warning("Fogar discovery: %s → %s", url, describe_error(err))
            return self.async_abort(
                reason="cannot_connect" if isinstance(err, CannotConnect) else "not_fogar",
                description_placeholders={"error": f"{url}: {describe_error(err)}"},
            )
        if info.gateway_id != gateway_id:
            # The announced address reaches a different gateway: do not trust it.
            return self.async_abort(
                reason="not_fogar",
                description_placeholders={"error": f"{url}: a different gateway"},
            )
        self._url = url
        # "Fogar Gateway (my-server)" → what is shown under "Discovered".
        name = discovery_info.name.split("._fogar-gateway", 1)[0] or "Fogar"
        self._gateway_name = name
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_pair()

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The credential stopped working (4010/4200): pair again with the same URL."""
        self._url = entry_data[CONF_URL]
        self._gateway_name = entry_data.get(CONF_GATEWAY_NAME, "Fogar")
        return await self.async_step_pair()
