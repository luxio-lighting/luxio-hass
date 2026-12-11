"""Manual setup, mDNS discovery, and address changes."""

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .client import LuxioClient, LuxioError
from .const import DEFAULT_PORT, DOMAIN


class LuxioConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovered: dict = {}
        self._name = "Luxio"

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip().strip("[]")
            port = user_input[CONF_PORT]
            try:
                client = LuxioClient(async_get_clientsession(self.hass), host, port)
                try:
                    state = await client.connect()
                finally:
                    await client.close()
            except (LuxioError, aiohttp.ClientError, OSError, TimeoutError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(state.device_id)
                data = {CONF_HOST: host, CONF_PORT: port}
                self._abort_if_unique_id_configured(updates=data)
                return self.async_create_entry(title=state.config.name or "Luxio", data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Required(CONF_PORT, default=DEFAULT_PORT): cv.port,
                }
            ),
            errors=errors,
        )

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        device_id = discovery_info.properties.get("id")
        if not device_id or discovery_info.properties.get("build") is None:
            return self.async_abort(reason="invalid_discovery")
        await self.async_set_unique_id(device_id)
        self._discovered = {
            CONF_HOST: discovery_info.host,
            CONF_PORT: discovery_info.port or DEFAULT_PORT,
        }
        self._abort_if_unique_id_configured(updates=self._discovered)
        self._name = (
            discovery_info.properties.get("name")
            or discovery_info.name.removesuffix(f".{discovery_info.type}")
            or "Luxio"
        )
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            client = LuxioClient(
                async_get_clientsession(self.hass),
                self._discovered[CONF_HOST],
                self._discovered[CONF_PORT],
                self.unique_id,
            )
            try:
                state = await client.connect()
            except (LuxioError, aiohttp.ClientError, OSError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                self._abort_if_unique_id_configured(updates=self._discovered)
                return self.async_create_entry(
                    title=state.config.name or self._name, data=self._discovered
                )
            finally:
                await client.close()
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"name": self._name},
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip().strip("[]")
            port = user_input[CONF_PORT]
            try:
                client = LuxioClient(async_get_clientsession(self.hass), host, port)
                try:
                    state = await client.connect()
                finally:
                    await client.close()
            except (LuxioError, aiohttp.ClientError, OSError, TimeoutError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(state.device_id)
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_PORT: port}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str,
                    vol.Required(CONF_PORT, default=entry.data[CONF_PORT]): cv.port,
                }
            ),
            errors=errors,
        )
