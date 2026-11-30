Runnable native GLIDE reference for the GenAI weather workshop. Python 3.13 and
uv are required. The application reads weather from Open-Meteo, which needs no
API key, and caches it with exact prompt pointers and FLOAT32 semantic vectors
in Valkey JSON and Search.

```bash
uv sync --locked
uv run python setup_env.py
```

For an existing workshop service, use its native password and endpoint. For a
local server:

```bash
docker compose up -d --wait
docker compose exec -T valkey valkey-cli PING
uv run python -m cache_me_if_you_can_genai
```

On a provisioned workshop instance, skip `docker compose up`: the instance
already runs an authenticated `valkey-bundle` on `127.0.0.1:16379`, and
`setup_env.py` copies its password from `~/workshop/.valkey.env`. Starting this
Compose file there would fail because the port is taken.

The Compose file publishes the bundle on `127.0.0.1:${VALKEY_BUNDLE_PORT:-16379}`.
If port 16379 is already in use locally, set `VALKEY_BUNDLE_PORT` in `.env` and
point the application at the same port with `VALKEY_PORT`.

The public lab API listens on loopback port 5001 by default. Cache clearing is disabled by default. Each client is owned by
`ValkeyClientManager`; its process shutdown hook closes the connection. Logging
and startup output use Rich. Models load lazily on the first embedding request.

Source models, HTTP clients, normalization, and interpretation were adapted from
the `opensource-for-valkey/valkey-workshops-code` project. The native
GLIDE client and module-command migration lives in this repository. Upstream does not currently publish a repository license file; this attribution makes no additional license claim.

`setup_env.py` preserves a configured password, then uses an exported password or
a provisioned `.valkey.env` found beside the private environment, in an ancestor,
or under `~/workshop`. `WORKSHOP_CREDENTIALS_FILE` can select the credential file
explicitly. A random local password is generated only when none is available.

## Weather data

Forecasts and place names come from the [Open-Meteo](https://open-meteo.com)
forecast and geocoding APIs (`open_meteo_api`). Weather data by Open-Meteo.com,
licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The free API
is for non-commercial use and has fair-use limits; see the
[Open-Meteo terms](https://open-meteo.com/en/terms). The `openweathermap_api`
package is kept for its Valkey JSON cache (`openweathermap_api.cache`), which
both clients use, and for its OpenWeatherMap client, which needs a key.
