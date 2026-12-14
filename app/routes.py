import datetime
import logging

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from flask_babel import gettext as _

from . import get_locale
from .meteo import wetbulb
from .services import forecast, geocoding, inmet, risk_window
from .services.http import ServiceError

bp = Blueprint("main", __name__)
log = logging.getLogger(__name__)


@bp.route("/", methods=["GET", "POST"])
def index():
    # Mantém compatibilidade com o formulário antigo (POST) redirecionando para GET.
    if request.method == "POST":
        return redirect(url_for("main.index", city=request.form.get("city", "")))

    query = (request.args.get("city") or "").strip()
    has_coordinates = request.args.get("lat") and request.args.get("lon")
    if not query and not has_coordinates:
        return render_template("index.html")

    try:
        if has_coordinates:
            # Busca por endereço: o navegador já geocodificou (SPEC.md REQ-WEB-11)
            city = geocoding.place_from_coordinates(
                request.args["lat"], request.args["lon"], query,
                request.args.get("state", ""), request.args.get("cc", ""))
        else:
            city = geocoding.find_city(query, get_locale())
        weather = forecast.get_weather(city["latitude"], city["longitude"], city["timezone"])
    except (geocoding.CityNotFound, ValueError):
        return render_template("index.html", query=query,
                               error=_("City not found. Try adding the country code, e.g. \"Paris, FR\"."))
    except ServiceError as exc:
        log.exception("Falha ao obter dados meteorológicos")
        return render_template("index.html", query=query,
                               error=_("Weather service unavailable. Please try again later.")), 503

    alerts = _attach_alerts_and_risk(city, weather)
    client = risk_window.client_data(city, weather)
    return render_template("index.html", query=query, city=city, weather=weather, alerts=alerts, client=client)


def _attach_alerts_and_risk(city, weather):
    """Junta os avisos do INMET (só no Brasil) e o risco à vida da janela de 3 horas ao `weather`."""
    alerts = None
    if city["country_code"] == "BR":
        alerts = inmet.get_alerts_for_city(city["name"], city["state"], city["latitude"], city["longitude"])
        # Avisos de hoje ficam no card "Agora"; os dos outros dias, no dia correspondente da previsão
        by_date = inmet.alerts_by_date(alerts["alerts"])
        today = weather["daily"][0]["date"] if weather["daily"] else None
        weather["current"]["alerts"] = by_date.get(today, [])
        for day in weather["daily"][1:]:
            day["alerts"] = by_date.get(day["date"], [])

    # Nível de risco à vida nas próximas 3 horas (SPEC.md seção 4)
    weather["risk"] = risk_window.assess(weather, city["latitude"], city["longitude"],
                                         alerts["alerts"] if alerts else ())
    return alerts


def _json_error(code, status):
    response = jsonify({"error": code})
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/api/weather")
def api_weather():
    """
    Previsão em JSON para widgets e apps (o site, em HTML, continua em "/").

    Lugar: `city=Cidade, UF` (busca pelo servidor) ou `lat` e `lon` (com `city` como nome, `state` e `cc` opcionais).
    Idioma: `lang=pt|en|es`. Textos já vêm traduzidos; temperaturas em °C, vento em km/h.
    O nível de risco é o do servidor: as rajadas e o tornado só entram no navegador (SPEC.md C-1).
    """
    query = (request.args.get("city") or "").strip()
    has_coordinates = request.args.get("lat") and request.args.get("lon")
    if not query and not has_coordinates:
        return _json_error("missing_city", 400)

    try:
        if has_coordinates:
            city = geocoding.place_from_coordinates(
                request.args["lat"], request.args["lon"], query,
                request.args.get("state", ""), request.args.get("cc", ""))
        else:
            city = geocoding.find_city(query, get_locale())
        weather = forecast.get_weather(city["latitude"], city["longitude"], city["timezone"])
    except (geocoding.CityNotFound, ValueError):
        return _json_error("city_not_found", 404)
    except ServiceError:
        log.exception("Falha ao obter dados meteorológicos (API)")
        return _json_error("weather_unavailable", 503)

    alerts = _attach_alerts_and_risk(city, weather)
    response = jsonify(_weather_payload(city, weather, alerts))
    response.headers["Cache-Control"] = "public, max-age=300"
    return response


def _weather_payload(city, weather, alerts):
    """Dicionário só com tipos JSON simples (textos traduzidos já em str, datas em ISO)."""
    current = weather["current"]
    risk = weather.get("risk")
    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "place": {key: city.get(key) for key in ("name", "state", "country_code", "latitude", "longitude", "timezone")},
        "current": {
            "time": current["time"],
            "temperature": current["temperature"],
            "apparent_temperature": current["apparent_temperature"],
            "humidity": current["humidity"],
            "wind_kmh": current["wind_kmh"],
            "condition": str(current["condition"]),
            "icon": current["icon"],
            "wet_bulb": current["wet_bulb"],
            "wet_bulb_level": current["wet_bulb_risk"]["key"],
            "wet_bulb_message": str(current["wet_bulb_risk"]["message"]),
        },
        "risk": {
            "level": risk["level"],
            "window": list(risk["window"]),
            "lines": [str(line) for line in risk["lines"]],
            "recommendation": str(risk["recommendation"]) if risk["recommendation"] else None,
        } if risk else None,
        "risk_complete": False,  # sem rajadas e tornado, que só o navegador consulta (SPEC.md C-1)
        "alerts": [{"event": a["event"], "severity": a["severity"], "start": a["start"], "end": a["end"]}
                   for a in (alerts["alerts"] if alerts else [])],
        "daily": [{
            "date": day["date"].isoformat(),
            "condition": str(day["condition"]),
            "icon": day["icon"],
            "temp_min": day["temp_min"],
            "temp_max": day["temp_max"],
            "humidity_mean": day["humidity_mean"],
            "precipitation": day["precipitation"],
            "wind_max_kmh": day["wind_max_kmh"],
            "wet_bulb_max": day["wet_bulb_max"],
            "wet_bulb_level": day["wet_bulb_risk"]["key"],
        } for day in weather["daily"]],
    }


@bp.route("/healthz")
def healthz():
    # Para o monitoramento: não chama serviços externos (SPEC.md 8.1)
    return "ok", 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}


@bp.route("/sobre-bulbo-umido")
def about_wet_bulb():
    """Página "Sobre bulbo úmido" (link no rodapé): o que é, para que serve e os níveis de risco (SPEC.md 4.3)."""
    levels = [{"key": "normal", "from": None, "to": wetbulb.WET_BULB_LEVELS[-1][0], "message": _("Normal temperature.")}]
    for threshold, key, _color, _icon, message in reversed(wetbulb.WET_BULB_LEVELS):
        levels.append({"key": key, "from": threshold, "to": None, "message": message})
    for level, nxt in zip(levels[1:], levels[2:] + [None]):
        level["to"] = nxt["from"] if nxt else None
    return render_template("wet_bulb.html", levels=levels)


@bp.route("/manifest.webmanifest")
def manifest():
    """Manifesto do app instalável (PWA), no idioma da página: alternativa ao app Android até ele sair."""
    icons = [
        {"src": url_for("static", filename="pwa/icon-192.png"), "sizes": "192x192", "type": "image/png"},
        {"src": url_for("static", filename="pwa/icon-512.png"), "sizes": "512x512", "type": "image/png"},
        {"src": url_for("static", filename="pwa/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png",
         "purpose": "maskable"},
    ]
    response = jsonify({
        "id": "/",
        "name": "WYW — Weather is your Weather",
        "short_name": "WYW",
        "description": _("Wet bulb temperature, risk to life, tornado alert and 7-day forecast for your city."),
        "lang": get_locale(),
        "start_url": url_for("main.index", source="pwa"),
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#100C08",
        "theme_color": "#100C08",
        "categories": ["weather"],
        "icons": icons,
    })
    response.mimetype = "application/manifest+json"
    response.headers["Cache-Control"] = "no-cache"
    return response


@bp.route("/sw.js")
def service_worker():
    # Na raiz, para o service worker controlar o site inteiro (escopo "/")
    response = send_from_directory(current_app.static_folder, "sw.js", mimetype="application/javascript", max_age=0)
    response.headers["Cache-Control"] = "no-cache"
    return response


@bp.route("/offline")
def offline():
    """Página mostrada pelo app instalado quando não há conexão (guardada pelo service worker)."""
    return render_template("offline.html")


@bp.route("/change-language")
def change_language():
    lang = request.args.get("lang")
    if lang in current_app.config["BABEL_SUPPORTED_LOCALES"]:
        session["lang"] = lang
    target = request.referrer if request.referrer and request.referrer.startswith(request.host_url) else None
    return redirect(target or url_for("main.index"))
