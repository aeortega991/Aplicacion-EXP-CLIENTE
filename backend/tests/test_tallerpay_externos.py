"""Asegura que TallerPay usa prestadores externos y nunca tool_technicians."""
import unittest
from unittest.mock import AsyncMock, MagicMock

from fastapi import HTTPException

from tallerpay.catalogo_act import MatrixIn, KilometerRateIn, create_catalogo_act_router
from tallerpay.liquidaciones import create_liquidaciones_router, SpecialIn, DraftIn


class NoInternalTechniciansTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = MagicMock()
        self.db.tp_workshops.find_one = AsyncMock(return_value={
            "id": "WS1", "codigo_sap": "8000000287", "nombre": "EXTERNO",
            "activo": True
        })
        self.db.tp_lines.find_one = AsyncMock(return_value={"codigo": "blanca", "activo": True})
        self.db.tp_technician_tariffs.find_one = AsyncMock(return_value=None)
        self.db.tp_technician_tariffs.update_one = AsyncMock()
        self.db.tp_technician_km_rates.find_one = AsyncMock(return_value=None)
        self.db.tp_technician_km_rates.update_one = AsyncMock()
        self.db.tp_special_tariffs.find_one = AsyncMock(return_value=None)
        self.db.tp_special_tariffs.update_one = AsyncMock()
        self.db.tool_technicians.find_one = AsyncMock(side_effect=AssertionError(
            "TallerPay no debe leer catalogo interno de tecnicos"))
        self.user = {"role": "admin", "id": "admin"}
        async def user(): return self.user
        async def perms(u): return {}
        self.catalogo, _ = create_catalogo_act_router(self.db, user, perms)
        self.liquidaciones, _ = create_liquidaciones_router(self.db, user, perms)

    @staticmethod
    def endpoint(router, path, method):
        return next(route.endpoint for route in router.routes
                    if route.path == path and method in route.methods)

    async def test_matrix_rate_checks_external_sap(self):
        action = self.endpoint(self.catalogo, "/matriz-tarifaria", "PUT")
        result = await action(MatrixIn(tecnico_codigo="8000000287",
                                   linea="blanca", nivel="SL", valor="15.00"), user=self.user)
        self.db.tp_workshops.find_one.assert_awaited_with(
            {"codigo_sap": "8000000287", "activo": True}, {"_id": 0})
        self.db.tp_technician_tariffs.update_one.assert_awaited()
        self.db.tool_technicians.find_one.assert_not_awaited()

    async def test_km_rate_checks_external_sap(self):
        action = self.endpoint(self.catalogo, "/tarifa-kilometraje", "PUT")
        await action(KilometerRateIn(tecnico_codigo="8000000287", valor_km="0.20"), user=self.user)
        self.db.tp_workshops.find_one.assert_awaited_with(
            {"codigo_sap": "8000000287", "activo": True}, {"_id": 0})
        self.db.tp_technician_km_rates.update_one.assert_awaited()

    async def test_reject_internal_only_technician(self):
        self.db.tp_workshops.find_one.return_value = None
        matrix = self.endpoint(self.catalogo, "/matriz-tarifaria", "PUT")
        with self.assertRaises(HTTPException) as exc:
            await matrix(MatrixIn(tecnico_codigo="INTERNAL",
                                  linea="blanca", nivel="SL", valor="15.00"), user=self.user)
        self.assertEqual(exc.exception.status_code, 404)
        self.db.tp_technician_tariffs.update_one.assert_not_awaited()

    async def test_special_tariff_checks_external_sap(self):
        action = self.endpoint(self.liquidaciones, "/liquidaciones/especiales", "PUT")
        await action(SpecialIn(tecnico_codigo="8000000287", linea="blanca",
                               categoria_resolucion="INSTALACION NIVEL 1", valor="35"), user=self.user)
        self.db.tp_workshops.find_one.assert_awaited_with(
            {"codigo_sap": "8000000287", "activo": True}, {"_id": 0})
        self.db.tp_special_tariffs.update_one.assert_awaited()

    async def test_selector_lists_external_even_without_tickets(self):
        """Los prestadores del módulo deben aparecer incluso sin tickets SAP en el mes."""
        self.db.tp_sap_tickets.aggregate.return_value.to_list = AsyncMock(return_value=[
            {"_id": "8000000287", "nombre": "Nombre SAP", "tickets": 4}
        ])
        self.db.tp_workshops.find.return_value.to_list = AsyncMock(return_value=[
            {"codigo_sap": "8000000287", "nombre": "EXTERNO UNO", "activo": True},
            {"codigo_sap": "8000000999", "nombre": "EXTERNO DOS", "activo": True},
        ])
        action = self.endpoint(self.liquidaciones, "/liquidaciones/tecnicos", "GET")
        result = await action(periodo="2026-10", user=self.user)
        self.db.tp_workshops.find.assert_called_with({"activo": True}, {"_id": 0})
        by_code = {item["codigo"]: item for item in result["items"]}
        self.assertEqual(len(by_code), 2)
        self.assertEqual(by_code["8000000287"]["tickets"], 4)
        self.assertEqual(by_code["8000000999"]["tickets"], 0)
        self.assertEqual(by_code["8000000999"]["nombre"], "EXTERNO DOS")
        self.db.tool_technicians.find_one.assert_not_awaited()

    async def test_preview_rejects_missing_external(self):
        self.db.tp_workshops.find_one.return_value = None
        action = self.endpoint(self.liquidaciones, "/liquidaciones/preview", "POST")
        with self.assertRaises(HTTPException) as exc:
            await action(DraftIn(tecnico_codigo="INTERNAL", periodo="2026-10"), user=self.user)
        self.assertEqual(exc.exception.status_code, 400)
        self.db.tool_technicians.find_one.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
