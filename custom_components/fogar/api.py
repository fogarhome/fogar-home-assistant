"""Discovery of and pairing with a Fogar gateway (HTTP)."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address
import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from .const import CLIENT_TYPE, DEFAULT_PORT, PAIR_PATH, REQUESTED_SCOPES, WELL_KNOWN_PATH

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=5)
# A JSON answer from the gateway is never this big: past it, it is not read.
MAX_BODY_BYTES = 2 * 1024 * 1024


async def read_json(resp: aiohttp.ClientResponse) -> Any:
    """The JSON body, read up to `MAX_BODY_BYTES`. `ValueError` if bigger or not JSON."""
    body = bytearray()
    # `content.read(n)` returns whatever is buffered, not n bytes: read up to the end.
    async for chunk in resp.content.iter_chunked(64 * 1024):
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise ValueError("response too large")
    return json.loads(body)


class FogarError(Exception):
    """Base error."""


class CannotConnect(FogarError):
    """The gateway cannot be reached."""


class NotAFogarGateway(FogarError):
    """Something answers, but it is not a Fogar gateway."""


class GatewayTooOld(FogarError):
    """The gateway does not speak protocol 5 (it is older than 5.0)."""


class InvalidCode(FogarError):
    """Pairing code is invalid, expired or already used."""


def describe_error(err: BaseException) -> str:
    """Human-readable reason for a failure, shown in the setup flow and in the log.

    Walks up the cause chain (`raise X from err`) to the actual network error.
    """
    while err.__cause__ is not None and not str(err):
        err = err.__cause__
    if isinstance(err, TimeoutError):
        return f"no answer within {REQUEST_TIMEOUT.total:g} s"
    return f"{type(err).__name__}: {err}" if str(err) else type(err).__name__


@dataclass(frozen=True)
class GatewayInfo:
    """What `/.well-known/fogar-gateway` publishes."""

    version: str
    # Since 5.0 `/.well-known` no longer publishes the name: it comes in the /pair response.
    name: str | None = None
    # 5.2 (#472): stable gateway identifier, the entry's `unique_id`. Before that, `None`.
    gateway_id: str | None = None


@dataclass(frozen=True)
class Pairing:
    """Result of a successful pairing."""

    client_id: str
    token: str
    gateway_name: str
    scopes: tuple[str, ...] = ()


def normalize_url(address: str) -> str:
    """Turn `host`, `host:port` or a URL into a base URL without a trailing slash.

    Without a scheme, `http://` and port 8004 are assumed, like the other clients.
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
    """The URLs to try for what the user typed, in order.

    With a scheme, only that one. Without one, `https://` first and then `http://` (protocol §0):
    on the tailnet, a gateway with `fogar-gw access setup` serves HTTPS on 8004 and its `http://`
    answers 400; on the LAN, `https://` fails immediately and `http://` remains.
    """
    url = normalize_url(address)
    if "://" in address:
        return [url]
    return [f"https://{url.split('://', 1)[1]}", url]


def is_insecure(base_url: str) -> bool:
    """`http://` to another machine: the code, the token and the tunnel travel in clear."""
    parts = urlsplit(base_url)
    if parts.scheme != "http":
        return False
    host = parts.hostname or ""
    if host == "localhost":
        return False
    try:
        return not ip_address(host).is_loopback
    except ValueError:
        return True


def ws_url(base_url: str, path: str) -> str:
    """WebSocket URL (`ws`/`wss`) equivalent to the HTTP base URL."""
    scheme = "wss" if base_url.startswith("https://") else "ws"
    return f"{scheme}://{base_url.split('://', 1)[1]}{path}"


async def async_get_gateway_info(
    session: aiohttp.ClientSession, base_url: str
) -> GatewayInfo:
    """Check that the URL is a Fogar gateway."""
    try:
        async with session.get(
            f"{base_url}{WELL_KNOWN_PATH}", timeout=REQUEST_TIMEOUT
        ) as resp:
            if resp.status != 200:
                raise NotAFogarGateway(f"HTTP {resp.status} on {WELL_KNOWN_PATH}")
            data: Any = await read_json(resp)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect from err
    except (ValueError, RecursionError) as err:
        raise NotAFogarGateway(f"non-JSON response on {WELL_KNOWN_PATH}") from err
    if not isinstance(data, dict) or data.get("service") != "fogar-gateway":
        raise NotAFogarGateway(f"{WELL_KNOWN_PATH} does not say service=fogar-gateway")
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
    """Exchange a pairing code for the device `token` (5.0)."""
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
            data: Any = await read_json(resp)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect from err
    except (ValueError, RecursionError) as err:
        raise CannotConnect("malformed pairing response") from err
    if not isinstance(data, dict):
        raise CannotConnect("malformed pairing response")
    token = data.get("token")
    if not token:
        # A 4.x gateway answers `client_key` and would then close the bridge with 4003.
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
    """Strip spaces; return the code if it is 6 digits, otherwise `None`."""
    digits = "".join(code.split())
    return digits if len(digits) == 6 and digits.isdigit() else None
