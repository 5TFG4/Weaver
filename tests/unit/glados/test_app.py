"""
Tests for GLaDOS Application Factory

MVP-1: Bootable Skeleton
TDD: Write tests first, then implement.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config import WeaverConfig


class TestCreateApp:
    """Tests for create_app() factory function."""

    def test_returns_fastapi_instance(self, test_settings: WeaverConfig) -> None:
        """create_app() should return a FastAPI instance."""
        from src.glados.app import create_app

        app = create_app(settings=test_settings)

        assert isinstance(app, FastAPI)

    def test_app_has_configured_title(self, test_settings: WeaverConfig) -> None:
        """App should have title 'Weaver API'."""
        from src.glados.app import create_app

        app = create_app(settings=test_settings)

        assert app.title == "Weaver API"

    def test_app_has_configured_version(self, test_settings: WeaverConfig) -> None:
        """App should have version '0.1.0'."""
        from src.glados.app import create_app

        app = create_app(settings=test_settings)

        assert app.version == "0.1.0"

    def test_accepts_custom_settings(self, test_settings: WeaverConfig) -> None:
        """create_app() should store settings in app.state."""
        from src.glados.app import create_app

        app = create_app(settings=test_settings)

        assert app.state.settings == test_settings

    def test_default_settings_when_none_provided(self) -> None:
        """create_app() should use default settings when none provided."""
        from src.glados.app import create_app

        app = create_app()

        assert app.state.settings is not None

    def test_healthz_route_registered(self, client: TestClient) -> None:
        """A request through the ASGI app must reach the healthz handler.

        This used to assert ``"/api/v1/healthz" in [getattr(r, "path", None) for r in
        app.routes]``, which tested the shape of FastAPI's internal route list rather
        than the app.  On fastapi 0.165 most entries report no ``path`` at all, so the
        assertion could only fail — and it was failing for a reason that had nothing to
        do with whether the route worked.  A request either reaches the handler or it
        does not, and that is the thing worth pinning.
        """
        response = client.get("/api/v1/healthz")

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "ok"

    def test_unknown_route_is_not_served(self, client: TestClient) -> None:
        """The probe above means something: a path that is not routed gets 404.

        Without this half, a catch-all that answered 200 anywhere would satisfy
        ``test_healthz_route_registered`` just as well.
        """
        response = client.get("/api/v1/healthz-not-a-real-route")

        assert response.status_code == 404


class TestAppLifespanWiring:
    """Tests for runtime wiring completed during app lifespan startup."""

    def test_lifespan_wires_domain_router(self, test_settings: WeaverConfig) -> None:
        """DomainRouter should be created and stored in app.state during startup."""
        from fastapi.testclient import TestClient

        from src.glados.app import create_app
        from src.glados.services.domain_router import DomainRouter

        app = create_app(settings=test_settings)

        with TestClient(app):
            assert hasattr(app.state, "domain_router")
            assert isinstance(app.state.domain_router, DomainRouter)

    def test_lifespan_injects_strategy_loader_into_run_manager(
        self,
        test_settings: WeaverConfig,
    ) -> None:
        """RunManager should have strategy_loader configured after startup."""
        from fastapi.testclient import TestClient

        from src.glados.app import create_app

        app = create_app(settings=test_settings)

        with TestClient(app):
            run_manager = app.state.run_manager
            assert run_manager._strategy_loader is not None
