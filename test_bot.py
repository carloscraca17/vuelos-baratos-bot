"""Tests offline: simulan las respuestas de Travelpayouts y SerpApi."""
import datetime as dt
import json
import os
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))
import bot  # noqa: E402

CFG = tomllib.loads((Path(bot.__file__).parent / "config.toml").read_text())
AÑO = dt.date.today().year + 1


def d(m, dd):
    return f"{AÑO}-{m:02d}-{dd:02d}"


def fake_http(url, params):
    if url == bot.TP_CHEAP:
        if params["origin"] == "BUE" and params["depart_date"].endswith("-02"):
            return {"success": True, "data": {
                "OPO": {"1": {"price": 420, "airline": "ET", "departure_at": d(2, 22) + "T21:30:00Z",
                              "return_at": d(3, 16) + "T14:40:00Z"}},
                "LON": {"1": {"price": 300, "airline": "BA", "departure_at": d(2, 1), "return_at": d(2, 25)}},
                "NYC": {"0": {"price": 200, "airline": "AA", "departure_at": d(2, 1), "return_at": d(2, 25)}},
            }}
        if params["origin"] == "SAO" and params["depart_date"].endswith("-05"):
            return {"success": True, "data": {
                "MAD": {"1": {"price": 380, "airline": "UX", "departure_at": d(5, 3), "return_at": d(5, 27)}},
            }}
        return {"success": True, "data": {}}
    if url == bot.TP_DATES:
        if "destination" not in params:
            if params["origin"] == "BUE" and params["departure_at"].endswith("-02"):
                return {"success": True, "data": [
                    {"destination": "LIS", "price": 450, "airline": "TP", "departure_at": d(2, 10),
                     "return_at": d(3, 5), "transfers": 1, "return_transfers": 1, "link": "/search/lis"},
                    {"destination": "NYC", "price": 300, "airline": "AA", "departure_at": d(2, 10),
                     "return_at": d(3, 5), "transfers": 0, "return_transfers": 0},
                ]}
            return {"success": True, "data": []}
        if params["destination"] == "OPO":
            return {"success": True, "data": [
                {"price": 410, "airline": "ET", "departure_at": d(2, 20), "return_at": d(3, 14),
                 "transfers": 1, "return_transfers": 1, "link": "/search/x"},
                {"price": 300, "airline": "ET", "departure_at": d(2, 20), "return_at": d(2, 25),
                 "transfers": 1, "return_transfers": 1, "link": "/search/corto"},  # 5 días: se descarta
            ]}
        return {"success": True, "data": []}
    if url == bot.SERPAPI:
        if params.get("type") == 3:
            return {"best_flights": [{"price": 399, "flights": [{"airline": "TAP"}], "layovers": [{"id": "GRU"}]}],
                    "search_metadata": {"google_flights_url": "https://g/oj"}}
        return {"best_flights": [
            {"price": 350, "flights": [{"airline": "American"}], "layovers": [{"id": "MIA"}]},  # escala EE.UU.
            {"price": 415, "flights": [{"airline": "Ethiopian", "extensions": ["1 checked bag included"]}],
             "layovers": [{"id": "GRU"}]},
        ], "search_metadata": {"google_flights_url": "https://g/rt"}}
    raise AssertionError(url)


class TestBot(unittest.TestCase):
    def setUp(self):
        bot.FAKE_HTTP = fake_http
        bot.ESTADO_PATH = Path("/tmp/estado_test.json")
        bot.DATOS_PATH = Path("/tmp/datos_test")
        if bot.ESTADO_PATH.exists():
            bot.ESTADO_PATH.unlink()
        os.environ["TRAVELPAYOUTS_TOKEN"] = "x"
        os.environ["SERPAPI_KEY"] = "y"
        self.cfg = json.loads(json.dumps(CFG))
        self.cfg["fechas"]["meses"] = [f"{AÑO}-{m:02d}" for m in range(1, 13)]

    def test_ranking_y_filtros(self):
        ranking = bot.correr(self.cfg, dry=True, forzar_resumen=True)
        destinos = {t.destino for t in ranking}
        self.assertNotIn("LON", destinos)       # excluido (visa)
        self.assertNotIn("NYC", destinos)       # no es Europa
        for t in ranking:
            self.assertTrue(20 <= t.dias <= 28)
            self.assertFalse({"MIA"} & set(t.escalas_aeropuertos))
        # SAO->MAD 380 + 280 de posicionamiento = 660 total
        sao = [t for t in ranking if t.origen == "SAO"]
        self.assertTrue(all(t.total >= t.precio + 280 for t in sao))
        # El más barato debe ser el open-jaw verificado (399) o BUE-OPO verificado (415)
        self.assertLessEqual(ranking[0].total, 415)
        self.assertTrue(ranking[0].fuente.startswith("google"))

    def test_no_repite_alertas(self):
        bot.correr(self.cfg, dry=True, forzar_resumen=False)
        estado = json.loads(bot.ESTADO_PATH.read_text())
        n = len(estado["alertas"])
        self.assertGreater(n, 0)
        bot.correr(self.cfg, dry=True, forzar_resumen=False)
        self.assertEqual(n, len(json.loads(bot.ESTADO_PATH.read_text())["alertas"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
