"""Descubrimiento y emparejamiento con un gateway de Fogar (HTTP)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from .const import CLIENT_TYPE, DEFAULT_PORT, PAIR_PATH, REQUESTED_SCOPES, WELL_KNOWN_PATH

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=5)


class FogarError(Exception):
    """Error base."""


class CannotConnect(FogarError):
    """No se llega al gateway."""


class NotAFogarGateway(FogarError):
    """Responde algo, pero no es un gateway de Fogar."""


class GatewayTooOld(FogarError):
    """El gateway no habla el protocolo 5 (es anterior a la 5.0)."""


class InvalidCode(FogarError):
    """Código de emparejamiento inválido, caducado o ya usado."""


def describe_error(err: BaseException) -> str:
    """Motivo legible de un fallo, para enseñarlo en el alta y en el registro.

    Sube por la cadena de causas (`raise X from err`) hasta el error de red real.
    """
    while err.__cause__ is not None and not str(err):
        err = err.__cause__
    if isinstance(err, TimeoutError):
        return f"sin respuesta en {REQUEST_TIMEOUT.total:g} s"
    return f"{type(err).__name__}: {err}" if str(err) else type(err).__name__


@dataclass(frozen=True)
class GatewayInfo:
    """Lo que publica `/.well-known/fogar-gateway`."""

    version: str
    # Desde la 5.0 `/.well-known` ya no publica el nombre: llega en la respuesta de /pair.
    name: str | None = None
    # 5.2 (#472): identificador fijo del gateway, el `unique_id` de la entrada. Antes, `None`.
    gateway_id: str | None = None


@dataclass(frozen=True)
class Pairing:
    """Resultado de un emparejamiento correcto."""

    client_id: str
    token: str
    gateway_name: str
    scopes: tuple[str, ...] = ()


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


def url_candidates(address: str) -> list[str]:
    """Las URLs que probar para lo que escribió el usuario, en orden.

    Con esquema, solo esa. Sin esquema, `https://` primero y luego `http://` (§0 del protocolo):
    en la tailnet, un gateway con `fogar-gw access setup` sirve HTTPS en el 8004 y su `http://`
    responde 400; en la LAN, el `https://` falla en el acto y queda el `http://`.
    """
    url = normalize_url(address)
    if "://" in address:
        return [url]
    return [f"https://{url.split('://', 1)[1]}", url]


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
                raise NotAFogarGateway(f"HTTP {resp.status} en {WELL_KNOWN_PATH}")
            data: Any = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect from err
    except ValueError as err:
        raise NotAFogarGateway(f"respuesta que no es JSON en {WELL_KNOWN_PATH}") from err
    if not isinstance(data, dict) or data.get("service") != "fogar-gateway":
        raise NotAFogarGateway(f"{WELL_KNOWN_PATH} no dice service=fogar-gateway")
    name = data.get("name")
    gateway_id = data.get("gateway_id")
    return GatewayInfo(
        version=str(data.get("version", "")),
        name=str(name) if name else None,
        gateway_id=str(gateway_id) if gateway_id else None,
    )


async def async_pair(
    session: aiohttp.ClientSession, base_url: str, code: str, name: str
) -> Pairing:
    """Canjea un código de emparejamiento por el `token` del aparato (5.0)."""
    payload = {
        "code": code,
        "name": name,
        "client_type": CLIENT_TYPE,
        "output_mode": ["status"],
        "scopes": list(REQUESTED_SCOPES),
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
    if not isinstance(data, dict):
        raise CannotConnect("malformed pairing response")
    token = data.get("token")
    if not token:
        # Un gateway 4.x responde `client_key` y luego cerraría el puente con 4003.
        if "client_key" in data:
            raise GatewayTooOld
        raise CannotConnect("malformed pairing response")
    gateway = data.get("gateway")
    scopes = data.get("scopes")
    return Pairing(
        client_id=str(data.get("client_id") or ""),
        token=str(token),
        gateway_name=str((gateway or {}).get("name") or "Fogar")
        if isinstance(gateway, dict)
        else "Fogar",
        scopes=tuple(str(s) for s in scopes) if isinstance(scopes, list) else (),
    )


def clean_code(code: str) -> str | None:
    """Quita espacios; devuelve el código si son 6 cifras, si no `None`."""
    digits = "".join(code.split())
    return digits if len(digits) == 6 and digits.isdigit() else None
