"""Pruebas de equivalencia entre SAP XML SpreadsheetML y XLSX convertido."""
import io
import asyncio
import unittest
from datetime import datetime
from openpyxl import Workbook
from tallerpay.sap_import import parse_sap_xlsx, parse_sap_file, parse_sap_xml, preview_summary, SS_NS, create_sap_router
from fastapi import UploadFile, HTTPException


def make_rows():
    header = [""] * 29
    header[1], header[3], header[8] = "Ticket", "Estado", "Fecha de solución"
    header[19], header[20] = "Categoría de servicio", "Técnico de servicios"
    a = [""] * 29
    a[1] = "Instalación comercial"
    a[2] = "1435400"
    a[3] = "Cerrado"
    a[8] = "14.10.2026"
    a[11] = "COMERCIAL KYWI S.A"
    a[12] = "FACTURADO"
    a[13] = "14.10.2026"
    a[18] = "INSTALACION NIVEL 1"
    a[19] = "GENERAL"
    a[20] = "CESAR FERNANDO"
    a[21] = "8000000147"
    a[22] = "Sin asignar"
    a[23] = "SG04AEAD02"
    a[26] = "Ruta Foránea"
    return header, a


class SAPXLSXTests(unittest.TestCase):
    def xlsx(self, original=True):
        wb = Workbook()
        ws = wb.active
        ws.title = "SAP exportado"
        if original:
            ws.append(["INDURAMA INDICADORES"])
            ws.append(["Enviados a", "26.11.2026"])
        header, a = make_rows()
        ws.append(header)
        ws.append(a)
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue()

    def xml(self):
        from xml.sax.saxutils import escape
        header, a = make_rows()
        def row(vals):
            cells = "".join(f'<Cell ss:Index="{i}"><Data ss:Type="String">{escape(v)}</Data></Cell>'
                            for i, v in enumerate(vals,1) if v)
            return f"<Row>{cells}</Row>"
        return (f'<?xml version="1.0"?><Workbook xmlns="{SS_NS}" xmlns:ss="{SS_NS}">'
                f'<Worksheet ss:Name="SAP"><Table>{row(header)}{row(a)}</Table></Worksheet></Workbook>').encode()

    def test_xlsx_detects_headers_and_fields(self):
        result = parse_sap_xlsx(self.xlsx())
        self.assertEqual(len(result["tickets"]), 1)
        self.assertEqual(result["errores"], [])
        ticket = result["tickets"][0]
        self.assertEqual(ticket["ticket_id"], "1435400")
        self.assertEqual(ticket["fecha_solucion"], "2026-10-14")
        self.assertEqual(ticket["codigo_act"], "SG04AEAD02")
        self.assertEqual(ticket["tecnico"], "CESAR FERNANDO")
        self.assertEqual(ticket["tecnico_codigo"], "8000000147")
        self.assertTrue(ticket["facturado"])
        self.assertTrue(ticket["es_foraneo"])
        self.assertEqual(preview_summary(result)["periodos"], {"2026-10": 1})

    def test_xml_and_xlsx_equivalent(self):
        a = parse_sap_file(self.xlsx(False), "sap.xlsx")["tickets"][0]
        b = parse_sap_file(self.xml(), "sap.xml")["tickets"][0]
        self.assertEqual({k:v for k,v in a.items() if k!="fila_origen"},
                         {k:v for k,v in b.items() if k!="fila_origen"})

    def test_real_layout_quito_jose_rafael_xml_and_xlsx(self):
        header, row = make_rows()
        row[2] = "1444645"
        row[8], row[13] = "29.10.2026", "29.10.2026"
        row[19] = "LAVADORAS_LAVAVAJILLAS_SECADORAS"
        row[20] = "JOSE RAFAEL LAZO GOMEZ"
        row[21] = "8000000287"
        from xml.sax.saxutils import escape as xml_escape
        def xml_row(values):
            return "<Row>" + "".join(
                f'<Cell ss:Index="{i}"><Data ss:Type="String">{xml_escape(str(v))}</Data></Cell>'
                for i, v in enumerate(values, 1) if v
            ) + "</Row>"
        xml_data = (f'<Workbook xmlns="{SS_NS}" xmlns:ss="{SS_NS}">'
                    f'<Worksheet ss:Name="SAP"><Table>{xml_row(header)}{xml_row(row)}</Table>'
                    '</Worksheet></Workbook>').encode()
        wb = Workbook()
        wb.active.append(header)
        wb.active.append(row)
        output = io.BytesIO()
        wb.save(output)
        for parsed in (parse_sap_xml(xml_data), parse_sap_xlsx(output.getvalue())):
            with self.subTest(hoja=parsed["hoja"]):
                self.assertFalse(parsed["errores"])
                self.assertEqual(len(parsed["tickets"]), 1)
                item = parsed["tickets"][0]
                self.assertEqual(item["tecnico"], "JOSE RAFAEL LAZO GOMEZ")
                self.assertEqual(item["tecnico_codigo"], "8000000287")
                self.assertEqual(item["periodo_solucion"], "2026-10")
                self.assertNotEqual(item["tecnico"], item["tecnico_codigo"])

    def test_shifted_technician_header_uses_matching_pair(self):
        header, row = make_rows()
        header[20] = ""
        header[21] = "Técnico de servicios"
        row[21] = "JOSE RAFAEL LAZO GOMEZ"
        row[22] = "8000000287"
        wb = Workbook()
        wb.active.append(header)
        wb.active.append(row)
        output = io.BytesIO()
        wb.save(output)
        parsed = parse_sap_xlsx(output.getvalue())
        self.assertEqual(parsed["errores"], [])
        self.assertEqual(parsed["tickets"][0]["tecnico_codigo"], "8000000287")

    def test_reject_name_imported_as_technician_code(self):
        header, row = make_rows()
        row[21] = "JOSE RAFAEL LAZO GOMEZ"
        wb = Workbook()
        wb.active.append(header)
        wb.active.append(row)
        output = io.BytesIO()
        wb.save(output)
        parsed = parse_sap_xlsx(output.getvalue())
        self.assertEqual(len(parsed["tickets"]), 0)
        self.assertIn("código de técnico no numérico", parsed["errores"][0])

    def test_duplicate_in_xlsx(self):
        wb = Workbook()
        ws = wb.active
        h, a = make_rows()
        ws.append(h)
        ws.append(a)
        ws.append(a)
        buf = io.BytesIO()
        wb.save(buf)
        result = parse_sap_xlsx(buf.getvalue())
        self.assertEqual(len(result["tickets"]), 1)
        self.assertEqual(len(result["errores"]), 1)

    def test_invalid_start_date_is_warning_not_error(self):
        wb = Workbook()
        ws = wb.active
        header, row = make_rows()
        row[28] = "#"
        ws.append(header)
        ws.append(row)
        out = io.BytesIO()
        wb.save(out)
        result = parse_sap_xlsx(out.getvalue())
        self.assertEqual(result["errores"], [])
        self.assertEqual(len(result["tickets"]), 1)
        self.assertIsNone(result["tickets"][0]["inicio_prometida"])
        self.assertEqual(result["tickets"][0]["inicio_prometida_original"], "#")
        summary = preview_summary(result)
        self.assertEqual(summary["total_advertencias"], 1)
        self.assertEqual(summary["total_validos"], 1)

    def test_sap_hash_dates_are_missing_not_invalid(self):
        # Casos reales del reporte SAP: solucion I/N y compra O pueden venir '#'.
        wb = Workbook()
        ws = wb.active
        header, row = make_rows()
        row[2] = "1377309"
        row[7] = "28.07.2026"    # H: fecha de creacion
        row[8] = "#"             # I: fecha de solucion
        row[9] = "30.07.2026"    # J: finalizacion, no debe sustituir solucion
        row[13] = "#"            # N: segunda fecha de solucion
        row[14] = "#"            # O: fecha de compra
        row[28] = "#"            # AC: inicio prometida
        ws.append(header)
        ws.append(row)
        output = io.BytesIO()
        wb.save(output)
        result = parse_sap_xlsx(output.getvalue())
        self.assertEqual(result["errores"], [])
        self.assertEqual(len(result["tickets"]), 1)
        ticket = result["tickets"][0]
        self.assertIsNone(ticket["fecha_solucion"])
        self.assertIsNone(ticket["fecha_compra"])
        self.assertIsNone(ticket["inicio_prometida"])
        self.assertEqual(ticket["fecha_finalizacion"], "2026-07-30")
        self.assertEqual(ticket["periodo_solucion"], None)
        self.assertTrue(ticket["no_pagable"])
        self.assertIn("SIN_FECHA_SOLUCION", ticket["motivos"])
        self.assertEqual(preview_summary(result)["total_advertencias"], 1)

    def test_xml_hash_dates_are_missing_not_invalid(self):
        from xml.sax.saxutils import escape as xml_escape
        header, row = make_rows()
        row[2] = "1399256"
        row[7] = "26.08.2026"
        row[8] = "#"
        row[9] = "26.08.2026"
        row[13] = "#"
        row[14] = "#"
        row[28] = "#"
        def as_xml(values):
            return "<Row>" + "".join(
                f'<Cell ss:Index="{i}"><Data ss:Type="String">{xml_escape(str(v))}</Data></Cell>'
                for i, v in enumerate(values, 1) if v
            ) + "</Row>"
        source = (f'<Workbook xmlns="{SS_NS}" xmlns:ss="{SS_NS}">'
                  f'<Worksheet ss:Name="SAP"><Table>{as_xml(header)}{as_xml(row)}</Table></Worksheet>'
                  '</Workbook>').encode()
        parsed = parse_sap_xml(source)
        self.assertEqual(parsed["errores"], [])
        self.assertIsNone(parsed["tickets"][0]["fecha_solucion"])
        self.assertIn("SIN_FECHA_SOLUCION", parsed["tickets"][0]["motivos"])

    def test_malformed_non_placeholder_solution_date_still_blocks(self):
        wb = Workbook()
        ws = wb.active
        h, row = make_rows()
        row[8] = "99.99.2026"
        row[13] = "99.99.2026"
        ws.append(h)
        ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        result = parse_sap_xlsx(buf.getvalue())
        self.assertEqual(len(result["tickets"]), 0)
        self.assertEqual(len(result["errores"]), 1)

    def test_confirmation_calls_same_xml_xlsx_reader_as_preview(self):
        # Regresión: el POST de confirmación llamaba antes a read_xml,
        # función inexistente tras añadir soporte XLSX.
        async def fake_current_user():
            return {"role": "admin"}
        async def fake_perms(user):
            return {}
        router, _ = create_sap_router(object(), fake_current_user, fake_perms)
        preview = next(x.endpoint for x in router.routes if x.path == "/sap/preview")
        confirm = next(x.endpoint for x in router.routes if x.path == "/sap/import")
        async def call_bad(endpoint):
            file = UploadFile(filename="invalido.csv", file=io.BytesIO(b"not excel"))
            try:
                await endpoint(file=file, user={"role": "admin"})
            finally:
                await file.close()
        for action in (preview, confirm):
            with self.subTest(endpoint=action.__name__):
                with self.assertRaises(HTTPException) as ctx:
                    asyncio.run(call_bad(action))
                self.assertEqual(ctx.exception.status_code, 400)

    def test_reject_unsupported_extension(self):
        with self.assertRaises(ValueError):
            parse_sap_file(self.xlsx(), "sap.csv")

    def test_date_cells(self):
        wb = Workbook()
        ws = wb.active
        h,a = make_rows()
        a[8] = datetime(2026,10,14)
        a[13] = datetime(2026,10,14)
        ws.append(h)
        ws.append(a)
        buf = io.BytesIO()
        wb.save(buf)
        self.assertEqual(parse_sap_xlsx(buf.getvalue())["tickets"][0]["fecha_solucion"], "2026-10-14")


if __name__ == "__main__":
    unittest.main()
