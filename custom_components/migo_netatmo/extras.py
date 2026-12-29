"""Extra read-only data added on top of tomahoax/ha-migo-netatmo.

* reads the advanced settings (heating curve, algorithm, ...) MiGO only returns
  for `detailed_config`, the requested flow temperature and the learned house model;
* turns whatever fields the account really reports into sensors.

Everything here is optional: a failure keeps the integration working as before.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    EntityCategory,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.util import dt as dt_util

from .api import MigoApiError
from .const import (
    API_BASE_URL,
    APP_IDENTIFIER,
    APP_TYPE,
    DEVICE_TYPE_GATEWAY,
    DEVICE_TYPE_THERMOSTAT,
)
from .helpers import get_devices_by_type, safe_float

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import MigoConfigEntry
    from .api import MigoApi
    from .coordinator import MigoDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# Settings change rarely, so they are read once an hour. An endpoint that fails
# is also left alone for an hour instead of being retried on every refresh.
SETTINGS_INTERVAL: Final = 3600
RETRY_INTERVAL: Final = 3600
FLOW_RETRY_INTERVAL: Final = 600
FLOW_MAX_AGE: Final = 2700
MAX_SAMPLE_GAP: Final = 900
SHORT_RUN: Final = 180

# Transport errors the API client does not wrap itself.
_READ_ERRORS: Final = (MigoApiError, TimeoutError, ValueError)


def _curve_fields(device: dict[str, Any]) -> dict[str, Any]:
    """Return the learned curve and building figures of one gateway.

    The flow temperature of the curve is
    pivot_y + slope / 10 * (pivot_x - outdoor) + temp_shift. Checked against the
    payload itself: at base_external_temp it gives exactly max_flow_set_point.
    """
    model = device.get("house_model")
    if not isinstance(model, dict):
        return {}
    source = model.get("in_use")
    curve = model.get(f"hc_{source}")
    building = model.get(str(source))
    curve = curve if isinstance(curve, dict) else {}
    building = building if isinstance(building, dict) else {}
    fields: dict[str, Any] = {
        "house_curve_shift": curve.get("temp_shift"),
        "house_curve_max": curve.get("max_flow_set_point"),
        "house_lag_up": building.get("lag_up"),
        "house_lag_down": building.get("lag_down"),
        "house_tau": building.get("tau"),
    }
    outdoor = device.get("outdoor_temperature")
    numbers = [
        safe_float(value)
        for value in (
            curve.get("pivot_x"),
            curve.get("pivot_y"),
            curve.get("slope"),
            curve.get("temp_shift"),
            outdoor.get("te") if isinstance(outdoor, dict) else None,
        )
    ]
    if all(number is not None for number in numbers):
        pivot_x, pivot_y, slope, shift, te = numbers
        flow = pivot_y + slope / 10 * (pivot_x - te) + shift
        low, high = safe_float(curve.get("min_flow_set_point")), safe_float(curve.get("max_flow_set_point"))
        flow = flow if low is None else max(low, flow)
        fields["house_curve_flow"] = round(flow if high is None else min(high, flow), 1)
    return fields


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def measure_rows(body: Any) -> list[tuple[int, list[Any]]]:
    """Flatten either getmeasure response shape to (time, values), oldest first."""
    rows: list[tuple[int, Any]] = []
    if isinstance(body, dict):
        rows = [(int(k), v) for k, v in body.items() if isinstance(k, str) and k.isdigit()]
    elif isinstance(body, list):
        for series in body:
            if not isinstance(series, dict) or not isinstance(series.get("beg_time"), int):
                continue
            step = series.get("step_time") or 600
            rows.extend((series["beg_time"] + i * step, row) for i, row in enumerate(series.get("value") or []))
    return sorted(((stamp, row) for stamp, row in rows if isinstance(row, list) and row), key=lambda item: item[0])


def burner_runs(rows: list[tuple[int, list[Any]]]) -> dict[str, Any]:
    """Estimate today's burner starts for heating from 10-minute samples.

    Neighbouring samples with burner time count as one run, so this is a lower
    bound: two starts inside one sample cannot be told apart. Samples without a
    heating request are left out, which keeps hot water out of the figures.
    """
    runs: list[float] = []
    previous: int | None = None
    for stamp, row in rows:
        burning = len(row) > 1 and _is_number(row[0]) and row[0] > 0 and _is_number(row[1]) and row[1] > 0
        if not burning:
            previous = None
            continue
        if previous is not None and stamp - previous <= MAX_SAMPLE_GAP:
            runs[-1] += row[1]
        else:
            runs.append(float(row[1]))
        previous = stamp
    return {
        "burner_runs_today": len(runs),
        "burner_short_runs_today": sum(1 for seconds in runs if seconds < SHORT_RUN),
        "burner_run_average": round(sum(runs) / len(runs) / 60, 1) if runs else None,
    }


class MigoExtras:
    """Fetch the optional reads of one config entry, with their own pacing."""

    def __init__(self, api: MigoApi) -> None:
        """Remember the API client; nothing is fetched yet."""
        self._api = api
        self._settings: dict[str, dict[str, dict[str, Any]]] = {}
        self._models: dict[str, dict[str, dict[str, Any]]] = {}
        self._next: dict[tuple[str, str], float] = {}

    async def async_fetch(self, home_id: str) -> dict[str, dict[str, Any]]:
        """Return extra fields per module id. Never raises for a failed read."""
        settings_key = ("settings", home_id)
        if self._due(settings_key):
            found = await self._read(
                settings_key,
                "api/homesdata",
                {
                    "home_id": home_id,
                    "detailed_config": True,
                    "app_type": APP_TYPE,
                    "app_identifier": APP_IDENTIFIER,
                },
                home_id,
            )
            if found is not None:
                self._settings[home_id] = found
                self._next[settings_key] = time.monotonic() + SETTINGS_INTERVAL

        model_key = ("model", home_id)
        if self._due(model_key):
            model = await self._read_house_model(model_key)
            if model is not None:
                self._models[home_id] = model
                self._next[model_key] = time.monotonic() + SETTINGS_INTERVAL

        merged: dict[str, dict[str, Any]] = {}
        settings = self._settings.get(home_id) or {}
        for source in (settings, self._models.get(home_id)):
            for module_id, module in (source or {}).items():
                merged.setdefault(module_id, {}).update(module)

        for module_id, module in settings.items():
            gateway_id = module.get("bridge")
            if module.get("type") == DEVICE_TYPE_THERMOSTAT and gateway_id in merged:
                merged[gateway_id].update(await self._read_heating_day(gateway_id, module_id))

        for module in merged.values():
            # The name MigoHeatingCurveNumber already looks for (app value x 10).
            if isinstance(slope := module.get("heating_curve_slope"), int | float) and not isinstance(slope, bool):
                module["heating_curve"] = slope
        return merged

    async def _read_heating_day(self, gateway_id: str, thermostat_id: str) -> dict[str, Any]:
        """Return the newest requested flow temperature and today's burner runs.

        flow_setpoint is an undocumented getmeasure type, found on a live
        account. The samples are 10 minutes apart; 0 means no heating request.
        """
        key = ("flow", gateway_id)
        if not self._due(key):
            return {}
        now = int(time.time())
        midnight = int(dt_util.start_of_local_day().timestamp())
        try:
            response = await self._api.get_measure(
                device_id=gateway_id,
                module_id=thermostat_id,
                scale="5min",
                measure_types=["flow_setpoint", "boileron"],
                date_begin=min(midnight, now - FLOW_MAX_AGE),
            )
        except _READ_ERRORS as err:
            _LOGGER.debug("Reading the heating samples failed: %s", err)
            self._next[key] = time.monotonic() + FLOW_RETRY_INTERVAL
            return {}
        rows = measure_rows(response.get("body") if isinstance(response, dict) else None)
        recent = [row[0] for stamp, row in rows if stamp >= now - FLOW_MAX_AGE and _is_number(row[0])]
        return {
            "flow_setpoint": float(recent[-1]) if recent else None,
            **burner_runs([(stamp, row) for stamp, row in rows if stamp >= midnight]),
        }

    async def _read_house_model(self, key: tuple[str, str]) -> dict[str, dict[str, Any]] | None:
        """Return the learned house model and boiler flags per gateway id."""
        try:
            response = await self._api._api_request(
                f"{API_BASE_URL}/api/getthermostatsdata",
                {"device_type": DEVICE_TYPE_GATEWAY, "data_amount": "full"},
                use_json=False,
            )
        except _READ_ERRORS as err:
            _LOGGER.debug("Reading the house model failed: %s", err)
            self._next[key] = time.monotonic() + RETRY_INTERVAL
            return None

        body = response.get("body") if isinstance(response, dict) else None
        devices = body.get("devices") if isinstance(body, dict) else None
        result: dict[str, dict[str, Any]] = {}
        for device in devices if isinstance(devices, list) else []:
            if not isinstance(device, dict) or not isinstance(device.get("_id"), str):
                continue
            fields: dict[str, Any] = {"house_model_time": device.get("house_model_compute_published")}
            status = device.get("ebus_status")
            if isinstance(status, dict):
                fields["ebus_refill_water"] = status.get("refill_water")
                fields["ebus_maintenance"] = status.get("maintenance_status")
            models = device.get("house_models")
            for model in models.values() if isinstance(models, dict) else ():
                pid = model.get("pid_algo") if isinstance(model, dict) else None
                if isinstance(pid, dict):
                    fields.update({f"house_model_{name}": pid.get(name) for name in ("gain", "ti", "td")})
            fields.update(_curve_fields(device))
            result[device["_id"]] = fields
        return result

    def _due(self, key: tuple[str, str]) -> bool:
        return time.monotonic() >= self._next.get(key, 0.0)

    async def _read(
        self, key: tuple[str, str], path: str, data: dict[str, Any], home_id: str
    ) -> dict[str, dict[str, Any]] | None:
        """Return module id -> module payload, or None when the read failed."""
        try:
            response = await self._api._api_request(f"{API_BASE_URL}/{path}", data)
        except _READ_ERRORS as err:
            _LOGGER.debug("Optional read %s failed: %s", path, err)
            self._next[key] = time.monotonic() + RETRY_INTERVAL
            return None

        body = response.get("body")
        body = body if isinstance(body, dict) else {}
        homes = [body.get("home"), *(body.get("homes") or [])]
        return {
            module["id"]: module
            for home in homes
            if isinstance(home, dict) and home.get("id", home_id) == home_id
            for module in home.get("modules") or []
            if isinstance(module, dict) and isinstance(module.get("id"), str)
        }


def _curve(value: Any) -> float | None:
    number = safe_float(value)
    return None if number is None else round(number / 10, 1)


def _hysteresis(value: Any) -> float | None:
    number = safe_float(value)
    return None if number is None else round((number + 1) / 10, 1)


def _timestamp(value: Any) -> datetime | None:
    number = safe_float(value)
    return datetime.fromtimestamp(number, tz=UTC) if number else None


def _hours(value: Any) -> float | None:
    number = safe_float(value)
    return None if number is None else round(number / 3600, 1)


def setup_extra_sensors(
    entry: MigoConfigEntry,
    coordinator: MigoDataUpdateCoordinator,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create a sensor for every extra field a gateway or thermostat reports."""
    # Imported here: sensor.py itself imports this module.
    from .entity_setup import register_dynamic_entities
    from .sensor import (
        MigoGatewaySensor,
        MigoSensorEntityDescription,
        MigoThermostatSensor,
    )

    polish = coordinator.hass.config.language == "pl"

    def _t(english: str, polish_text: str) -> str:
        return polish_text if polish else english

    def _yes_no(value: Any) -> str | None:
        return (_t("yes", "tak") if value else _t("no", "nie")) if isinstance(value, bool) else None

    algorithms = {
        "simple_algo": _t("Basic (hysteresis)", "Podstawowy (histereza)"),
        "pid_algo": _t("Advanced (PID)", "Zaawansowany (PID)"),
    }
    heating_types = {"subfloor": _t("Underfloor", "Podłogowe"), "radiator": _t("Radiators", "Grzejniki")}

    def _describe(field: str, name: str, **kwargs: Any) -> MigoSensorEntityDescription:
        return MigoSensorEntityDescription(
            key=field, data_key=field, unique_id_key=f"extra_{field}", name=name, **kwargs
        )

    diagnostic = EntityCategory.DIAGNOSTIC
    measurement = SensorStateClass.MEASUREMENT
    descriptions = {
        description.data_key: description
        for description in (
            _describe(
                "water_pressure",
                _t("Water pressure", "Ciśnienie wody"),
                device_class=SensorDeviceClass.PRESSURE,
                state_class=measurement,
                native_unit_of_measurement=UnitOfPressure.BAR,
                value_fn=safe_float,
                suggested_display_precision=1,
            ),
            _describe(
                "flow_setpoint",
                _t("Requested flow temperature", "Żądane zasilanie"),
                device_class=SensorDeviceClass.TEMPERATURE,
                state_class=measurement,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                value_fn=safe_float,
                suggested_display_precision=1,
            ),
            _describe(
                "burner_runs_today",
                _t("Heating runs today", "Włączenia grzania dziś"),
                state_class=SensorStateClass.TOTAL_INCREASING,
                icon="mdi:fire-circle",
            ),
            _describe(
                "burner_short_runs_today",
                _t("Short heating runs today", "Krótkie włączenia dziś"),
                state_class=SensorStateClass.TOTAL_INCREASING,
                icon="mdi:fire-alert",
            ),
            _describe(
                "burner_run_average",
                _t("Average heating run today", "Średni czas włączenia dziś"),
                state_class=measurement,
                native_unit_of_measurement=UnitOfTime.MINUTES,
                icon="mdi:timer-outline",
            ),
            _describe(
                "house_curve_flow",
                _t("Flow temperature from curve", "Zasilanie z krzywej"),
                device_class=SensorDeviceClass.TEMPERATURE,
                state_class=measurement,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                value_fn=safe_float,
                suggested_display_precision=1,
            ),
            _describe(
                "house_curve_max",
                _t("Maximum flow temperature from curve", "Najwyższe zasilanie z krzywej"),
                device_class=SensorDeviceClass.TEMPERATURE,
                state_class=measurement,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                value_fn=safe_float,
                suggested_display_precision=1,
            ),
            _describe(
                "house_curve_shift",
                _t("Heating curve shift", "Przesunięcie krzywej"),
                state_class=measurement,
                native_unit_of_measurement="K",
                suggested_display_precision=1,
                value_fn=safe_float,
                icon="mdi:arrow-up-down",
            ),
            _describe(
                "house_lag_up",
                _t("House model heating lag", "Model domu – opóźnienie nagrzewania"),
                state_class=measurement,
                value_fn=safe_float,
                icon="mdi:timer-sand",
            ),
            _describe(
                "house_lag_down",
                _t("House model cooling lag", "Model domu – opóźnienie stygnięcia"),
                state_class=measurement,
                value_fn=safe_float,
                icon="mdi:timer-sand-complete",
            ),
            _describe(
                "house_tau",
                _t("House model time constant", "Model domu – stała czasowa"),
                state_class=measurement,
                native_unit_of_measurement=UnitOfTime.HOURS,
                suggested_display_precision=0,
                value_fn=_hours,
                icon="mdi:home-thermometer",
            ),
            _describe(
                "house_model_gain",
                _t("House model gain", "Model domu – wzmocnienie"),
                state_class=measurement,
                value_fn=safe_float,
                icon="mdi:home-analytics",
            ),
            _describe(
                "house_model_ti",
                _t("House model integral time", "Model domu – czas całkowania"),
                state_class=measurement,
                value_fn=safe_float,
                icon="mdi:home-clock",
            ),
            _describe(
                "house_model_td",
                _t("House model derivative time", "Model domu – czas wyprzedzenia"),
                state_class=measurement,
                value_fn=safe_float,
                icon="mdi:home-clock-outline",
            ),
            _describe(
                "house_model_time",
                _t("House model last computed", "Model domu – ostatnie przeliczenie"),
                device_class=SensorDeviceClass.TIMESTAMP,
                value_fn=_timestamp,
            ),
            _describe(
                "ebus_refill_water",
                _t("Boiler asks for water refill", "Kocioł prosi o dolanie wody"),
                value_fn=_yes_no,
                icon="mdi:water-alert",
            ),
            _describe(
                "ebus_maintenance",
                _t("Boiler reports maintenance due", "Kocioł zgłasza przegląd"),
                value_fn=_yes_no,
                icon="mdi:wrench-clock",
            ),
            _describe(
                "heating_curve_slope",
                _t("Heating curve slope (reading)", "Krzywa grzewcza (odczyt)"),
                state_class=measurement,
                value_fn=_curve,
                icon="mdi:chart-bell-curve",
                suggested_display_precision=1,
            ),
            _describe(
                "therm_heating_algorithm",
                _t("Heating algorithm", "Algorytm grzania"),
                entity_category=diagnostic,
                value_fn=lambda v: algorithms.get(v, v),
                icon="mdi:brain",
            ),
            _describe(
                "therm_heating_type",
                _t("Heating type", "Rodzaj ogrzewania"),
                entity_category=diagnostic,
                value_fn=lambda v: heating_types.get(v, v),
                icon="mdi:heating-coil",
            ),
            _describe(
                "simple_heating_algo_deadband",
                _t("Hysteresis (reading)", "Histereza (odczyt)"),
                entity_category=diagnostic,
                native_unit_of_measurement="°C",
                value_fn=_hysteresis,
                icon="mdi:arrow-expand-vertical",
            ),
            _describe(
                "pid_algo_period",
                _t("Controller period", "Okres regulatora"),
                entity_category=diagnostic,
                value_fn=safe_float,
                icon="mdi:timer-cog-outline",
            ),
        )
    }

    def _present() -> list[str]:
        return [
            f"{device_id}|{field}"
            for device_type in (DEVICE_TYPE_GATEWAY, DEVICE_TYPE_THERMOSTAT)
            for device_id in get_devices_by_type(coordinator, device_type)
            for field in descriptions
            if coordinator.devices.get(device_id, {}).get(field) is not None
        ]

    def _create(composite: str) -> list[Any]:
        device_id, _, field = composite.rpartition("|")
        is_gateway = coordinator.devices.get(device_id, {}).get("type") == DEVICE_TYPE_GATEWAY
        entity_class = MigoGatewaySensor if is_gateway else MigoThermostatSensor
        return [entity_class(coordinator=coordinator, device_id=device_id, description=descriptions[field])]

    register_dynamic_entities(entry, coordinator, async_add_entities, get_current_ids=_present, create_entities=_create)
