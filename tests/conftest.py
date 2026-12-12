"""Shared fixtures. The tests need pytest-homeassistant-custom-component (it brings Home Assistant itself)."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
