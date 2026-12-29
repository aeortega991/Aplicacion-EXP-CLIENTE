"""Regression tests: GeoServicio preserves original portable-search safety rules."""
import json
import unittest
from geoservicio import (
    normalize, evaluate, inferred_category, route_summary,
    extract_portable_catalog,
)


class GeoServicioTests(unittest.TestCase):
    def setUp(self):
        self.record = {
            "p": "PICHINCHA", "c": "QUITO DM", "h": "IÑAQUITO",
            "province": "Pichincha", "canton": "Quito DM", "parish": "Iñaquito",
            "name": "ESTADIO ATAHUALPA", "cat": "Estadios y deportes",
            "aliases": ["OLIMPICO ATAHUALPA"], "codes": [],
            "sources": ["Base REFERENCIAS"], "review": [],
            "routes": [{"macro": "DISTRITO QUITO URBANO 1", "cs": "UIO", "type": "URBANO", "days": ["Lun"]}],
        }

    def test_normalization_and_typo_search(self):
        self.assertEqual(normalize("  Estádio  Atahualpa! "), "ESTADIO ATAHUALPA")
        self.assertEqual(evaluate(self.record, "ESTADIO ATAHUALPA"), (120, "Exacta"))
        self.assertEqual(evaluate(self.record, "OLIMPICO ATAHUALPA"), (120, "Exacta"))
        self.assertEqual(evaluate(self.record, "ATAHUALPA")[0], 87)
        self.assertIsNotNone(evaluate(self.record, "ESTADIO ATAHUALP"))
        self.assertEqual(inferred_category("ESTADIO ATAHUALPA"), "Estadios y deportes")

    def test_conflicts_never_assign_macrozona_automatically(self):
        self.assertEqual(route_summary(self.record, ambiguous=False, score=120)["state"], "orientativa")
        self.assertEqual(route_summary(self.record, ambiguous=True, score=120)["state"], "validar")
        self.assertEqual(route_summary(self.record, ambiguous=False, score=49)["state"], "validar")
        for flag in ("healthConflict", "healthNewCanton", "identityConflict"):
            flagged = {**self.record, flag: True}
            self.assertEqual(route_summary(flagged, score=120)["state"], "validar")
        multiple = {**self.record, "routes": [
            {"macro": "A", "cs": "UIO"}, {"macro": "B", "cs": "UIO"}
        ]}
        self.assertEqual(route_summary(multiple, score=120)["state"], "validar")
        self.assertEqual(route_summary({**self.record, "routes": []}, score=120)["state"], "validar")

    def test_extract_catalog_from_original_html_shape(self):
        data = {"meta": {"total": 1}, "provinces": [
            {"id": "PICHINCHA", "name": "Pichincha", "cantons": [
                {"id": "QUITO DM", "name": "Quito DM", "count": 1}
            ]}
        ], "records": [self.record]}
        html = '<html><script type="application/json" id="geo-catalogo">' + json.dumps(data) + '</script></html>'
        loaded = extract_portable_catalog(html)
        self.assertEqual(loaded["records"][0]["name"], "ESTADIO ATAHUALPA")
        self.assertEqual(len(loaded["provinces"]), 1)
        with self.assertRaises(ValueError):
            extract_portable_catalog("<html>sin catálogo</html>")
        with self.assertRaises(ValueError):
            extract_portable_catalog(html.replace('"p": "PICHINCHA"', '"p": ""'))


if __name__ == "__main__":
    unittest.main()
