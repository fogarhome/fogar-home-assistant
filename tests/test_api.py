"""Tests for the network-free helpers."""

import pytest

from custom_components.fogar.api import clean_code, normalize_url, url_candidates, ws_url


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("mi-servidor", "http://mi-servidor:8004"),
        ("mi-servidor:9000", "http://mi-servidor:9000"),
        ("192.168.1.10", "http://192.168.1.10:8004"),
        ("https://fogar.example.com/", "https://fogar.example.com"),
        ("http://host.ts.net:8004", "http://host.ts.net:8004"),
    ],
)
def test_normalize_url(address: str, expected: str) -> None:
    assert normalize_url(address) == expected


@pytest.mark.parametrize("address", ["", "   ", "ftp://x"])
def test_normalize_url_invalid(address: str) -> None:
    with pytest.raises(ValueError):
        normalize_url(address)


def test_ws_url() -> None:
    assert ws_url("http://h:8004", "/ws/ha") == "ws://h:8004/ws/ha"
    assert ws_url("https://h", "/ws/ha") == "wss://h/ws/ha"


def test_clean_code() -> None:
    assert clean_code("482 913") == "482913"
    assert clean_code("48291") is None
    assert clean_code("48291a") is None


def test_url_candidates() -> None:
    assert url_candidates("mi-servidor") == ["https://mi-servidor:8004", "http://mi-servidor:8004"]
    assert url_candidates("h.ts.net:8024") == ["https://h.ts.net:8024", "http://h.ts.net:8024"]
    assert url_candidates("http://h:8004") == ["http://h:8004"]
    assert url_candidates("https://fogar.example.com") == ["https://fogar.example.com"]
