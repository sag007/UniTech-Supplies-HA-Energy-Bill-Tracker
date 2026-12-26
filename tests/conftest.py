import pathlib

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"

_REPO_CC = str(pathlib.Path(__file__).parent.parent / "custom_components")


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(hass, enable_custom_integrations):
    """Make this repo's custom_components visible to the HA loader in tests."""
    import custom_components

    if _REPO_CC not in list(custom_components.__path__):
        custom_components.__path__.append(_REPO_CC)
    hass.data.pop("custom_components", None)
    yield
