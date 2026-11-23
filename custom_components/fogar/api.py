"""Descubrimiento y emparejamiento con un gateway de Fogar (HTTP)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from .const import CLIENT_TYPE, DEFAULT_PORT, PAIR_PATH, WELL_KNOWN_PATH

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=5)


class FogarError(Exception):
    """Error base."""


class CannotConnect(FogarError):
    """No se llega al gateway."""


class NotAFogarGateway(FogarError):
    """Responde algo, pero no es un gateway de Fogar."""


class InvalidCode(FogarError):
    """Código de emparejamiento inválido, caducado o ya usado."""


@dataclass(frozen=True)
class GatewayInfo:
    """Lo que publica `/.well-known/fogar-gateway`."""

    version: str
    # Desde la 5.0 `/.well-known` ya no publica el nombre: llega en la respuesta de /pair.
    name: str | None = None


@dataclass(frozen=True)
class Pairing:
    """Resultado de un emparejamiento correcto."""

    client_id: str
    client_key: str
    gateway_name: str


def normalize_url(address: str) -> str:
    """Convierte `host`, `host:puerto` o una URL en una URL base sin barra final.

    Sin esquema se asume `http://` y el puerto 8004, como el resto de clientes.
    """
    address = address.strip().rstrip("/")
    if not address:
        raise ValueError("empty address")
    if "://" not in address:
        host = address
        if ":" not in host.rsplit("]", 1)[-1]:
            host = f"{host}:{DEFAULT_PORT}"
        address = f"http://{host}"
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("invalid address")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def ws_url(base_url: str, path: str) -> str:
    """URL WebSocket (`ws`/`wss`) equivalente a la base HTTP."""
    scheme = "wss" if base_url.startswith("https://") else "ws"
    return f"{scheme}://{base_url.split('://', 1)[1]}{path}"


async def async_get_gateway_info(
    session: aiohttp.ClientSession, base_url: str
) -> GatewayInfo:
    """Comprueba que la URL es un gateway de Fogar."""
    try:
        async with session.get(
            f"{base_url}{WELL_KNOWN_PATH}", timeout=REQUEST_TIMEOUT
        ) as resp:
            if resp.status != 200:
                raise NotAFogarGateway
            data: Any = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect from err
    except ValueError as err:
        raise NotAFogarGateway from err
    if not isinstance(data, dict) or data.get("service") != "fogar-gateway":
        raise NotAFogarGateway
    name = data.get("name")
    return GatewayInfo(version=str(data.get("version", "")), name=str(name) if name else None)


async def async_pair(
    session: aiohttp.ClientSession, base_url: str, code: str, name: str
) -> Pairing:
    """Canjea un código de emparejamiento por la clave de cliente."""
    payload = {
        "code": code,
        "name": name,
        "client_type": CLIENT_TYPE,
        "output_mode": ["status"],
    }
    try:
        async with session.post(
            f"{base_url}{PAIR_PATH}", json=payload, timeout=REQUEST_TIMEOUT
        ) as resp:
            if resp.status == 400:
                raise InvalidCode
            if resp.status != 201:
                raise CannotConnect(f"unexpected status {resp.status}")
            data: Any = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect from err
    try:
        return Pairing(
            client_id=str(data["client_id"]),
            client_key=str(data["client_key"]),
            gateway_name=str(data.get("gateway", {}).get("name") or "Fogar"),
        )
    except (KeyError, TypeError, AttributeError) as err:
        raise CannotConnect("malformed pairing response") from err


def clean_code(code: str) -> str | None:
    """Quita espacios; devuelve el código si son 6 cifras, si no `None`."""
    digits = "".join(code.split())
    return digits if len(digits) == 6 and digits.isdigit() else None
