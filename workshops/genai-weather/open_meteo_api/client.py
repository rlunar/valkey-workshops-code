"""HTTP client for the Open-Meteo forecast API, with Valkey JSON cache-aside."""

from __future__ import annotations

import logging
from typing import Any

import requests
from openweathermap_api.cache import ResponseCache, build_cache_key

DEFAULT_BASE_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_CACHE_KEY_PREFIX = "openmeteo:v1:cache:v1:response"
LOGGER = logging.getLogger(__name__)

# WMO weather interpretation codes, as documented by Open-Meteo.
WEATHER_CODES = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow fall",
    73: "moderate snow fall",
    75: "heavy snow fall",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


def describe_weather_code(code: Any) -> str | None:
    """The text for a WMO weather code, or None when the code is missing or unknown."""
    try:
        return WEATHER_CODES.get(int(code))
    except (TypeError, ValueError):
        return None


class OpenMeteoError(Exception):
    """An error that can be returned safely by the local API."""

    def __init__(self, message: str, *, status_code: int = 502, details: Any | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details


class OpenMeteoClient:
    """Client for the Open-Meteo forecast API. No API key is needed."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 10.0,
        session: requests.Session | None = None,
        cache: ResponseCache | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero")
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self.cache = cache

    @property
    def is_configured(self) -> bool:
        return True

    @property
    def cache_enabled(self) -> bool:
        return self.cache is not None

    def forecast(self, params: dict[str, Any]) -> Any:
        """GET /v1/forecast: read the raw JSON from Valkey first, from Open-Meteo on a miss."""
        request_params = {key: value for key, value in params.items() if value is not None}
        cache_key: str | None = None
        if self.cache is not None:
            try:
                # lat/lon in the key identity put the coordinates in the key name, as for the other weather caches.
                identity = {{"latitude": "lat", "longitude": "lon"}.get(key, key): value for key, value in request_params.items()}
                cache_key = build_cache_key("forecast", identity, key_prefix=FORECAST_CACHE_KEY_PREFIX)
                cached_payload = self.cache.get(cache_key)
                if cached_payload is not None:
                    return cached_payload
            except Exception as error:
                LOGGER.warning("Open-Meteo cache read failed; using upstream (%s)", type(error).__name__)
        try:
            response = self.session.get(self.base_url, params=request_params, timeout=self.timeout_seconds)
        except requests.RequestException as error:
            raise OpenMeteoError("Unable to reach Open-Meteo", status_code=502) from error
        try:
            payload = response.json()
        except ValueError as error:
            raise OpenMeteoError("Open-Meteo returned an invalid response", status_code=502,
                                 details={"upstream_status": response.status_code}) from error
        if not response.ok:
            status_code = response.status_code if response.status_code < 500 else 502
            raise OpenMeteoError("Open-Meteo request failed", status_code=status_code,
                                 details={"upstream_status": response.status_code, "upstream_error": payload})
        if self.cache is not None and cache_key is not None:
            try:
                self.cache.set(cache_key, payload)
            except Exception as error:
                LOGGER.warning("Open-Meteo cache write failed; returning upstream response (%s)", type(error).__name__)
        return payload
