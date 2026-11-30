"""Translate normalized intents into Open-Meteo forecast requests."""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from open_meteo_api.client import OpenMeteoClient, describe_weather_code

from .models import WeatherIntent


class WeatherProvider(Protocol):
    @property
    def is_configured(self) -> bool: ...

    @property
    def response_cache_enabled(self) -> bool: ...

    def fetch(self, intent: WeatherIntent) -> dict[str, Any]: ...


CURRENT_FIELDS = "temperature_2m,relative_humidity_2m,precipitation_probability,cloud_cover,weather_code"
HOURLY_FIELDS = CURRENT_FIELDS
DAILY_FIELDS = (
    "weather_code,temperature_2m_max,temperature_2m_min,"
    "precipitation_probability_max,relative_humidity_2m_mean,cloud_cover_mean"
)
KELVIN_OFFSET = 273.15


class OpenMeteoWeatherProvider:
    """Fetch Open-Meteo forecasts and trim them to an intent's time window.

    Each record uses the field names the interpreter reads: dt (unix time),
    temp (a number, or min/max for a day), humidity and clouds in percent,
    pop as a fraction from 0 to 1,
    and weather, a list holding one description.
    """

    def __init__(self, client: OpenMeteoClient) -> None:
        self.client = client

    @property
    def is_configured(self) -> bool:
        return self.client.is_configured

    @property
    def response_cache_enabled(self) -> bool:
        return self.client.cache_enabled

    def fetch(self, intent: WeatherIntent) -> dict[str, Any]:
        params: dict[str, Any] = {
            "latitude": intent.location.latitude,
            "longitude": intent.location.longitude,
            "timezone": intent.location.timezone,
            "timeformat": "unixtime",
        }
        if intent.units == "imperial":
            params["temperature_unit"] = "fahrenheit"
        if intent.granularity == "current":
            params["current"] = CURRENT_FIELDS
            payload = self.client.forecast(params)
            current = payload.get("current") if isinstance(payload, dict) else None
            records = [self._record(current, intent.units)] if isinstance(current, dict) else []
            return {"endpoint": "forecast/current", "records": records, "record_count": len(records)}

        section = "hourly" if intent.granularity == "hourly" else "daily"
        params[section] = HOURLY_FIELDS if section == "hourly" else DAILY_FIELDS
        local = ZoneInfo(intent.location.timezone)
        params["start_date"] = intent.start_at.astimezone(local).date().isoformat()
        params["end_date"] = (intent.end_at.astimezone(local) - timedelta(seconds=1)).date().isoformat()
        payload = self.client.forecast(params)
        return self._filter(payload, section, intent)

    @classmethod
    def _filter(cls, payload: Any, section: str, intent: WeatherIntent) -> dict[str, Any]:
        endpoint = f"forecast/{section}"
        columns = payload.get(section) if isinstance(payload, dict) else None
        if not isinstance(columns, dict) or not isinstance(columns.get("time"), list):
            return {"endpoint": endpoint, "records": [], "record_count": 0, "upstream_payload": payload}

        start_utc = intent.start_at.astimezone(UTC).timestamp()
        end_utc = intent.end_at.astimezone(UTC).timestamp()
        records = []
        for index, timestamp in enumerate(columns["time"]):
            if not isinstance(timestamp, (int, float)) or not start_utc <= timestamp < end_utc:
                continue
            row = {name: values[index] for name, values in columns.items()
                   if isinstance(values, list) and index < len(values)}
            records.append(cls._record(row, intent.units))

        metadata = {key: value for key, value in payload.items() if key != section}
        return {"endpoint": endpoint, "records": records, "record_count": len(records),
                "upstream_metadata": metadata}

    @classmethod
    def _record(cls, row: dict[str, Any], units: str) -> dict[str, Any]:
        record: dict[str, Any] = {"dt": row.get("time")}
        if "temperature_2m" in row:
            record["temp"] = cls._temperature(row["temperature_2m"], units)
        elif "temperature_2m_max" in row or "temperature_2m_min" in row:
            record["temp"] = {
                "min": cls._temperature(row.get("temperature_2m_min"), units),
                "max": cls._temperature(row.get("temperature_2m_max"), units),
            }
        for target, sources in (
            ("humidity", ("relative_humidity_2m", "relative_humidity_2m_mean")),
            ("pop", ("precipitation_probability", "precipitation_probability_max")),
            ("clouds", ("cloud_cover", "cloud_cover_mean")),
        ):
            value = next((row[name] for name in sources if row.get(name) is not None), None)
            if value is not None:
                # Open-Meteo sends percent; the interpreter reads pop as a fraction from 0 to 1.
                record[target] = value / 100 if target == "pop" else value
        description = describe_weather_code(row.get("weather_code"))
        if description:
            record["weather"] = [{"description": description}]
        return record

    @staticmethod
    def _temperature(value: Any, units: str) -> Any:
        """Open-Meteo returns celsius or fahrenheit; the standard unit system is kelvin."""
        if units == "standard" and isinstance(value, (int, float)):
            return round(value + KELVIN_OFFSET, 2)
        return value
