"""Offline checks for the Open-Meteo clients and the weather provider."""

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cache_me_if_you_can_genai.interpreter import ProseWeatherInterpreter
from cache_me_if_you_can_genai.models import Location, WeatherIntent
from cache_me_if_you_can_genai.weather import OpenMeteoWeatherProvider
from open_meteo_api.client import OpenMeteoClient, OpenMeteoError
from open_meteo_api.geocoding import OpenMeteoGeocodingClient

BUENOS_AIRES = Location("buenos-aires", "Buenos Aires", "AR", -34.6037, -58.3816,
                        "America/Argentina/Buenos_Aires", ("buenos aires",))
LOCAL = ZoneInfo(BUENOS_AIRES.timezone)
DAY = datetime(2026, 11, 30, tzinfo=LOCAL)


class Response:
    def __init__(self, payload, status_code=200):
        self.payload, self.status_code = payload, status_code

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self.payload


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params, timeout):
        self.calls.append(params)
        return self.responses.pop(0)


class MemoryCache:
    def __init__(self):
        self.items = {}

    def get(self, key):
        return self.items.get(key)

    def set(self, key, payload):
        self.items[key] = payload


def intent(granularity, units="metric", days=1):
    start = DAY if granularity != "current" else DAY.replace(hour=10)
    end = start + (timedelta(days=days) if granularity != "current" else timedelta(hours=1))
    return WeatherIntent("q", "q", BUENOS_AIRES, start, end, granularity, "today", units)


DAILY = {"daily": {
    "time": [int(DAY.timestamp()), int((DAY + timedelta(days=1)).timestamp())],
    "weather_code": [95, 3], "temperature_2m_max": [28.3, 30.0], "temperature_2m_min": [20.8, 21.0],
    "precipitation_probability_max": [66, 10], "relative_humidity_2m_mean": [69, 50],
    "cloud_cover_mean": [84, 30]}}


def test_daily_records_use_the_interpreter_fields():
    session = Session(Response(DAILY))
    provider = OpenMeteoWeatherProvider(OpenMeteoClient(session=session))
    weather = provider.fetch(intent("daily"))
    params = session.calls[0]
    assert (params["start_date"], params["end_date"]) == ("2026-11-30", "2026-11-30")
    assert "temperature_unit" not in params and params["timezone"] == BUENOS_AIRES.timezone
    assert weather["record_count"] == 1
    assert weather["records"][0] == {"dt": int(DAY.timestamp()), "temp": {"min": 20.8, "max": 28.3},
                                     "humidity": 69, "pop": 0.66, "clouds": 84,
                                     "weather": [{"description": "thunderstorm"}]}
    reply = ProseWeatherInterpreter().interpret(intent("daily"), weather)
    assert "stormy" in reply and "at 28.3 degrees Celsius" in reply and "66 percent" in reply


def test_units_map_to_fahrenheit_and_kelvin():
    session = Session(Response(DAILY), Response(DAILY))
    provider = OpenMeteoWeatherProvider(OpenMeteoClient(session=session))
    provider.fetch(intent("daily", "imperial"))
    assert session.calls[0]["temperature_unit"] == "fahrenheit"
    kelvin = provider.fetch(intent("daily", "standard"))["records"][0]["temp"]
    assert kelvin == {"min": 293.95, "max": 301.45}


def test_current_weather_is_one_record():
    payload = {"current": {"time": 1, "temperature_2m": 25.8, "relative_humidity_2m": 60,
                           "precipitation_probability": 0, "cloud_cover": 0, "weather_code": 0}}
    session = Session(Response(payload))
    weather = OpenMeteoWeatherProvider(OpenMeteoClient(session=session)).fetch(intent("current"))
    assert "current" in session.calls[0] and "start_date" not in session.calls[0]
    assert weather["records"] == [{"dt": 1, "temp": 25.8, "humidity": 60, "pop": 0.0, "clouds": 0,
                                   "weather": [{"description": "clear sky"}]}]


def test_forecast_is_read_from_the_cache_after_the_first_call():
    cache = MemoryCache()
    session = Session(Response(DAILY))
    client = OpenMeteoClient(session=session, cache=cache)
    params = {"latitude": -34.6037, "longitude": -58.3816, "daily": "weather_code"}
    assert client.forecast(params) == client.forecast(params) == DAILY
    assert len(session.calls) == 1
    (key,) = cache.items
    assert key.startswith("openmeteo:v1:cache:v1:response:forecast:location:{-34.6037,-58.3816}:query:")


def test_upstream_errors_are_reported():
    session = Session(Response({"error": True, "reason": "bad"}, status_code=400))
    with pytest.raises(OpenMeteoError) as error:
        OpenMeteoClient(session=session).forecast({"latitude": 0, "longitude": 0})
    assert error.value.status_code == 400


def test_geocoding_filters_by_the_part_after_the_comma():
    results = {"results": [
        {"name": "Paris", "latitude": 33.66, "longitude": -95.55, "country_code": "US",
         "country": "United States", "admin1": "Texas", "timezone": "America/Chicago"},
        {"name": "Paris", "latitude": 48.85, "longitude": 2.35, "country_code": "FR",
         "country": "France", "admin1": "Île-de-France", "timezone": "Europe/Paris"}]}
    session = Session(Response(results))
    matches = OpenMeteoGeocodingClient(session=session).search("Paris, France")
    assert session.calls[0]["name"] == "Paris"
    assert [(match["country"], match["lat"]) for match in matches] == [("FR", 48.85)]
