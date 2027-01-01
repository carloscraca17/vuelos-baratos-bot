#!/usr/bin/env python3
"""
Bot de vuelos baratos a Europa y Asia
=======================================
Busca ida y vuelta desde Buenos Aires (y São Paulo, Río, Santiago, Montevideo)
a cualquier ciudad de Europa, estadías de 20-28 días, en todo 2027, y avisa
por Telegram cuando el TOTAL desde Buenos Aires iguala o mejora USD 434
(el boleto Ethiopian/TAP BUE-GRU-OPO de feb-mar 2026).

Fuentes:
  1) Travelpayouts / Aviasales Data API (gratis) -> barrido masivo "a cualquier lado".
  2) SerpApi Google Flights (opcional)            -> verifica precio real, escalas y
                                                     prueba multidestino (open-jaw).
Solo usa la biblioteca estándar de Python (3.11+).

Variables de entorno:
  TRAVELPAYOUTS_TOKEN   (obligatoria)
  SERPAPI_KEY           (opcional, para verificar con Google Flights)
  TELEGRAM_BOT_TOKEN    (obligatoria salvo --dry-run)
  TELEGRAM_CHAT_ID      (obligatoria salvo --dry-run)

Uso:
  python bot.py                 # corrida normal
  python bot.py --dry-run       # imprime en consola, no manda Telegram
  python bot.py --resumen       # fuerza el resumen del top 5
  python bot.py --config config_asia.toml   # misma lógica, región Asia
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.toml"
ESTADO_PATH = BASE / "estado.json"
DATOS_PATH = BASE / "datos"       # resumen público para el widget

TP_CHEAP = "https://api.travelpayouts.com/v1/prices/cheap"
TP_DATES = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
SERPAPI = "https://serpapi.com/search.json"

# Ciudades/aeropuertos europeos (códigos de ciudad IATA cuando existen).
EUROPA = {
    # Península ibérica e islas
    "MAD", "BCN", "LIS", "OPO", "FAO", "VLC", "AGP", "SVQ", "BIO", "PMI", "IBZ", "ALC",
    "TFS", "TFN", "LPA", "FNC", "PDL", "SCQ", "OVD",
    # Italia, Malta
    "ROM", "MIL", "VCE", "NAP", "FLR", "BLQ", "PSA", "TRN", "CTA", "PMO", "BRI", "MLA",
    # Francia, Benelux, Suiza
    "PAR", "NCE", "MRS", "LYS", "TLS", "BOD", "NTE", "AMS", "BRU", "LUX", "ZRH", "GVA", "BSL",
    # Alemania, Austria, Europa central
    "FRA", "MUC", "BER", "HAM", "DUS", "CGN", "STR", "VIE", "PRG", "BUD", "WAW", "KRK",
    "GDN", "BTS", "LJU", "ZAG", "DBV", "SPU",
    # Nórdicos y bálticos
    "CPH", "OSL", "STO", "HEL", "REK", "RIX", "VNO", "TLL",
    # Balcanes, Grecia, Chipre, Turquía, Rumania, Bulgaria
    "ATH", "SKG", "HER", "JTR", "LCA", "IST", "SAW", "OTP", "SOF", "TIA", "SKP", "TGD",
    # Reino Unido / Irlanda / Rusia (se excluyen por config pero se reconocen)
    "LON", "MAN", "EDI", "BHX", "GLA", "DUB", "BEG", "KIV", "MOW", "LED",
}

# Ciudades de Asia (códigos de ciudad IATA cuando existen).
ASIA = {
    # Japón, Corea, China, Hong Kong, Macao, Taiwán
    "TYO", "OSA", "NGO", "FUK", "SPK", "OKA", "SEL", "PUS", "CJU",
    "BJS", "SHA", "CAN", "SZX", "CTU", "XIY", "HGH", "HKG", "MFM", "TPE",
    # Sudeste asiático
    "BKK", "HKT", "CNX", "USM", "KBV", "SIN", "KUL", "PEN", "LGK", "CGK", "DPS", "MNL", "CEB",
    "SGN", "HAN", "DAD", "PNH", "REP", "RGN", "VTE",
    # India, Sri Lanka, Maldivas, Nepal
    "DEL", "BOM", "BLR", "MAA", "GOI", "CMB", "MLE", "KTM",
}
# Brasil: nordeste + Florianópolis + Río (viajes cortos, 5 a 10 días).
BRASIL = {"REC", "MCZ", "NAT", "FOR", "JJD", "JPA", "FLN", "RIO"}
REGIONES = {"europa": EUROPA, "asia": ASIA, "brasil": BRASIL}


def umbrales(cfg: dict, dest: str) -> tuple[float, float]:
    """(golazo, cerca) del destino: por_destino si existe, si no los de la región."""
    o = cfg["objetivo"]
    d = o.get("por_destino", {}).get(dest)
    return (d[0], d[1]) if d else (o["precio_golazo_usd"], o["precio_cerca_usd"])


def region_destinos(cfg: dict) -> set:
    return REGIONES[cfg.get("region", {}).get("clave", "europa")]


def region_nombre(cfg: dict) -> str:
    return cfg.get("region", {}).get("nombre", "Europa")


# Aeropuertos para Google Flights (SerpApi) cuando el código es de ciudad.
AEROPUERTOS = {
    "BUE": "EZE,AEP", "SAO": "GRU,VCP,CGH", "RIO": "GIG,SDU", "SCL": "SCL", "MVD": "MVD",
    "PAR": "CDG,ORY", "ROM": "FCO,CIA", "MIL": "MXP,LIN,BGY", "STO": "ARN,BMA",
    "BER": "BER", "REK": "KEF", "LON": "LHR,LGW", "MOW": "SVO,DME", "IST": "IST",
    "TYO": "NRT,HND", "OSA": "KIX,ITM", "SEL": "ICN,GMP", "BJS": "PEK,PKX", "SHA": "PVG,SHA",
}

NOMBRES = {
    "BUE": "Buenos Aires", "SAO": "São Paulo", "RIO": "Río", "SCL": "Santiago", "MVD": "Montevideo",
    "MAD": "Madrid", "BCN": "Barcelona", "LIS": "Lisboa", "OPO": "Oporto", "ROM": "Roma",
    "MIL": "Milán", "PAR": "París", "AMS": "Ámsterdam", "FRA": "Frankfurt", "MUC": "Múnich",
    "BER": "Berlín", "VIE": "Viena", "PRG": "Praga", "BUD": "Budapest", "ATH": "Atenas",
    "IST": "Estambul", "ZRH": "Zúrich", "BRU": "Bruselas", "CPH": "Copenhague", "WAW": "Varsovia",
    "VCE": "Venecia", "NAP": "Nápoles", "FAO": "Faro", "AGP": "Málaga", "VLC": "Valencia",
    "TYO": "Tokio", "OSA": "Osaka", "SEL": "Seúl", "BJS": "Pekín", "SHA": "Shanghái",
    "HKG": "Hong Kong", "TPE": "Taipéi", "BKK": "Bangkok", "HKT": "Phuket", "SIN": "Singapur",
    "KUL": "Kuala Lumpur", "DPS": "Bali", "CGK": "Yakarta", "MNL": "Manila", "SGN": "Ho Chi Minh",
    "HAN": "Hanói", "DEL": "Delhi", "BOM": "Bombay", "CMB": "Colombo", "MLE": "Malé", "KTM": "Katmandú",
    "REC": "Recife", "MCZ": "Maceió", "NAT": "Natal", "FOR": "Fortaleza", "JJD": "Jericoacoara",
    "JPA": "João Pessoa", "FLN": "Florianópolis",
}

# Hook para tests offline: si se setea, reemplaza las llamadas HTTP.
FAKE_HTTP = None


AEROLINEAS = {
    "AR": "Aerolíneas Argentinas", "LA": "LATAM", "JJ": "LATAM", "G3": "GOL", "AD": "Azul",
    "H2": "Sky", "JA": "JetSMART", "FO": "Flybondi", "ET": "Ethiopian", "TP": "TAP", "IB": "Iberia",
    "UX": "Air Europa", "AF": "Air France", "KL": "KLM", "LH": "Lufthansa", "LX": "Swiss",
    "AZ": "ITA", "TK": "Turkish", "QR": "Qatar", "EK": "Emirates", "EY": "Etihad", "CA": "Air China",
    "MU": "China Eastern", "CZ": "China Southern", "SQ": "Singapore", "TG": "Thai", "MH": "Malaysia",
    "NH": "ANA", "JL": "JAL", "KE": "Korean Air", "CX": "Cathay", "AT": "Royal Air Maroc",
    "MS": "EgyptAir", "SA": "South African", "CM": "Copa", "AV": "Avianca",
}


def aerolinea(code: str) -> str:
    return AEROLINEAS.get(code, code)


def usd(x: float) -> str:
    return f"USD {x:,.0f}".replace(",", ".")


def nombre(code: str) -> str:
    return NOMBRES.get(code, code)


# ------------------------------------------------------------------ modelo
@dataclass
class Tarifa:
    origen: str
    destino: str
    ida: str              # AAAA-MM-DD
    vuelta: str           # AAAA-MM-DD
    precio: float         # pasaje, USD
    fuente: str           # "travelpayouts" | "google" | "google-openjaw"
    aerolinea: str = ""
    escalas: int | None = None
    escalas_aeropuertos: list[str] = field(default_factory=list)
    valija_confirmada: bool = False
    link: str = ""
    destino_vuelta: str = ""   # solo open-jaw: ciudad desde la que se vuelve
    total: float = 0.0          # puerta a puerta desde BUE
    posic_usd: float = 0.0      # tramo Buenos Aires <-> origen (ida y vuelta)
    posic_info: str = ""        # "real: aerolínea, fechas" o "estimado"

    @property
    def dias(self) -> int:
        return (dt.date.fromisoformat(self.vuelta) - dt.date.fromisoformat(self.ida)).days

    @property
    def clave(self) -> str:
        dv = f"/{self.destino_vuelta}" if self.destino_vuelta else ""
        return f"{self.origen}-{self.destino}{dv}-{self.ida}-{self.vuelta}"


# ------------------------------------------------------------------ http
def http_get_json(url: str, params: dict, headers: dict | None = None, reintentos: int = 3):
    if FAKE_HTTP is not None:
        return FAKE_HTTP(url, params)
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(f"{url}?{q}", headers={"Accept": "application/json", **(headers or {})})
    for intento in range(reintentos):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and intento < reintentos - 1:
                time.sleep(3 * (intento + 1))
                continue
            print(f"[http] {e.code} en {url}: {e.read()[:200]!r}", file=sys.stderr)
            return None
        except (urllib.error.URLError, TimeoutError) as e:
            if intento < reintentos - 1:
                time.sleep(3 * (intento + 1))
                continue
            print(f"[http] error en {url}: {e}", file=sys.stderr)
            return None
    return None


def mes_siguiente(m: str) -> str:
    y, mm = map(int, m.split("-"))
    return f"{y + (mm == 12)}-{1 if mm == 12 else mm + 1:02d}"


# ------------------------------------------------------------------ Travelpayouts
def tp_barrido(cfg: dict, token: str) -> list[Tarifa]:
    """Paso 1: lo más barato a CUALQUIER destino por origen y mes; paso 2: fechas exactas."""
    excluir = set(cfg["destinos"]["excluir"])
    meses = cfg["fechas"]["meses"]
    techo_previo = cfg["objetivo"].get("techo_barrido_usd", 1500)          # junta todo lo razonable
    techo_detalle = cfg["objetivo"]["precio_cerca_usd"] * 1.5             # profundiza solo lo barato
    candidatos_ruta: dict[tuple[str, str], set[str]] = {}
    REGION = region_destinos(cfg)
    tarifas: list[Tarifa] = []
    headers = {"X-Access-Token": token}
    diag: dict[str, dict] = {}

    def anotar(endpoint: str, data) -> bool:
        d = diag.setdefault(endpoint, {"llamadas": 0, "ok": 0, "con_datos": 0, "errores": 0, "ejemplo_error": ""})
        d["llamadas"] += 1
        if not data or not data.get("success"):
            d["errores"] += 1
            if not d["ejemplo_error"]:
                d["ejemplo_error"] = json.dumps(data, ensure_ascii=False)[:300] if data else "sin respuesta"
            return False
        d["ok"] += 1
        if data.get("data"):
            d["con_datos"] += 1
        return True

    def agregar_v3(origen: str, o: dict) -> None:
        dest = o.get("destination", "")
        ida, vuelta = (o.get("departure_at") or "")[:10], (o.get("return_at") or "")[:10]
        if not (ida and vuelta and dest):
            return
        link = o.get("link") or ""
        tarifas.append(Tarifa(
            origen, dest, ida, vuelta, float(o["price"]), "travelpayouts",
            aerolinea=o.get("airline", ""),
            escalas=max(o.get("transfers", 0) or 0, o.get("return_transfers", 0) or 0),
            link=f"https://www.aviasales.com{link}" if link.startswith("/") else link))

    for origen, posic in cfg["origenes"].items():
        for m in meses:
            # A) v3 sin destino: lo más barato desde el origen a cualquier lado ese mes.
            data = http_get_json(TP_DATES, {
                "origin": origen, "departure_at": m, "one_way": "false", "unique": "false",
                "sorting": "price", "direct": "false", "currency": cfg["objetivo"]["moneda"],
                "limit": 1000, "page": 1, "token": token}, headers)
            time.sleep(0.3 if FAKE_HTTP is None else 0)
            if anotar("v3_sin_destino", data):
                for o in data.get("data") or []:
                    dest = o.get("destination", "")
                    precio = float(o.get("price") or 0)
                    if dest in REGION and dest not in excluir and precio and precio + posic <= techo_previo:
                        if precio + posic <= techo_detalle:
                            candidatos_ruta.setdefault((origen, dest), set()).add(m)
                        agregar_v3(origen, o)
            # B) v1 "cheap" a cualquier destino (otra caché distinta).
            for mv in (m, mes_siguiente(m)):
                data = http_get_json(TP_CHEAP, {
                    "origin": origen, "destination": "-", "depart_date": m, "return_date": mv,
                    "currency": cfg["objetivo"]["moneda"], "token": token}, headers)
                time.sleep(0.3 if FAKE_HTTP is None else 0)
                if not anotar("v1_cheap", data):
                    continue
                for dest, opciones in (data.get("data") or {}).items():
                    if dest not in REGION or dest in excluir:
                        continue
                    for nesc, o in opciones.items():
                        precio = float(o.get("price", 0) or 0)
                        if not precio or precio + posic > techo_previo:
                            continue
                        if precio + posic <= techo_detalle:
                            candidatos_ruta.setdefault((origen, dest), set()).add(m)
                        ida, vuelta = (o.get("departure_at") or "")[:10], (o.get("return_at") or "")[:10]
                        if ida and vuelta:
                            tarifas.append(Tarifa(origen, dest, ida, vuelta, precio, "travelpayouts",
                                                  aerolinea=o.get("airline", ""), escalas=int(nesc)))

    # Rutas fijas: siempre se revisan aunque el barrido general no las muestre.
    for origen in cfg.get("rutas_fijas", {}).get("origenes", []):
        for dest in cfg.get("rutas_fijas", {}).get("destinos", []):
            candidatos_ruta.setdefault((origen, dest), set()).update(meses)

    # Paso 2: para cada ruta prometedora, todas las combinaciones de fechas del mes.
    for (origen, dest), meses_ok in candidatos_ruta.items():
        for m in sorted(meses_ok):
            data = http_get_json(TP_DATES, {
                "origin": origen, "destination": dest, "departure_at": m, "one_way": "false",
                "unique": "false", "sorting": "price", "direct": "false",
                "currency": cfg["objetivo"]["moneda"], "limit": 1000, "page": 1, "token": token}, headers)
            time.sleep(0.3 if FAKE_HTTP is None else 0)
            if not anotar("v3_ruta", data):
                continue
            for o in data.get("data") or []:
                o.setdefault("destination", dest)
                agregar_v3(origen, o)

    europa = sorted(tarifas, key=lambda t: t.precio + cfg["origenes"].get(t.origen, 0))[:5]
    for t in europa:
        print(f"[diag] barato {region_nombre(cfg)}: {t.origen}->{t.destino} {t.ida}->{t.vuelta} USD {t.precio:.0f} "
              f"(+{cfg['origenes'].get(t.origen, 0)} posic.)")
    for endpoint, d in diag.items():
        print(f"[diag] {endpoint}: {d['llamadas']} llamadas, {d['ok']} ok, {d['con_datos']} con datos, "
              f"{d['errores']} errores" + (f" | ej: {d['ejemplo_error']}" if d["ejemplo_error"] else ""))
    return tarifas


# ------------------------------------------------------------------ SerpApi (Google Flights)
def _gf_vuelos(data: dict) -> list[dict]:
    return (data.get("best_flights") or []) + (data.get("other_flights") or [])


def _escalas_de(opcion: dict) -> list[str]:
    return [l.get("id", "") for l in opcion.get("layovers") or []]


def serp_verificar(t: Tarifa, cfg: dict, key: str) -> Tarifa | None:
    prohibidas = set(cfg["escalas"]["prohibidas"])
    params = {
        "engine": "google_flights", "api_key": key, "type": 1, "currency": "USD", "hl": "es", "gl": "ar",
        "departure_id": AEROPUERTOS.get(t.origen, t.origen),
        "arrival_id": AEROPUERTOS.get(t.destino, t.destino),
        "outbound_date": t.ida, "return_date": t.vuelta, "adults": 1,
    }
    data = http_get_json(SERPAPI, params)
    if not data:
        return None
    mejores = []
    for op in _gf_vuelos(data):
        esc = _escalas_de(op)
        if prohibidas & set(esc) or not op.get("price"):
            continue
        mejores.append((op["price"], op, esc))
    if not mejores:
        return None
    precio, op, esc = min(mejores, key=lambda x: x[0])
    aerolineas = sorted({f.get("airline", "") for f in op.get("flights") or [] if f.get("airline")})
    exts = " ".join(" ".join(f.get("extensions") or []) for f in op.get("flights") or []).lower()
    return Tarifa(t.origen, t.destino, t.ida, t.vuelta, float(precio), "google",
                  aerolinea=" + ".join(aerolineas), escalas=len(esc), escalas_aeropuertos=esc,
                  valija_confirmada=("checked bag" in exts or "valija" in exts or "equipaje facturado" in exts),
                  link=(data.get("search_metadata") or {}).get("google_flights_url", ""))


def serp_open_jaw(origen: str, entra: str, sale: str, ida: str, vuelta: str, cfg: dict, key: str) -> Tarifa | None:
    prohibidas = set(cfg["escalas"]["prohibidas"])
    tramos = [
        {"departure_id": AEROPUERTOS.get(origen, origen), "arrival_id": AEROPUERTOS.get(entra, entra), "date": ida},
        {"departure_id": AEROPUERTOS.get(sale, sale), "arrival_id": AEROPUERTOS.get(origen, origen), "date": vuelta},
    ]
    data = http_get_json(SERPAPI, {"engine": "google_flights", "api_key": key, "type": 3, "currency": "USD",
                                   "hl": "es", "gl": "ar", "multi_city_json": json.dumps(tramos)})
    if not data:
        return None
    validos = [(op["price"], op) for op in _gf_vuelos(data)
               if op.get("price") and not (prohibidas & set(_escalas_de(op)))]
    if not validos:
        return None
    precio, op = min(validos, key=lambda x: x[0])
    # En multidestino Google suele mostrar el precio total del itinerario en el primer tramo.
    return Tarifa(origen, entra, ida, vuelta, float(precio), "google-openjaw", destino_vuelta=sale,
                  aerolinea=" + ".join(sorted({f.get("airline", "") for f in op.get("flights") or []})),
                  escalas=len(_escalas_de(op)), escalas_aeropuertos=_escalas_de(op),
                  link=(data.get("search_metadata") or {}).get("google_flights_url", ""))


# ------------------------------------------------------------------ lógica
def calcular_totales(tarifas: list[Tarifa], cfg: dict) -> list[Tarifa]:
    lo, hi = cfg["fechas"]["estadia_min_dias"], cfg["fechas"]["estadia_max_dias"]
    extra_valija = cfg["equipaje"]["sumar_si_no_hay_valija_usd"]
    prohibidas = set(cfg["escalas"]["prohibidas"])
    hoy = dt.date.today().isoformat()
    mejores: dict[str, Tarifa] = {}
    for t in tarifas:
        try:
            if not (lo <= t.dias <= hi) or t.ida <= hoy:
                continue
        except ValueError:
            continue
        if prohibidas & set(t.escalas_aeropuertos):
            continue
        t.posic_usd = float(cfg["origenes"].get(t.origen, 0))
        t.posic_info = "estimado" if t.posic_usd else ""
        t.total = round(t.precio + t.posic_usd + (0 if t.valija_confirmada else extra_valija), 2)
        # Si la misma combinación aparece en varias fuentes, preferimos la verificada (google).
        prev = mejores.get(t.clave)
        if prev is None or (t.fuente.startswith("google") and not prev.fuente.startswith("google")) \
                or (t.fuente == prev.fuente and t.total < prev.total):
            mejores[t.clave] = t
    return sorted(mejores.values(), key=lambda t: t.total)


def afinar_posicionamiento(ranking: list[Tarifa], cfg: dict, token: str, n: int = 15) -> list[Tarifa]:
    """Busca el precio REAL del tramo Buenos Aires <-> origen (SAO, SCL, RIO...) para los mejores n,
    con ida 1-3 días antes del vuelo largo y vuelta el mismo día o hasta 2 días después."""
    extra_valija = cfg["equipaje"]["sumar_si_no_hay_valija_usd"]
    cache: dict[tuple, list] = {}
    for t in ranking[:n]:
        if t.origen == "BUE":
            continue
        clave = (t.origen, t.ida[:7], t.vuelta[:7])
        if clave not in cache:
            data = http_get_json(TP_DATES, {
                "origin": "BUE", "destination": t.origen, "departure_at": t.ida[:7],
                "return_at": t.vuelta[:7], "one_way": "false", "unique": "false", "sorting": "price",
                "direct": "false", "currency": cfg["objetivo"]["moneda"], "limit": 1000, "page": 1,
                "token": token}, {"X-Access-Token": token})
            time.sleep(0.3 if FAKE_HTTP is None else 0)
            cache[clave] = (data or {}).get("data") or [] if (data or {}).get("success") else []
        ida = dt.date.fromisoformat(t.ida)
        vta = dt.date.fromisoformat(t.vuelta)
        mejor = None
        for o in cache[clave]:
            try:
                d_ida = dt.date.fromisoformat((o.get("departure_at") or "")[:10])
                d_vta = dt.date.fromisoformat((o.get("return_at") or "")[:10])
            except ValueError:
                continue
            if 1 <= (ida - d_ida).days <= 3 and 0 <= (d_vta - vta).days <= 2:
                if mejor is None or float(o["price"]) < float(mejor["price"]):
                    mejor = o
        if mejor:
            t.posic_usd = float(mejor["price"])
            f1 = mejor["departure_at"][8:10] + "/" + mejor["departure_at"][5:7]
            f2 = mejor["return_at"][8:10] + "/" + mejor["return_at"][5:7]
            t.posic_info = f"{aerolinea(mejor.get('airline', ''))}, {f1} y {f2}".strip(", ")
            t.total = round(t.precio + t.posic_usd + (0 if t.valija_confirmada else extra_valija), 2)
    return sorted(ranking, key=lambda t: t.total)


SEMILLAS_DESTINOS = ["OPO", "LIS", "MAD", "BCN", "ROM", "MIL", "PAR", "FRA"]


def semillas(cfg: dict, estado: dict, n: int) -> list[Tarifa]:
    """Plan B: rutas base desde BUE con fechas que rotan en cada corrida."""
    hoy = dt.date.today()
    dias = (cfg["fechas"]["estadia_min_dias"] + cfg["fechas"]["estadia_max_dias"]) // 2
    combos = []
    for m in cfg["fechas"]["meses"]:
        for dia in (5, 20):
            ida = dt.date.fromisoformat(f"{m}-{dia:02d}")
            if ida > hoy + dt.timedelta(days=14):
                for dest in cfg.get("rutas_fijas", {}).get("destinos", SEMILLAS_DESTINOS):
                    combos.append((dest, ida))
    if not combos:
        return []
    i = estado.get("semilla_idx", 0) % len(combos)
    elegidos = (combos[i:] + combos[:i])[:n]
    estado["semilla_idx"] = i + n
    return [Tarifa("BUE", d, ida.isoformat(), (ida + dt.timedelta(days=dias)).isoformat(), 0, "semilla")
            for d, ida in elegidos]


def item_resumen(t: Tarifa, cfg: dict) -> dict:
    g, c = umbrales(cfg, t.destino)
    return {
        "objetivo": g, "cerca": c,
        "origen": nombre(t.origen), "destino": nombre(t.destino),
        "cod_origen": t.origen, "cod_destino": t.destino,
        "vuelta_desde": nombre(t.destino_vuelta) if t.destino_vuelta else "",
        "ida": t.ida, "vuelta": t.vuelta, "dias": t.dias,
        "total": round(t.total), "pasaje": round(t.precio),
        "tramo": round(t.posic_usd) if t.origen != "BUE" else 0,
        "tramo_estimado": t.posic_info == "estimado",
        "aerolinea": aerolinea(t.aerolinea), "escalas": t.escalas,
        "verificado": t.fuente.startswith("google"),
        "link": (t.link.split("?")[0] if "aviasales.com/search/" in t.link else t.link)[:400],
    }


def escribir_resumen(cfg: dict, ranking: list[Tarifa], estado: dict, ahora: dt.datetime) -> None:
    """Resumen público y chiquito para el widget del iPhone: datos/<region>.json."""
    hoy = ahora.date().isoformat()
    hist = estado.setdefault("historial", {})
    if ranking:
        hist[hoy] = min(hist.get(hoy, 10**9), round(ranking[0].total))
    for d in sorted(hist)[:-60]:
        del hist[d]
    datos = {
        "at": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "region": region_nombre(cfg),
        "objetivo": cfg["objetivo"]["precio_golazo_usd"],
        "cerca": cfg["objetivo"]["precio_cerca_usd"],
        "top": [item_resumen(t, cfg) for t in ranking[:5]],
        "historial": [{"d": d, "usd": hist[d]} for d in sorted(hist)[-30:]],
    }
    carpeta = DATOS_PATH
    carpeta.mkdir(exist_ok=True)
    clave = cfg.get("region", {}).get("clave", "europa")
    (carpeta / f"{clave}.json").write_text(json.dumps(datos, ensure_ascii=False, indent=1))


def cargar_estado() -> dict:
    if ESTADO_PATH.exists():
        try:
            return json.loads(ESTADO_PATH.read_text())
        except json.JSONDecodeError:
            pass
    return {"alertas": {}, "ultimo_resumen": "", "serpapi_uso": {}}


def guardar_estado(estado: dict) -> None:
    ESTADO_PATH.write_text(json.dumps(estado, indent=1, ensure_ascii=False, sort_keys=True))


def debe_alertar(t: Tarifa, estado: dict) -> bool:
    prev = estado["alertas"].get(t.clave)
    return prev is None or t.total <= prev["total"] - 20


def formato(t: Tarifa, etiqueta: str = "") -> str:
    ruta = f"{nombre(t.origen)} → {nombre(t.destino)}"
    if t.destino_vuelta:
        ruta += f" / vuelta desde {nombre(t.destino_vuelta)}"
    f_ida = dt.date.fromisoformat(t.ida).strftime("%d/%m/%y")
    f_vta = dt.date.fromisoformat(t.vuelta).strftime("%d/%m/%y")
    esc = f"{t.escalas} escala(s)" if t.escalas is not None else "escalas s/d"
    if t.escalas_aeropuertos:
        esc += f" ({', '.join(t.escalas_aeropuertos)})"
    if "LHR" in t.escalas_aeropuertos:
        esc += "\n⚠️ Escala en Londres: tránsito sin salir del aeropuerto (requiere pasaporte biométrico)"
    valija = "valija ✅" if t.valija_confirmada else "valija: verificar"
    verif = "verificado en Google Flights" if t.fuente.startswith("google") else \
        "precio Aviasales (caché) · ⚠️ escalas sin verificar: revisá que no pase por EE.UU., Canadá o Australia"
    desglose = []
    if t.origen != "BUE":
        vuelta_desde = nombre(t.destino_vuelta or t.destino)
        desglose.append(f"   • Pasaje {nombre(t.origen)} ⇄ {nombre(t.destino)}"
                        f"{'/' + vuelta_desde if t.destino_vuelta else ''}: {usd(t.precio)}")
        if t.posic_info == "estimado":
            desglose.append(f"   • Tramo Buenos Aires ⇄ {nombre(t.origen)}: ~{usd(t.posic_usd)} "
                            f"(estimado, no encontré precio para esas fechas)")
        else:
            desglose.append(f"   • Tramo Buenos Aires ⇄ {nombre(t.origen)}: {usd(t.posic_usd)} ({t.posic_info})")
    lineas = [
        f"{etiqueta}<b>{ruta}</b>",
        f"📅 {f_ida} → {f_vta} ({t.dias} días)",
        f"💵 <b>{usd(t.total)} total desde Buenos Aires</b>",
        *desglose,
        f"✈️ {aerolinea(t.aerolinea) or 's/d'} · {esc} · {valija}",
        f"🔎 {verif}",
    ]
    if t.link:
        lineas.append(f'<a href="{t.link}">Ver vuelo</a>')
    return "\n".join(lineas)


def telegram(texto: str, dry: bool) -> None:
    if dry:
        print("\n----- TELEGRAM -----\n" + texto + "\n--------------------")
        return
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("[telegram] faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID", file=sys.stderr)
        return
    body = json.dumps({"chat_id": chat, "text": texto, "parse_mode": "HTML",
                       "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
        print("[telegram] mensaje enviado")
    except urllib.error.HTTPError as e:
        print(f"[telegram] error {e.code}: {e.read()[:200]!r}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[telegram] no se pudo enviar: {type(e).__name__}", file=sys.stderr)


def correr(cfg: dict, dry: bool, forzar_resumen: bool) -> list[Tarifa]:
    tp_token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
    serp_key = os.environ.get("SERPAPI_KEY", "").strip()
    if not tp_token:
        sys.exit("Falta TRAVELPAYOUTS_TOKEN")
    estado = cargar_estado()

    tarifas = tp_barrido(cfg, tp_token)
    ranking = calcular_totales(tarifas, cfg)
    print(f"[info] {len(tarifas)} tarifas crudas, {len(ranking)} válidas ({cfg['fechas']['estadia_min_dias']}-{cfg['fechas']['estadia_max_dias']} días, {region_nombre(cfg)})")

    # Verificación con Google Flights de los candidatos más baratos.
    mes = dt.date.today().strftime("%Y-%m")
    usadas = estado["serpapi_uso"].get(mes, 0)
    cupo = cfg["serpapi"]["max_busquedas_por_mes"] - usadas
    if serp_key and cfg["serpapi"]["usar"] and cupo > 0:
        verificadas, llamadas = [], 0
        a_verificar = [t for t in ranking if t.precio <= cfg["serpapi"]["solo_si_precio_menor_a_usd"]
                       and t.clave not in estado.get("verificadas", {})]
        if not a_verificar:
            a_verificar = semillas(cfg, estado, cfg["serpapi"]["max_busquedas_por_corrida"])
            print(f"[info] sin candidatos de Travelpayouts: pruebo {len(a_verificar)} rutas base en Google Flights")
        for t in a_verificar[:min(cfg["serpapi"]["max_busquedas_por_corrida"], cupo)]:
            v = serp_verificar(t, cfg, serp_key)
            llamadas += 1
            estado.setdefault("verificadas", {})[t.clave] = mes
            if v:
                verificadas.append(v)
        if cfg["open_jaw"]["usar"] and ranking and llamadas < cupo:
            base = ranking[0]
            hechos = 0
            for entra, sale in cfg["open_jaw"]["pares"]:
                if hechos >= cfg["open_jaw"]["max_busquedas_por_corrida"] or llamadas >= cupo:
                    break
                if base.destino not in (entra, sale):
                    continue
                oj = serp_open_jaw(base.origen, entra, sale, base.ida, base.vuelta, cfg, serp_key)
                hechos += 1
                llamadas += 1
                if oj:
                    verificadas.append(oj)
        estado["serpapi_uso"][mes] = usadas + llamadas
        ranking = calcular_totales(tarifas + verificadas, cfg)

    ranking = afinar_posicionamiento(ranking, cfg, tp_token)

    golazo = cfg["objetivo"]["precio_golazo_usd"]
    ahora = dt.datetime.now(dt.timezone.utc)
    por_destino = bool(cfg["objetivo"].get("por_destino"))
    if por_destino:   # cada destino tiene su objetivo: ordena por qué tan cerca está de él
        ranking = sorted(ranking, key=lambda t: t.total / umbrales(cfg, t.destino)[0])

    for t in ranking:
        g, c = umbrales(cfg, t.destino)
        if t.total > c:
            if por_destino:
                continue
            break
        if not debe_alertar(t, estado):
            continue
        texto_golazo = cfg["objetivo"].get("texto_golazo", "¡GOLAZO! Igual o mejor que el objetivo de USD 434")
        if por_destino:
            texto_golazo = f"¡GOLAZO! {nombre(t.destino)} por USD {g:.0f} o menos"
        etiqueta = f"🚨🚨 <b>{texto_golazo}</b>\n" if t.total <= g \
            else f"👀 <b>{region_nombre(cfg)}: está cerca del objetivo</b>\n"
        telegram(formato(t, etiqueta), dry)
        estado["alertas"][t.clave] = {"total": t.total, "fecha": ahora.isoformat(timespec="minutes")}

    hoy = ahora.date().isoformat()
    if forzar_resumen or (ahora.hour >= cfg["telegram"]["resumen_diario_hora_utc"]
                          and estado.get("ultimo_resumen") != hoy):
        top = ranking[:5]
        if top:
            cuerpo = "\n\n".join(formato(t, f"{i}. ") for i, t in enumerate(top, 1))
            obj = "objetivo según destino" if por_destino else f"Objetivo: USD {golazo}"
            telegram(f"🗓 <b>Resumen diario — top 5 {region_nombre(cfg)} 2027</b>\n{obj}\n\n{cuerpo}", dry)
        else:
            telegram(f"🗓 Resumen diario: hoy no aparecieron tarifas a {region_nombre(cfg)} que cumplan los filtros.", dry)
        estado["ultimo_resumen"] = hoy

    escribir_resumen(cfg, ranking, estado, ahora)
    guardar_estado(estado)
    return ranking


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="imprime en vez de mandar a Telegram")
    ap.add_argument("--resumen", action="store_true", help="fuerza el resumen top 5")
    ap.add_argument("--config", default="config.toml", help="archivo de config (ej: config_asia.toml)")
    args = ap.parse_args()
    global ESTADO_PATH
    cfg = tomllib.loads((BASE / args.config).read_text())
    ESTADO_PATH = BASE / cfg.get("region", {}).get("estado", "estado.json")
    correr(cfg, args.dry_run, args.resumen)


if __name__ == "__main__":
    main()
