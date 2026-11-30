"""Open-Meteo forecast and geocoding clients with Valkey JSON cache-aside.

Open-Meteo (https://open-meteo.com) needs no API key. Its free API is for
non-commercial use; the weather data is licensed CC BY 4.0
("Weather data by Open-Meteo.com").
"""

from importlib import import_module

__all__ = [
    "OpenMeteoClient",
    "OpenMeteoError",
    "OpenMeteoGeocodingClient",
    "describe_weather_code",
]


def __getattr__(name: str):
    modules = {
        "OpenMeteoClient": ".client",
        "OpenMeteoError": ".client",
        "describe_weather_code": ".client",
        "OpenMeteoGeocodingClient": ".geocoding",
    }
    if name not in modules:
        raise AttributeError(name)
    value = getattr(import_module(modules[name], __name__), name)
    globals()[name] = value
    return value
