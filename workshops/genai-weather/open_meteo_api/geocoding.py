"""Open-Meteo geocoding client with cache-aside support.

Open-Meteo searches place names only, so "Paris, France" is searched as "Paris"
and the part after the comma picks the match by country or region.
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from openweathermap_api.cache import ResponseCache, build_cache_key

from .client import OpenMeteoError

LOGGER = logging.getLogger(__name__)
DEFAULT_GEOCODING_BASE_URL = "https://geocoding-api.open-meteo.com/v1/search"
GEOCODING_CACHE_KEY_PREFIX = "openmeteo:geocoding:v1:cache:v1:response"


class OpenMeteoGeocodingClient:
    """Resolve worldwide place names through the Open-Meteo geocoding API."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_GEOCODING_BASE_URL,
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

    def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Matching places, best first, as dicts with name, lat, lon, country, state and timezone."""
        query = " ".join(query.split())
        if not query:
            raise OpenMeteoError("A city name is required", status_code=400)
        if not 1 <= limit <= 5:
            raise ValueError("limit must be between 1 and 5")
        name, _, qualifier = (part.strip() for part in query.partition(","))
        matches = self._search_name(name)
        if qualifier:
            matches = [match for match in matches if self._matches(match, qualifier)]
        return matches[:limit]

    def _search_name(self, name: str) -> list[dict[str, Any]]:
        request_params: dict[str, Any] = {"name": name, "count": 10, "language": "en", "format": "json"}
        cache_key: str | None = None
        if self.cache is not None:
            try:
                cache_key = build_cache_key("search", request_params, key_prefix=GEOCODING_CACHE_KEY_PREFIX)
                cached_payload = self.cache.get(cache_key)
                if cached_payload is not None:
                    return self._validate_payload(cached_payload)
            except Exception as error:
                LOGGER.warning("Open-Meteo geocoding cache read failed; using upstream (%s)", type(error).__name__)
        try:
            response = self.session.get(self.base_url, params=request_params, timeout=self.timeout_seconds)
        except requests.RequestException as error:
            raise OpenMeteoError("Unable to reach Open-Meteo geocoding", status_code=502) from error
        try:
            payload = response.json()
        except ValueError as error:
            raise OpenMeteoError("Open-Meteo geocoding returned an invalid response", status_code=502,
                                 details={"upstream_status": response.status_code}) from error
        if not response.ok:
            status_code = response.status_code if response.status_code < 500 else 502
            raise OpenMeteoError("Open-Meteo geocoding request failed", status_code=status_code,
                                 details={"upstream_status": response.status_code})
        locations = [self._location(result) for result in payload.get("results", []) if isinstance(result, dict)]
        locations = self._validate_payload([location for location in locations if location])
        if self.cache is not None and cache_key is not None:
            try:
                self.cache.set(cache_key, locations)
            except Exception as error:
                LOGGER.warning("Open-Meteo geocoding cache write failed; returning upstream response (%s)",
                               type(error).__name__)
        return locations

    @staticmethod
    def _location(result: dict[str, Any]) -> dict[str, Any] | None:
        """One Open-Meteo result in the shape the location resolver reads."""
        if not all(key in result for key in ("name", "latitude", "longitude", "country_code")):
            return None
        return {
            "name": result["name"],
            "lat": result["latitude"],
            "lon": result["longitude"],
            "country": result["country_code"],
            "country_name": result.get("country"),
            "state": result.get("admin1"),
            "timezone": result.get("timezone"),
        }

    @staticmethod
    def _matches(match: dict[str, Any], qualifier: str) -> bool:
        wanted = qualifier.casefold()
        values = (match.get("country"), match.get("country_name"), match.get("state"))
        return any(isinstance(value, str) and value.casefold() == wanted for value in values)

    @staticmethod
    def _validate_payload(payload: Any) -> list[dict[str, Any]]:
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            raise OpenMeteoError("Open-Meteo geocoding returned an invalid response", status_code=502)
        return payload
