"""Redirect the fixed provider URLs to a loopback test server.

Production routes live in ``cr_core.research.model_providers`` and are not
caller-configurable. Tests replace only ``model_http._route`` so every provider
keeps its own registered path while the host becomes the synthetic server.
"""

from urllib.parse import urlsplit

from cr_core.research.model_providers import route_for_model


def loopback_route(port: int, path: str | None = None):
    def route(model: str) -> tuple[str, str]:
        registered = route_for_model(model)
        assert registered is not None, model
        return (
            registered.provider,
            f"http://127.0.0.1:{port}{path or urlsplit(registered.url).path}",
        )

    return route
