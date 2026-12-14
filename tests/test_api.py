"""Endpoint JSON /api/weather, para widgets e apps."""
import datetime
import json

from app import create_app
from app.services import forecast, geocoding, inmet, met_norway, risk_window
from app.services.http import ServiceError

from conftest import MET_RAW

CITY = {"name": "Porto Alegre", "latitude": -30.03, "longitude": -51.23, "country": "Brasil",
        "country_code": "BR", "state": "Rio Grande do Sul", "timezone": "America/Sao_Paulo"}
ALERT = {"id": 1, "period": "today", "event": "Tempestade", "severity": "Perigo", "severity_rank": 2,
         "css": "orange", "color": "#fa0", "start": "2026-10-30 12:00", "end": "2026-10-30 23:59",
         "risks": [], "instructions": [], "icon": "data:image/png;base64,AAAA", "inside_polygon": True}


def _client():
    return create_app().test_client()


def _stub_services(monkeypatch, alerts=()):
    monkeypatch.setattr(geocoding, "find_city", lambda q, lang="en": CITY)
    monkeypatch.setattr(met_norway, "fetch_raw", lambda lat, lon: MET_RAW)
    monkeypatch.setattr(inmet, "get_alerts_for_city", lambda *a: {"alerts": list(alerts), "available": True})
    # 15:30 UTC de 30/10/2026: a série de exemplo ainda tem horas à frente
    monkeypatch.setattr(risk_window, "_now",
                        lambda: datetime.datetime(2026, 10, 30, 15, 30, tzinfo=datetime.timezone.utc))


def test_weather_json_has_current_risk_and_week(monkeypatch):
    _stub_services(monkeypatch, alerts=[ALERT])
    response = _client().get("/api/weather?city=Porto+Alegre,+RS&lang=pt")
    assert response.status_code == 200 and response.mimetype == "application/json"
    assert "max-age=300" in response.headers["Cache-Control"]
    data = json.loads(response.get_data(as_text=True))

    assert data["place"]["name"] == "Porto Alegre" and data["place"]["state"] == "Rio Grande do Sul"
    assert data["current"]["temperature"] == 22.0 and data["current"]["humidity"] == 60
    assert data["current"]["wet_bulb_level"] in {"normal", "alert", "danger", "extreme"}
    assert isinstance(data["current"]["wet_bulb"], float)
    assert data["risk"]["level"] in {"none", "attention", "life", "extreme"}
    assert data["risk_complete"] is False
    assert [d["date"] for d in data["daily"]] == sorted(d["date"] for d in data["daily"])
    assert all(len(d["date"]) == 10 for d in data["daily"])
    # Só o essencial do aviso: o ícone em base64 não vai para o widget
    assert data["alerts"] == [{"event": "Tempestade", "severity": "Perigo",
                               "start": "2026-10-30 12:00", "end": "2026-10-30 23:59"}]


def test_texts_follow_the_requested_language(monkeypatch):
    _stub_services(monkeypatch)
    pt = json.loads(_client().get("/api/weather?city=Porto+Alegre&lang=pt").get_data(as_text=True))
    en = json.loads(_client().get("/api/weather?city=Porto+Alegre&lang=en").get_data(as_text=True))
    assert pt["current"]["wet_bulb_message"] != en["current"]["wet_bulb_message"]
    assert en["current"]["wet_bulb_message"] == "Normal temperature."


def test_coordinates_replace_the_city_search(monkeypatch):
    _stub_services(monkeypatch)
    monkeypatch.setattr(geocoding, "find_city", lambda *a: (_ for _ in ()).throw(AssertionError("não deveria buscar")))
    response = _client().get("/api/weather?city=Caxias+do+Sul&lat=-29.17&lon=-51.18&state=RS&cc=BR")
    data = json.loads(response.get_data(as_text=True))
    assert response.status_code == 200
    assert data["place"]["name"] == "Caxias do Sul" and data["place"]["latitude"] == -29.17


def test_non_brazilian_city_has_no_alerts(monkeypatch):
    _stub_services(monkeypatch)
    monkeypatch.setattr(geocoding, "find_city", lambda q, lang="en": {**CITY, "name": "Paris", "country_code": "FR"})
    monkeypatch.setattr(inmet, "get_alerts_for_city", lambda *a: (_ for _ in ()).throw(AssertionError("só no Brasil")))
    data = json.loads(_client().get("/api/weather?city=Paris,+FR").get_data(as_text=True))
    assert data["alerts"] == []


def test_missing_city_is_400():
    response = _client().get("/api/weather")
    assert response.status_code == 400
    assert response.get_json() == {"error": "missing_city"} and response.headers["Cache-Control"] == "no-store"


def test_unknown_city_is_404(monkeypatch):
    def not_found(query, lang="en"):
        raise geocoding.CityNotFound(query)
    monkeypatch.setattr(geocoding, "find_city", not_found)
    response = _client().get("/api/weather?city=Xyzzyville")
    assert response.status_code == 404 and response.get_json() == {"error": "city_not_found"}


def test_bad_coordinates_are_404(monkeypatch):
    response = _client().get("/api/weather?lat=abc&lon=1")
    assert response.status_code == 404 and response.get_json() == {"error": "city_not_found"}
    assert _client().get("/api/weather?lat=95&lon=1").status_code == 404


def test_weather_service_down_is_503(monkeypatch):
    monkeypatch.setattr(geocoding, "find_city", lambda q, lang="en": CITY)

    def down(lat, lon):
        raise ServiceError("MET Norway fora do ar", status=503)
    monkeypatch.setattr(met_norway, "fetch_raw", down)
    response = _client().get("/api/weather?city=Porto+Alegre")
    assert response.status_code == 503 and response.get_json() == {"error": "weather_unavailable"}
    assert response.headers["Cache-Control"] == "no-store"


def test_html_page_still_renders_alerts_and_risk(monkeypatch):
    """A extração de _attach_alerts_and_risk não pode mudar o site."""
    _stub_services(monkeypatch, alerts=[ALERT])
    html = _client().get("/?city=Porto+Alegre&lang=pt").get_data(as_text=True)
    assert "risk-banner" in html and "Porto Alegre" in html
