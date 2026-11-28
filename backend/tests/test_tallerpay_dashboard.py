"""Pruebas aisladas del dashboard de control de TallerPay."""
import unittest
from fastapi import FastAPI

from tallerpay.dashboard import settlement_values, approval_of, make_dashboard, create_dashboard_router


def settlement(identifier, month, technician, status, exp, com, no_pay=0, pending=0):
    return {
        "id": identifier, "periodo": month, "tecnico_codigo": technician,
        "tecnico_nombre": "Prestador " + technician,
        "estado": "CERRADO" if status == "APROBADO" else "BORRADOR",
        "estado_aprobacion": status,
        "created_at": month + "-10T10:00:00",
        "totales": {
            "CS_Exp": {"total": exp, "tickets": 2},
            "CS_Com": {"total": com, "tickets": 1},
            "CS_NoPago": {"total": no_pay, "tickets": 3},
            "PENDIENTE": {"total": pending, "tickets": 1},
        },
    }


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            settlement("a", "2026-10", "T1", "APROBADO", "100.25", "10.00", "500.00", "100.00"),
            settlement("b", "2026-10", "T2", "EN_ESPERA", "24.75", "5.00"),
            settlement("c", "2026-11", "T1", "EN_ESPERA", "40.00", "10.00"),
        ]
        self.workshops = [
            {"codigo_sap": "T1", "ciudad": "CUENCA", "nombre": "Prestador 1"},
            {"codigo_sap": "T2", "ciudad": "QUITO", "nombre": "Prestador 2"},
        ]

    def test_payable_excludes_no_payment_and_pending(self):
        self.assertEqual(str(settlement_values(self.rows[0])[0]), "110.25")
        self.assertEqual(settlement_values(self.rows[0])[1], 7)

    def test_total_and_status_partition(self):
        r = make_dashboard(self.rows, self.workshops)
        self.assertEqual(r["kpis"]["total_pagable"], "190.00")
        self.assertEqual(r["kpis"]["total_aprobado"], "110.25")
        self.assertEqual(r["kpis"]["total_en_espera"], "79.75")
        self.assertEqual(r["kpis"]["total_exp"], "165.00")
        self.assertEqual(r["kpis"]["total_com"], "25.00")
        self.assertEqual(r["kpis"]["tickets_no_pago"], 9)
        self.assertEqual(r["kpis"]["tickets_sin_estimacion"], 9)
        self.assertEqual(r["kpis"]["liquidaciones"], 3)
        self.assertEqual(r["kpis"]["tickets"], 21)
        self.assertEqual(len(r["meses"]), 2)
        self.assertEqual(r["kpis"]["prestadores"], 2)

    def test_all_filters_and_pagination(self):
        r = make_dashboard(self.rows, self.workshops, periodo="2026-10", ciudad="CUENCA",
                           tecnico="T1", aprobacion="APROBADO", estado="CERRADO")
        self.assertEqual(r["kpis"]["liquidaciones"], 1)
        self.assertEqual(r["kpis"]["total_pagable"], "110.25")
        empty = make_dashboard(self.rows, self.workshops, periodo="2026-10", ciudad="QUITO",
                               aprobacion="APROBADO")
        self.assertEqual(empty["kpis"]["liquidaciones"], 0)
        self.assertEqual(empty["kpis"]["promedio"], "0.00")
        self.assertEqual(len(make_dashboard(self.rows, self.workshops, pagina=2, limite=2)["detalle"]["items"]), 1)

    def test_savings_only_when_reference_available(self):
        first = {**self.rows[0], "totales": {
            **self.rows[0]["totales"],
            "CS_NoPago": {"total": "0.00", "tickets": 3,
                          "ahorro_estimado": "26.00", "tickets_sin_estimacion": 1},
        }}
        r = make_dashboard([first], self.workshops)
        self.assertEqual(r["kpis"]["total_pagable"], "110.25")
        self.assertEqual(r["kpis"]["ahorro_estimado"], "26.00")
        self.assertEqual(r["kpis"]["tickets_sin_estimacion"], 1)
        self.assertEqual([x["codigo"] for x in r["origen_recursos"]],
                         ["CS_Exp", "CS_Com", "CS_NoPago"])

    def test_missing_approval_is_waiting_not_paid(self):
        doc = {**self.rows[0], "estado_aprobacion": None}
        self.assertEqual(approval_of(doc), "EN_ESPERA")
        self.assertEqual(make_dashboard([doc], self.workshops)["kpis"]["total_aprobado"], "0")

    def test_no_city_and_snapshots(self):
        doc = {**self.rows[0], "tecnico_codigo": "UNKNOWN"}
        row = make_dashboard([doc], self.workshops)
        self.assertEqual(row["ciudades"][0]["ciudad"], "Sin ciudad")
        self.assertEqual(row["detalle"]["items"][0]["importe_pagable"], "110.25")

    def test_routes(self):
        async def user(): return {"role": "admin"}
        async def perms(_): return {}
        router = create_dashboard_router(object(), user, perms)
        self.assertIn(("GET", "/dashboard/control"),
                      {(m, r.path) for r in router.routes for m in r.methods})
        from tallerpay.router import create_tallerpay_router
        app = FastAPI()
        app.include_router(create_tallerpay_router(user, perms, db=object()))
        self.assertIn("/api/tallerpay/dashboard/control", app.openapi()["paths"])


if __name__ == "__main__":
    unittest.main()
