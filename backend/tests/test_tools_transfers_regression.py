"""Regresiones del flujo de traspasos: PDF/email fallan sin invalidar inventario."""
import ast
import asyncio
import logging
import os
import unittest
import uuid
from datetime import datetime, timezone
from html import escape
from typing import Optional
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from starlette.responses import StreamingResponse


class FakeCursor:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, limit):
        return self.docs[:limit]


class FakeCollection:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]
        self.fail_insert = False

    async def find_one(self, query, projection=None):
        for document in self.docs:
            if all(document.get(key) == value for key, value in query.items()):
                return dict(document)
        return None

    def find(self, query, projection=None):
        options = query.get("id", {}).get("$in", [])
        return FakeCursor([dict(d) for d in self.docs if d.get("id") in options])

    async def update_one(self, query, update):
        for document in self.docs:
            if all(document.get(key) == value for key, value in query.items()):
                for key, value in update.get("$set", {}).items():
                    document[key] = value
                for key in update.get("$unset", {}):
                    document.pop(key, None)
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)

    async def insert_one(self, doc):
        if self.fail_insert:
            raise RuntimeError("Falla de base de datos simulada")
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=doc.get("id"))

    async def delete_many(self, query):
        self.docs = [doc for doc in self.docs
                     if not all(doc.get(key) == value for key, value in query.items())]


class FakeDB:
    def __init__(self):
        self.tool_warehouses = FakeCollection([
            {"id": "central", "nombre": "Bodega Central", "ciudad": "CENTRAL", "email": "central@example.com"},
            {"id": "ambato", "nombre": "Bodega Ambato", "ciudad": "AMBATO", "email": "ambato@example.com"},
        ])
        self.tools = FakeCollection([
            {"id": "t1", "tool_id": "TL-0003", "marca": "ACME", "modelo": "Prueba", "serie": "P5", "valor": 5},
        ])
        self.tool_assignments = FakeCollection([
            {"id": "a1", "tool_id": "t1", "warehouse_id": "central",
             "destination_type": "warehouse", "estado": "Vigente",
             "fecha_devolucion": None},
        ])
        self.users = FakeCollection([{"id": "u1", "name": "Usuario", "email": "usuario@example.com"}])
        self.tool_transfers = FakeCollection()
        self.tool_assignment_batches = FakeCollection()
        self.tool_technicians = FakeCollection([
            {"id": "tech1", "nombre": "Alex", "apellido": "Prueba", "ciudad": "AMBATO"}
        ])


def load_handler(name, db, pdf, email):
    source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    node.decorator_list = []
    # Dependencias de FastAPI se resuelven en ejecución normal; pruebas invocan la función directamente.
    node.args.defaults = []
    async def permission(resource, user):
        return None
    namespace = {
        "db": db, "uuid": uuid, "datetime": datetime, "timezone": timezone,
        "HTTPException": HTTPException, "logging": logging, "os": os,
        "escape": escape, "_require_resource_edit": permission,
        "_build_assignment_pdf": pdf, "_assignment_pdf_from_batch": pdf, "_send_email": email,
        "_num": lambda value: float(value or 0), "EMAIL_FROM_NAME": "Control de Flota",
        "StreamingResponse": StreamingResponse, "TransferIn": object,
    }
    module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
    exec(compile(module, str(Path(__file__)), "exec"), namespace)
    return namespace[name]


class TransferRegressionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = FakeDB()
        self.user = {"id": "u1", "username": "test"}
        self.payload = SimpleNamespace(
            tool_ids=["t1"], from_warehouse_id="central", to_warehouse_id="ambato", notas="prueba",
        )

    async def test_pdf_and_email_failure_do_not_invalidate_movement(self):
        def pdf(*args, **kwargs):
            raise RuntimeError("PDF no disponible")
        async def email(**kwargs):
            raise RuntimeError("SMTP no disponible")
        handler = load_handler("create_transfer", self.db, pdf, email)
        result = await handler(self.payload, self.user)
        self.assertTrue(result["traspaso_confirmado"])
        self.assertFalse(result["pdf_disponible"])
        self.assertEqual(len(self.db.tool_transfers.docs), 1)
        self.assertIsNone(self.db.tool_transfers.docs[0]["pdf_hex"])
        current = [d for d in self.db.tool_assignments.docs if d["estado"] == "Vigente"]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["warehouse_id"], "ambato")
        self.assertGreater(len(result["emails_omitidos"]), 0)
        # El intento de repetir el mismo traslado no crea duplicados.
        with self.assertRaises(HTTPException) as error:
            await handler(self.payload, self.user)
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(len(self.db.tool_transfers.docs), 1)

    async def test_database_failure_compensates_movement(self):
        self.db.tool_transfers.fail_insert = True
        def pdf(*args, **kwargs):
            return b"%PDF-1.4"
        async def email(**kwargs):
            return "sent"
        handler = load_handler("create_transfer", self.db, pdf, email)
        with self.assertRaises(HTTPException) as error:
            await handler(self.payload, self.user)
        self.assertEqual(error.exception.status_code, 503)
        current = [d for d in self.db.tool_assignments.docs if d["estado"] == "Vigente"]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["warehouse_id"], "central")
        self.assertEqual(len(self.db.tool_transfers.docs), 0)

    async def test_corrupt_assignment_pdf_is_regenerated_without_new_assignment(self):
        batch_id = "batch-one"
        self.db.tool_assignment_batches.docs.append({
            "id": batch_id, "technician_id": "tech1", "tool_ids": ["t1"],
            "pdf_hex": "INVALID_HEX", "codigo": "AS-2026-000001",
            "creator_name": "Usuario",
        })
        def pdf(*args, **kwargs):
            return b"%PDF-1.4 assignment restored"
        async def email(**kwargs):
            return "sent"
        download = load_handler("get_batch_pdf", self.db, pdf, email)
        result = await download(batch_id, self.user)
        self.assertIsInstance(result, StreamingResponse)
        saved = self.db.tool_assignment_batches.docs[0]
        self.assertTrue(bytes.fromhex(saved["pdf_hex"]).startswith(b"%PDF-"))
        self.assertEqual(len(self.db.tool_assignments.docs), 1)

    async def test_corrupt_transfer_pdf_is_regenerated(self):
        def pdf(*args, **kwargs):
            return b"%PDF-1.4 test regenerated"
        async def email(**kwargs):
            return "sent"
        create = load_handler("create_transfer", self.db, pdf, email)
        created = await create(self.payload, self.user)
        self.db.tool_transfers.docs[0]["pdf_hex"] = "CORRUPT_HEX"
        download = load_handler("get_transfer_pdf", self.db, pdf, email)
        result = await download(created["batch_id"], self.user)
        self.assertIsInstance(result, StreamingResponse)
        self.assertTrue(bytes.fromhex(self.db.tool_transfers.docs[0]["pdf_hex"]).startswith(b"%PDF-"))

    def test_current_technician_inventory_pdf_only_vigente(self):
        source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
                    and n.name == "_build_current_technician_inventory_pdf")
        namespace = {"datetime": datetime, "escape": escape}
        module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
        exec(compile(module, "server.py", "exec"), namespace)
        generate = namespace["_build_current_technician_inventory_pdf"]
        tech = {"id": "tech1", "nombre": "Alex", "apellido": "Sudario Reyes",
                "codigo": "0924098098", "ciudad": "AMBATO"}
        active = [
            {"tool_code": "TL-0001", "tool_marca": "ACME", "tool_modelo": "PRUEBA 3",
             "tool_serie": "SER-1", "fecha_asignacion": "2026-11-28",
             "tool_valor": 3, "estado": "Vigente"},
            {"tool_code": "TL-0002", "tool_marca": "ACME", "tool_modelo": "PRUEBA 4",
             "tool_serie": "SER-2", "fecha_asignacion": "2026-11-28",
             "tool_valor": 4, "estado": "Vigente"},
        ]
        for items in (active, []):
            with self.subTest(count=len(items)):
                pdf = generate(tech, items, "Usuario")
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertGreater(len(pdf), 500)
        try:
            from pypdf import PdfReader
        except ImportError:
            return
        from io import BytesIO
        content = "\\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(generate(tech, active, "Usuario"))).pages)
        self.assertIn("TL-0001", content)
        self.assertIn("TL-0002", content)
        self.assertIn("7.00", content)

    def test_metrology_frequency_and_status(self):
        from datetime import date, timedelta
        source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
        functions = {n.name: n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}
        namespace = {"datetime": datetime, "timezone": timezone, "timedelta": timedelta,
                     "HTTPException": HTTPException}
        for name in ("_tool_due_date", "_metrology_status", "_metrology_next_date"):
            node = functions[name]
            module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
            exec(compile(module, "server.py", "exec"), namespace)
        status = namespace["_metrology_status"]
        next_date = namespace["_metrology_next_date"]
        today = date(2026, 12, 28)
        self.assertEqual(status({}, today=today), "Sin configurar")
        self.assertEqual(status({"metrologia_proxima_calibracion": "2027-01-05"}, today=today), "OK")
        self.assertEqual(status({"metrologia_proxima_calibracion": "2027-01-02"}, today=today), "Cercano")
        self.assertEqual(status({"metrologia_proxima_calibracion": "2026-12-28"}, today=today), "Cercano")
        self.assertEqual(status({"metrologia_proxima_calibracion": "2026-12-27"}, today=today), "Atrasado")
        self.assertEqual(next_date(date(2026, 1, 31), "Mensual").isoformat(), "2026-02-28")
        self.assertEqual(next_date(date(2026, 8, 31), "Semestral").isoformat(), "2027-02-28")
        self.assertEqual(next_date(date(2024, 2, 29), "Anual").isoformat(), "2025-02-28")
        with self.assertRaises(HTTPException):
            next_date(date(2026, 12, 28), "Semanal")
        with self.assertRaises(HTTPException):
            namespace["_tool_due_date"]("31-12-2026")

    def test_tool_image_validation(self):
        import base64
        from typing import Optional
        source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body
                    if isinstance(n, ast.FunctionDef) and n.name == "_validate_tool_image")
        namespace = {"Optional": Optional, "re": __import__("re"), "HTTPException": HTTPException}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                     "server.py", "exec"), namespace)
        verify = namespace["_validate_tool_image"]
        sample = bytes.fromhex("ffd8ff") + b"x" * 100
        good = "data:image/jpeg;base64," + base64.b64encode(sample).decode()
        self.assertEqual(verify(good, required=True), good)
        for invalid in (None, "data:text/html;base64,PGgxPg==",
                        "data:image/jpeg;base64,SGVsbG8=", "data:image/jpeg;base64,%%"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(HTTPException):
                    verify(invalid, required=True)

    def test_city_inventory_pdf_multiple_technicians_and_pages(self):
        source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
                    and n.name == "_build_city_current_inventory_pdf")
        namespace = {"datetime": datetime, "escape": escape}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                     "server.py", "exec"), namespace)
        techs = [
            {"id": "a", "nombre": "Ana", "apellido": "Prueba", "codigo": "1001", "ciudad": "AMBATO"},
            {"id": "b", "nombre": "Beto", "apellido": "Prueba", "codigo": "1002", "ciudad": "AMBATO"},
            {"id": "c", "nombre": "Carla", "apellido": "Prueba", "codigo": "1003", "ciudad": "AMBATO"},
        ]
        items = [
            {"technician_id": "a" if i % 2 else "b", "tool_code": f"TL-{i:04d}",
             "tool_marca": "ACME", "tool_modelo": "Modelo", "tool_serie": f"S{i}",
             "fecha_asignacion": "2026-11-28", "tool_valor": 5}
            for i in range(70)
        ]
        result = namespace["_build_city_current_inventory_pdf"]("AMBATO", techs, items, "Usuario")
        self.assertTrue(result.startswith(b"%PDF-"))
        self.assertGreater(len(result), 1200)

    def test_real_reportlab_generates_warehouse_inventory_pdf(self):
        source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body
                    if isinstance(n, ast.FunctionDef) and n.name == "_build_inventory_pdf")
        namespace = {"datetime": datetime, "escape": escape}
        module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
        exec(compile(module, "server.py", "exec"), namespace)
        make_pdf = namespace["_build_inventory_pdf"]
        wh = {"id": "ambato", "nombre": "Bodega Ambato", "ciudad": "AMBATO"}
        items = [
            {"tool_code": "TL-0001", "marca": "ACME", "modelo": "PRUEBA 3",
             "serie": "PRUEBA 3", "fecha_compra": None, "fecha_ingreso": "2026-11-28", "valor": 3},
            {"tool_code": "TL-0002", "marca": "ACME", "modelo": "PRUEBA & 4",
             "serie": "PRUEBA 4", "fecha_compra": None, "fecha_ingreso": "2026-11-28", "valor": 4},
            {"tool_code": "TL-0003", "marca": "ACME", "modelo": "PRUEBA 5",
             "serie": "PRUEBA 5", "fecha_compra": None, "fecha_ingreso": "2026-11-28", "valor": 5},
        ]
        for current in (items, []):
            with self.subTest(count=len(current)):
                generated = make_pdf(wh, current, "Usuario")
                self.assertTrue(generated.startswith(b"%PDF-"))
                self.assertGreater(len(generated), 500)

    def test_real_reportlab_generates_assignment_and_transfer_pdf(self):
        source = Path(__file__).parents[1].joinpath("server.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body
                    if isinstance(n, ast.FunctionDef) and n.name == "_build_assignment_pdf")
        namespace = {"Optional": Optional, "datetime": datetime, "escape": escape}
        module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
        exec(compile(module, "server.py", "exec"), namespace)
        make_pdf = namespace["_build_assignment_pdf"]
        sample_tools = [{"id": "t1", "tool_id": "TL-0001", "marca": "ACME",
                         "modelo": "Equipo & medición", "serie": "XYZ-01",
                         "valor": 35.5, "fecha_compra": None}]
        tech = {"nombre": "Alex", "apellido": "Prueba", "ciudad": "AMBATO",
                "codigo": None, "cedula": None, "email": None}
        origin = {"nombre": "Central", "ciudad": "CUENCA"}
        dest = {"nombre": "Bodega Ambato", "ciudad": "AMBATO"}
        for kind, recipient in (("technician", tech), ("transfer", {"from": origin, "to": dest})):
            with self.subTest(kind=kind):
                pdf_bytes = make_pdf(recipient, sample_tools, "batch1234",
                                     "Usuario", kind=kind, title="Acta de pruebas & control")
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
                self.assertGreater(len(pdf_bytes), 500)

    async def test_pdf_can_be_regenerated_from_transfer_history(self):
        def pdf(*args, **kwargs):
            return b"%PDF-1.4 test"
        async def email(**kwargs):
            return "sent"
        create = load_handler("create_transfer", self.db, pdf, email)
        created = await create(self.payload, self.user)
        self.db.tool_transfers.docs[0]["pdf_hex"] = None
        download = load_handler("get_transfer_pdf", self.db, pdf, email)
        result = await download(created["batch_id"], self.user)
        self.assertIsInstance(result, StreamingResponse)
        self.assertTrue(self.db.tool_transfers.docs[0]["pdf_hex"].startswith("25504446"))


if __name__ == "__main__":
    unittest.main()
