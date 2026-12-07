"""WP-01 negative tests: the unauthenticated LivLM service must refuse non-loopback binds."""

from __future__ import annotations

import inspect

import pytest

from osiris_governance import livlm_service


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "[::]", "192.168.1.10", "10.0.0.5", "example.com", ""])
def test_run_service_refuses_non_loopback(host: str) -> None:
    with pytest.raises(ValueError, match="loopback-only"):
        livlm_service.run_service(host=host, port=0)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost"])
def test_loopback_hosts_accepted(host: str) -> None:
    assert livlm_service._require_loopback_host(host) == host


def test_default_bind_is_ipv4_loopback() -> None:
    default = inspect.signature(livlm_service.run_service).parameters["host"].default
    assert default == "127.0.0.1"
