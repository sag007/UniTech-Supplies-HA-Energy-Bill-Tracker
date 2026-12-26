"""Constants for Energy Bill Tracker."""
from __future__ import annotations

DOMAIN = "energy_bill_tracker"
PLATFORMS = ["sensor", "binary_sensor", "number", "button", "select", "switch", "date"]

# Source selection (config entry data / options)
CONF_GRID_MODE = "grid_mode"
CONF_GRID_POWER = "grid_power_entity"
CONF_GRID_INVERT = "grid_invert"
CONF_GRID_IMPORT_ENERGY = "grid_import_energy_entity"
CONF_GRID_EXPORT_ENERGY = "grid_export_energy_entity"
CONF_SOLAR_MODE = "solar_mode"
CONF_SOLAR_POWER = "solar_power_entity"
CONF_SOLAR_ENERGY = "solar_energy_entity"
CONF_CURRENCY = "currency"

# Starting values (used once, then owned by the number entities)
CONF_IMPORT_PRICE = "import_price"
CONF_EXPORT_PRICE = "export_price"
CONF_DAILY_SUPPLY = "daily_supply"
CONF_CYCLE_DAYS = "cycle_days"
CONF_CYCLE_START = "cycle_start"
CONF_TARGET_MODE = "target_mode"
CONF_TARGET_VALUE = "target_value"  # initial target in the chosen unit

# Provider / tariff
CONF_PROVIDER = "provider"
CONF_POSTCODE = "postcode"
CONF_CUSTOM_TARIFF = "custom_tariff"

# Export control (all optional)
CONF_EXPORT_LIMIT_ENTITY = "export_limit_entity"  # an input_number, in watts
CONF_SOC_ENTITY = "battery_soc_entity"
CONF_MAX_EXPORT_W = "max_export_w"
DEFAULT_MAX_EXPORT_W = 5000

GRID_MODE_POWER = "power"
GRID_MODE_ENERGY = "energy"
SOLAR_MODE_NONE = "none"
SOLAR_MODE_POWER = "power"
SOLAR_MODE_ENERGY = "energy"

DEFAULT_CURRENCY = "$"
STORAGE_VERSION = 1
SAVE_DELAY = 30
TICK_SECONDS = 60

# Live control: never write the limit more often than this, and only when it
# differs from the current value by at least one step of the control.
MIN_WRITE_INTERVAL_SECONDS = 600
# Projections over a time-of-use tariff need at least a full day of data, so
# one sunny shoulder-rate afternoon does not set the whole forecast.
TOU_MIN_PROJECTION_DAYS = 1.0

SIGNAL_UPDATE = f"{DOMAIN}_update_{{}}"
