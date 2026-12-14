# WYW — Weather is your Weather

**Project documents:** [`SPEC.md`](SPEC.md) (requirements and decisions) · [`NOTES.md`](NOTES.md) (current state,
decisions and how to resume) · [`PLAN.md`](PLAN.md) (next phases, step by step).

## Purpose
A web tool that calculates the **wet bulb temperature** for any city from real-time weather data, and shows a
**7-day forecast** with relative humidity and high/low pressure systems. For Brazilian cities it also shows the
**official INMET weather alerts**.

The wet bulb temperature is an important measure for assessing thermal comfort and heat stress — above ~35 °C
the human body can no longer cool itself (Sherwood & Huber, 2010).

## Features
- **Current conditions**: temperature, feels-like, relative humidity, dew point, sea-level pressure, wind and gusts.
- **Risk to life** in the next 3 hours (`SPEC.md`, section 4): heat, wet bulb temperature, thunderstorms, strong
  wind and tornado indicators; two of them in the same hour (or a tornado) show a red "Risk to your life!" banner.
  Shared test cases in `spec/risk-cases.json`. It does not replace alerts from the authorities and Civil Defense.
- **Wet bulb temperature** (Stull, 2011) with heat-stress risk levels, now and as a daily maximum in the forecast.
- **7-day forecast**: min/max temperature, mean/min/max relative humidity, rain amount, maximum wind and gusts.
- **Search** by city (`Santa Maria, RS`) or by street address (`Av. Ipiranga 6681, Porto Alegre`).
- **Pressure index**: **A** high pressure (≥ 1020 hPa), **B** low pressure (≤ 1008 hPa), and trend vs. the previous day.
- **INMET alerts** (Brazil only), matched to the city by IBGE code (with a fallback to the alert polygon):
  today's alerts appear in the "Now" card with their severity tag; alerts for other days appear as icons on that
  day of the forecast. Hovering (or tapping) an icon opens a tooltip with severity, period, risks and instructions.
- **Tornado alert** for the next 7 days: high or moderate tornado potential (CAPE, lifted index and wind shear from
  Open-Meteo) by day and time, with an icon on the day and a "Tornado potential" tile in the forecast.
- **Installable web app** (PWA) for phones while the Android app is not available: manifest, service worker and an
  "Install the app" card (Android/desktop prompt, iPhone instructions). Forecast and risk are never cached offline.
- Responsive layout that uses the full width on desktops (current conditions and forecast side by side from 1200 px).
- Design system of J. de Rossi Molina (v4.1.0, `derossimolina/design-system`), **jeronimo molina** brand: dark theme
  as base, Manrope/Inter/JetBrains Mono, Lucide icons and the brand logo in the footer. Blue and red are used only
  for temperatures and alerts.
- "About wet bulb" page (`/sobre-bulbo-umido`), linked from the footer, with the risk levels table. The footer
  also links the company site (jeronimo.caxias.br) and the brand's social media.
- Interface in English, Portuguese and Spanish.

## Data sources
| Data | Source | Key required |
|------|--------|--------------|
| Forecast and current weather | [MET Norway](https://api.met.no/weatherapi/locationforecast/2.0/documentation) — Locationforecast 2.0 (CC BY 4.0) | No (identifying User-Agent) |
| City search | [Open-Meteo Geocoding](https://open-meteo.com/en/docs/geocoding-api) (GeoNames) | No |
| Wind gusts and tornado potential (CAPE, lifted index, upper-level wind) | [Open-Meteo Forecast](https://open-meteo.com/), **called by the browser** | No |
| Address search | [Nominatim](https://nominatim.org/) (OpenStreetMap), **called by the browser** | No |
| Official alerts | [INMET](https://avisos.inmet.gov.br) — `apiprevmet3.inmet.gov.br/avisos/ativos` | No |
| Municipality codes | [IBGE](https://servicodados.ibge.gov.br/api/docs/localidades) (bundled in `app/data/`) | No |
| Icons | [Lucide](https://lucide.dev) 0.460.0 (ISC) and [Simple Icons](https://simpleicons.org) 13.21.0 (CC0), bundled as `app/static/icons.svg` | No |

The server never calls the Open-Meteo forecast or Nominatim: both limit requests per IP, and on Render's free plan
the outbound IP is shared with other services, which caused `429 Too Many Requests` errors in production. The
browser calls them from the visitor's own IP (`app/static/wyw.js`) and recomputes the risk level with the
JavaScript engine (`app/static/risk.js`). The server only receives rounded coordinates (about 1 km), never the
street address. INMET station data (which has measured gusts) requires an access token and is not used.

## Project structure
```
app/
  __init__.py          # create_app() factory, Babel setup
  config.py            # settings (SECRET_KEY from environment)
  routes.py            # web routes
  meteo/               # pure calculations: wet bulb, pressure index, WMO weather codes
  services/            # external APIs: geocoding, forecast (MET Norway), INMET alerts, HTTP/cache helpers
  data/                # bundled IBGE municipality table
  templates/           # base.html, index.html and partials/
  static/              # CSS, JS (risk.js, wyw.js), service worker (sw.js), icon sprite, brand logo, PWA icons
  translations/        # pt and es catalogs
scripts/               # manual API check, IBGE table updater, translation helper, icon sprite and PWA icon builders
tests/                 # pytest suite (no network access needed)
wsgi.py                # entry point
```

## How to use
```bash
python -m venv .venv
.venv\Scripts\activate        # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt
python wsgi.py                # http://localhost:5000
```
Search for a city by name; add a country, state or Brazilian UF to disambiguate:
`Paris, FR`, `Moore, Oklahoma`, `Santa Maria, RS`.

In production set a `SECRET_KEY` environment variable and run `gunicorn wsgi:app` (see `Dockerfile`).

### JSON API (widgets and apps)
`GET /api/weather` returns the same data as the page, as JSON, with texts already translated:

```bash
curl "https://bulb-app.onrender.com/api/weather?city=Caxias+do+Sul,+RS&lang=pt"
curl "https://bulb-app.onrender.com/api/weather?city=Caxias+do+Sul&lat=-29.17&lon=-51.18&state=RS&cc=BR"
```

- Place: `city` (same search as the site) or `lat` + `lon` (with `city` as the display name, `state` and `cc` optional).
- Language: `lang=pt|en|es`. Temperatures in °C, wind in km/h.
- Fields: `place`, `current` (temperature, humidity, wet bulb and its level `normal|alert|danger|extreme`),
  `risk` (level `none|attention|life|extreme`, 3-hour window, lines), `alerts` (INMET, Brazil only), `daily` (7 days).
- `risk_complete` is always `false`: gusts and tornado data are fetched by the browser only (SPEC.md C-1), so the
  level here can be milder than the one the page shows.
- Errors: `400 missing_city`, `404 city_not_found`, `503 weather_unavailable`, as `{"error": "..."}`.

### Tests and maintenance
```bash
pytest                                        # unit tests
python scripts/test_api.py "Porto Alegre"     # manual check against the real APIs
pybabel extract -F babel.cfg -k _l -o messages.pot .
pybabel update -i messages.pot -d app/translations
pybabel compile -d app/translations
python scripts/update_ibge_municipios.py      # refresh the IBGE municipality table
```

## Contributing
If you would like to contribute to this project, feel free to open an issue or submit a pull request.
Your feedback and suggestions are always welcome!
