"""Importación SAP Analytics SpreadsheetML 2003 (XML) para TallerPay.

Lee la estructura real: encabezado en fila 16; asunto columna B y ticket columna C.
No calcula ni aprueba pagos. Nunca reescribe tickets ya importados.
"""
import hashlib
import re
import uuid
from collections import Counter
from datetime import datetime
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from pymongo.errors import BulkWriteError

from .common import clean, now_iso
from .payment_rules import payment_eligibility

SS_NS = "urn:schemas-microsoft-com:office:spreadsheet"
SS = "{" + SS_NS + "}"
MAX_BYTES = 12 * 1024 * 1024
MAX_ROWS = 50000
# Posiciones físicas de la tabla SpreadsheetML, no posiciones de una lista comprimida.
FIELDS = {
    "asunto": 2, "ticket_id": 3, "estado": 4, "centro_servicio": 5,
    "marca": 6, "categoria_resolucion": 7, "fecha_creacion": 8,
    "fecha_solucion": 9, "fecha_finalizacion": 10,
    "cadena": 12, "tipo_cobertura": 13, "fecha_compra": 15,
    "serie": 16, "producto_codigo": 17, "producto_descripcion": 18,
    "resolucion": 19, "categoria_servicio": 20,
    "tecnico": 21, "tecnico_codigo": 22,
    "causa_no_solucion": 23, "codigo_act": 24,
    "centro_codigo": 26, "ruta": 27, "ruta_codigo": 28,
    "inicio_prometida": 29,
}
DATE_FIELDS = {"fecha_creacion", "fecha_solucion", "fecha_finalizacion", "fecha_compra", "inicio_prometida"}


# Encabezados físicos del reporte SAP. Se identifican los campos cuya cabecera
# original viene vacía sin desplazar ninguna columna.
SAP_TEMPLATE_HEADERS = [
    "", "Ticket", "Número de ticket", "Estado", "Equipo de servicio y soporte",
    "Marca", "Categoría de resolución", "Creado el", "Fecha de solución",
    "Fecha de finalización", "Cliente", "Cadena", "Tipo Cobertura",
    "Fecha de solución", "Fecha de compra", "Nº Serie Producto", "Producto",
    "Descripción del producto", "Resolución", "Categoría de servicio",
    "Técnico de servicios", "Código de técnico", "Causa no Solución",
    "ID de categoría de resolución", "Equipo de servicio y soporte",
    "Código de centro de servicio", "Equipo de técnicos de servicios",
    "Código de ruta", "Fecha de Inicio Prometida",
]


def build_sap_template():
    """Plantilla vacía compatible con parse_sap_xlsx; no incluye tickets ficticios."""
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.comments import Comment
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "SAP"
    ws.append(SAP_TEMPLATE_HEADERS)
    ws.freeze_panes = "D2"
    important = {2, 3, 9, 21, 22, 23, 24, 27, 29}
    for idx, cell in enumerate(ws[1], 1):
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F766E" if idx in important else "102C44")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(idx)].width = max(14, min(36, len(str(cell.value or "")) + 5))
    ws.row_dimensions[1].height = 32
    ws.column_dimensions["A"].width = 8
    ws.column_dimensions["B"].width = 46
    # Keep ticket, technician and item identifiers as text (including leading zeros).
    for col in (3, 16, 17, 22, 24, 26, 28):
        for row in range(2, 502):
            ws.cell(row, col).number_format = "@"
    for col in (8, 9, 10, 14, 15, 29):
        for row in range(2, 502):
            ws.cell(row, col).number_format = "dd/mm/yyyy"
    notes = {
        "A1": "Columna reservada de SAP; mantener vacía.",
        "B1": "Asunto o descripción del ticket; la cabecera Ticket es la que espera SAP.",
        "C1": "Identificador del ticket actual. No ingresar el asunto aquí.",
        "I1": "Fecha de solución del ticket. Debe coincidir con N si se completa N.",
        "U1": "Nombre del técnico de servicios.",
        "V1": "Código numérico del técnico, de 6 a 15 dígitos, o vacío si no está asignado.",
        "X1": "Código ACT (ID de categoría de resolución).",
        "Z1": "Código del centro de servicio.",
        "AA1": "Nombre de la ruta/equipo de técnicos de servicios.",
        "AB1": "Código de ruta.",
    }
    for address, message in notes.items():
        ws[address].comment = Comment(message, "TallerPay")
    guide = wb.create_sheet("Instrucciones")
    guide.append(["Columna / tema", "Instrucción"])
    for row in [
        ("Carga", "Completa la hoja SAP desde la fila 2, sin mover ni eliminar columnas. No introducir datos en esta hoja."),
        ("A", "Mantener vacía; es una columna reservada del reporte original."),
        ("B / C", "B: asunto. C: identificador del ticket actual. Mantener la cabecera Ticket en B."),
        ("H / I / J / N / O / AC", "Fechas Excel o texto DD/MM/AAAA; I y N deben coincidir si ambas están presentes. Usa # o vacío si SAP no registra una fecha."),
        ("P / Q / R", "Serie, código del producto y descripción del producto."),
        ("U / V", "Nombre del técnico y su código numérico (6 a 15 dígitos); conservar ceros iniciales."),
        ("W / X", "Causa de no solución y código ACT."),
        ("Y / Z / AA / AB", "Equipo operativo, código de centro, ruta y código de ruta, según el reporte original."),
        ("Validación", "No repetir identificadores. Usa Verificar y previsualizar antes de confirmar la importación."),
    ]:
        guide.append(row)
    for cell in guide[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="102C44")
    guide.column_dimensions["A"].width = 25
    guide.column_dimensions["B"].width = 100
    guide.freeze_panes = "A2"
    for row in guide.iter_rows(min_row=2):
        row[1].alignment = Alignment(wrap_text=True, vertical="center")
        guide.row_dimensions[row[1].row].height = 33
    out = BytesIO()
    wb.save(out)
    out.seek(0)
    return out


def parse_date(raw):
    raw = clean(raw)
    # SAP exporta '#' cuando el campo de fecha no contiene información.
    # Estos marcadores son ausencia de fecha, NO una fecha mal formada.
    if not raw or raw in {"#", "-", "—", ".."}:
        return None
    # Timestamp SAP: '19.10.2026 05:00:00 UTC-5' -> fecha local de negocio.
    value = raw[:10]
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Fecha inválida: {raw[:45]}")


def _cells(row):
    """Respeta ss:Index y ss:MergeAcross; celdas vacías no desplazan columnas."""
    cells = {}
    pos = 0
    for cell in row.findall(SS + "Cell"):
        raw_index = cell.get(SS + "Index")
        if raw_index:
            try:
                pos = int(raw_index)
            except ValueError:
                raise ValueError("Índice de columna SAP inválido")
        else:
            pos += 1
        if pos < 1 or pos > 1024:
            raise ValueError("Archivo SAP con índice de columna fuera de rango")
        value = cell.find(SS + "Data")
        cells[pos] = clean(value.text) if value is not None else ""
        span = cell.get(SS + "MergeAcross")
        if span:
            pos += int(span)
    return cells


def technician_column_pair(header):
    """Identifica la dupla nombre/código técnico usando las columnas físicas SAP.

    U contiene Técnico de servicios y V el código (cabecera V puede estar vacía).
    Si SAP desplaza ambas columnas en otro layout, utiliza su cabecera real.
    Nunca tomar Categoría de servicio como nombre ni el nombre como código.
    """
    from unicodedata import normalize, category
    def key(value):
        raw = normalize("NFD", str(value or "").casefold())
        return "".join(c for c in raw if category(c) != "Mn").strip()
    matches = [column for column, label in header.items()
               if key(label) == "tecnico de servicios"]
    if len(matches) != 1:
        raise ValueError("Formato SAP incompatible: no se identifica la columna 'Técnico de servicios'")
    name_col = matches[0]
    code_col = name_col + 1
    if name_col < 2 or code_col > 1024:
        raise ValueError("Formato SAP incompatible: falta columna de código del técnico")
    return name_col, code_col


def assign_technician_fields(record, source, cols, row_number, ticket_id):
    name_col, code_col = cols
    name = clean(source.get(name_col, ""))
    code = clean(source.get(code_col, ""))
    if code in {"#", "-", "—", "..", "Sin asignar"}:
        code = ""
    elif code and not re.fullmatch(r"\d{6,15}", code):
        raise ValueError(
            f"Fila {row_number} (ticket {ticket_id}): código de técnico no numérico "
            f"en columna {code_col}; revisar estructura SAP"
        )
    record["tecnico"] = name
    record["tecnico_codigo"] = code


def is_foraneo(route, code):
    from unicodedata import normalize, category
    raw = normalize("NFD", f"{route} {code}".upper())
    normalized = "".join(c for c in raw if category(c) != "Mn")
    return "FORAN" in normalized


def parse_sap_xml(content):
    if len(content) > MAX_BYTES:
        raise ValueError("El archivo supera el máximo de 12 MB")
    # xml.etree no debe procesar DTD o entidades suministradas por usuarios.
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", content, re.I):
        raise ValueError("No se permiten declaraciones DTD ni entidades XML")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"XML SAP inválido: {exc}") from exc
    if root.tag != SS + "Workbook":
        raise ValueError("El XML no es un libro de Excel SpreadsheetML SAP")
    sheets = root.findall(SS + "Worksheet")
    if not sheets:
        raise ValueError("El libro SAP no contiene hojas")
    tickets, errors, seen = [], [], set()
    source_sheet = None
    found_header = False
    for sheet in sheets:
        table = sheet.find(SS + "Table")
        if table is None:
            continue
        header_found_here = False
        technician_cols = None
        excel_row = 0
        for row in table.findall(SS + "Row"):
            excel_row = int(row.get(SS + "Index", excel_row + 1))
            cells = _cells(row)
            if not header_found_here:
                if (cells.get(2, "").casefold() == "ticket" and
                        cells.get(4, "").casefold() == "estado" and
                        "soluci" in cells.get(9, "").casefold()):
                    header_found_here = True
                    found_header = True
                    source_sheet = sheet.get(SS + "Name", "SAP")
                    technician_cols = technician_column_pair(cells)
                continue
            # Evita filas totalizadoras, sin ID de ticket, sin datos.
            ticket_id = cells.get(3, "").strip()
            if not ticket_id:
                if any(cells.get(k, "") for k in (2, 4, 9, 22, 24)):
                    errors.append(f"Fila {excel_row}: ticket sin identificador en columna C")
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", ticket_id):
                errors.append(f"Fila {excel_row}: identificador de ticket inválido")
                continue
            if ticket_id in seen:
                errors.append(f"Fila {excel_row}: ticket duplicado en el archivo: {ticket_id}")
                continue
            seen.add(ticket_id)
            record = {key: cells.get(col, "") for key, col in FIELDS.items()}
            record["ticket_id"] = ticket_id
            try:
                assign_technician_fields(record, cells, technician_cols, excel_row, ticket_id)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            original_start = record["inicio_prometida"]
            record["inicio_prometida_original"] = original_start
            try:
                for field in DATE_FIELDS - {"inicio_prometida"}:
                    record[field] = parse_date(record[field])
                try:
                    record["inicio_prometida"] = parse_date(original_start)
                    if original_start.strip() in {"#", "-", "—", ".."}:
                        record["advertencia_inicio_prometida"] = (
                            f"Fila {excel_row} (ticket {ticket_id}): sin fecha de Inicio Prometida (SAP: {original_start})"
                        )
                except ValueError:
                    record["inicio_prometida"] = None
                    record["advertencia_inicio_prometida"] = (
                        f"Fila {excel_row} (ticket {ticket_id}): fecha de Inicio Prometida no válida: {original_start}"
                    )
            except ValueError as exc:
                errors.append(f"Fila {excel_row} (ticket {ticket_id}): {exc}")
                continue
            # El reporte original repite fecha de solución en las columnas I y N.
            alternate_date = cells.get(14, "")
            if alternate_date and record["fecha_solucion"]:
                try:
                    if parse_date(alternate_date) != record["fecha_solucion"]:
                        errors.append(f"Fila {excel_row}: fechas de solución I/N no coinciden")
                        continue
                except ValueError:
                    errors.append(f"Fila {excel_row}: segunda fecha de solución inválida")
                    continue
            record["periodo_solucion"] = record["fecha_solucion"][:7] if record["fecha_solucion"] else None
            record["es_foraneo"] = is_foraneo(record["ruta"], record["ruta_codigo"])
            record["facturado"] = record["tipo_cobertura"].strip().upper() == "FACTURADO"
            record.update(payment_eligibility(record))
            record["fila_origen"] = excel_row
            tickets.append(record)
            if len(tickets) > MAX_ROWS:
                raise ValueError("El archivo SAP supera el máximo de 50.000 tickets")
        if header_found_here:
            break
    if not found_header:
        raise ValueError("No se encontró el encabezado SAP (Ticket B, Estado D, Fecha solución I)")
    return {"hoja": source_sheet, "tickets": tickets, "errores": errors}


def parse_sap_xlsx(content):
    """Acepta un Excel convertido desde SAP, con las columnas originales y sus vacíos.

    Localiza la fila de encabezados por nombre: B=Ticket, D=Estado, I=Fecha de solución.
    Admite hojas renombradas y fechas Excel tipo datetime; no depende de que la fila sea 16.
    """
    from io import BytesIO
    import openpyxl
    if len(content) > MAX_BYTES:
        raise ValueError("El archivo supera el máximo de 12 MB")
    try:
        wb = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("Archivo Excel .xlsx inválido") from exc
    try:
        for sheet in wb.worksheets:
            found = False
            technician_cols = None
            tickets, errors, seen = [], [], set()
            for row_num, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                if row_num > MAX_ROWS + 200:
                    raise ValueError("El Excel supera el máximo de 50.000 tickets")
                def at(col):
                    value = row[col - 1] if len(row) >= col else None
                    if value is None:
                        return ""
                    if isinstance(value, datetime):
                        return value.strftime("%d.%m.%Y")
                    from datetime import date
                    if isinstance(value, date):
                        return value.strftime("%d.%m.%Y")
                    if isinstance(value, (int, float)) and float(value).is_integer():
                        return str(int(value))
                    return clean(value)
                if not found:
                    if (at(2).casefold() == "ticket" and
                            at(4).casefold() == "estado" and
                            "soluci" in at(9).casefold()):
                        found = True
                        technician_cols = technician_column_pair({i: at(i) for i in range(1, len(row) + 1)})
                    continue
                ticket_id = at(3)
                if not ticket_id:
                    if any(at(k) for k in (2, 4, 9, 22, 24)):
                        errors.append(f"Fila {row_num}: ticket sin identificador en columna C")
                    continue
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", ticket_id):
                    errors.append(f"Fila {row_num}: identificador de ticket inválido")
                    continue
                if ticket_id in seen:
                    errors.append(f"Fila {row_num}: ticket duplicado en el archivo: {ticket_id}")
                    continue
                seen.add(ticket_id)
                record = {key: at(col) for key, col in FIELDS.items()}
                record["ticket_id"] = ticket_id
                try:
                    assign_technician_fields(record, {i: at(i) for i in range(1, max(technician_cols) + 1)},
                                             technician_cols, row_num, ticket_id)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                original_start = record["inicio_prometida"]
                record["inicio_prometida_original"] = original_start
                try:
                    for field in DATE_FIELDS - {"inicio_prometida"}:
                        record[field] = parse_date(record[field])
                    try:
                        record["inicio_prometida"] = parse_date(original_start)
                        if original_start.strip() in {"#", "-", "—", ".."}:
                            record["advertencia_inicio_prometida"] = (
                                f"Fila {row_num} (ticket {ticket_id}): sin fecha de Inicio Prometida (SAP: {original_start})"
                            )
                    except ValueError:
                        record["inicio_prometida"] = None
                        record["advertencia_inicio_prometida"] = (
                            f"Fila {row_num} (ticket {ticket_id}): fecha de Inicio Prometida no válida: {original_start}"
                        )
                    repeated = at(14)
                    if repeated and record["fecha_solucion"] and parse_date(repeated) != record["fecha_solucion"]:
                        raise ValueError("fechas de solución I/N no coinciden")
                except ValueError as exc:
                    errors.append(f"Fila {row_num} (ticket {ticket_id}): {exc}")
                    continue
                record["periodo_solucion"] = record["fecha_solucion"][:7] if record["fecha_solucion"] else None
                record["es_foraneo"] = is_foraneo(record["ruta"], record["ruta_codigo"])
                record["facturado"] = record["tipo_cobertura"].strip().upper() == "FACTURADO"
                record.update(payment_eligibility(record))
                record["fila_origen"] = row_num
                tickets.append(record)
                if len(tickets) > MAX_ROWS:
                    raise ValueError("El Excel supera el máximo de 50.000 tickets")
            if found:
                return {"hoja": sheet.title, "tickets": tickets, "errores": errors}
        raise ValueError("No se encontró el encabezado SAP (Ticket B, Estado D, Fecha solución I)")
    finally:
        wb.close()

def parse_sap_file(content, filename):
    ext = (filename or "").lower().rsplit(".", 1)[-1]
    if ext == "xml":
        return parse_sap_xml(content)
    if ext == "xlsx":
        return parse_sap_xlsx(content)
    raise ValueError("Solo archivos .xml de SAP o Excel .xlsx convertidos")


def preview_summary(parsed):
    rows = parsed["tickets"]
    warnings = [r["advertencia_inicio_prometida"] for r in rows if r.get("advertencia_inicio_prometida")]
    return {
        "hoja": parsed["hoja"], "total_validos": len(rows),
        "total_advertencias": len(warnings), "advertencias": warnings[:100],
        "errores": parsed["errores"][:100], "total_errores": len(parsed["errores"]),
        "periodos": dict(Counter(x["periodo_solucion"] or "SIN_FECHA" for x in rows)),
        "tecnicos": [{"codigo": k, "nombre": name, "tickets": count}
                     for (k, name), count in sorted(Counter(
                         (r["tecnico_codigo"], r["tecnico"]) for r in rows
                     ).items())],
        "facturados": sum(1 for r in rows if r["facturado"]),
        "no_pagables": sum(1 for r in rows if r.get("no_pagable")),
        "por_entrega": sum(1 for r in rows if "ENTREGA_EN_ASUNTO" in r.get("motivos", [])),
        "por_referencia_ticket": sum(1 for r in rows if "REFERENCIA_OTRO_TICKET" in r.get("motivos", [])),
        "foraneos": sum(1 for r in rows if r["es_foraneo"]),
        "muestra": rows[:20],
    }


def file_digest(content):
    return hashlib.sha256(content).hexdigest()


class ImportConfirm(BaseModel):
    # Evitar payload XML dentro de JSON: upload de fichero con multipart.
    pass


def create_sap_router(db, get_current_user, effective_perms):
    router = APIRouter(tags=["TallerPay: Importación SAP"])

    async def guard(user, edit=False):
        if user.get("role") not in {"admin", "coordinador", "lider"}:
            raise HTTPException(403, "Sin acceso a Importación SAP")
        if user.get("role") == "admin":
            return
        perms = await effective_perms(user)
        if not perms.get("tallerpay", {}).get("view") or not perms.get("tp_importacion", {}).get("view"):
            raise HTTPException(403, "Sin permiso para Importación SAP")
        if edit and not perms.get("tp_importacion", {}).get("edit"):
            raise HTTPException(403, "Sin permiso de edición")

    def actor(user):
        return {"id": user.get("id"), "username": user.get("username"), "name": user.get("name")}

    async def startup():
        await db.tp_sap_tickets.create_index("ticket_id", unique=True)
        await db.tp_sap_tickets.create_index([("periodo_solucion", 1), ("tecnico_codigo", 1)])
        await db.tp_sap_imports.create_index("id", unique=True)
        await db.tp_sap_imports.create_index("hash", unique=True)

    async def read_upload(file):
        if not (file.filename or "").lower().endswith((".xml", ".xlsx")):
            raise HTTPException(400, "Seleccione un archivo SAP .xml o Excel .xlsx")
        payload = await file.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise HTTPException(413, "Archivo superior a 12 MB")
        try:
            return payload, parse_sap_file(payload, file.filename)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/sap/plantilla")
    async def download_template(user: dict = Depends(get_current_user)):
        await guard(user)
        return StreamingResponse(
            build_sap_template(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="Plantilla_Importacion_SAP.xlsx"'},
        )

    @router.post("/sap/preview")
    async def preview(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
        await guard(user)
        data, parsed = await read_upload(file)
        summary = preview_summary(parsed)
        summary["hash"] = file_digest(data)
        summary["ya_importado"] = bool(await db.tp_sap_imports.find_one({"hash": summary["hash"]}))
        return summary

    @router.post("/sap/import")
    async def commit_import(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
        await guard(user, edit=True)
        data, parsed = await read_upload(file)
        if parsed["errores"]:
            raise HTTPException(422, {
                "message": "La carga contiene filas inválidas. No se guardó ningún ticket",
                "errores": parsed["errores"][:100],
                "total_errores": len(parsed["errores"]),
            })
        if not parsed["tickets"]:
            raise HTTPException(400, "El archivo no contiene tickets")
        hash_value = file_digest(data)
        previous = await db.tp_sap_imports.find_one({"hash": hash_value}, {"_id": 0})
        if previous:
            return {"insertados": 0, "omitidos": len(parsed["tickets"]), "repetido": True,
                    "importacion_id": previous["id"]}
        batch = str(uuid.uuid4())
        existing_ids = set()
        ticket_ids = [t["ticket_id"] for t in parsed["tickets"]]
        # Solo leer los identificadores, sin manipular registros importados en el pasado.
        async for record in db.tp_sap_tickets.find({"ticket_id": {"$in": ticket_ids}}, {"ticket_id": 1}):
            existing_ids.add(record["ticket_id"])
        new_rows = [dict(t, importacion_id=batch, imported_at=now_iso(), imported_by=actor(user),
                         taller_id=None, estado_asociacion="PENDIENTE")
                    for t in parsed["tickets"] if t["ticket_id"] not in existing_ids]
        inserted = 0
        if new_rows:
            try:
                result = await db.tp_sap_tickets.insert_many(new_rows, ordered=False)
                inserted = len(result.inserted_ids)
            except BulkWriteError as exc:
                errors = exc.details.get("writeErrors", [])
                if any(e.get("code") != 11000 for e in errors):
                    raise HTTPException(500, "Error al guardar tickets; revise registros antes de repetir")
                inserted = exc.details.get("nInserted", 0)
        omitted = len(parsed["tickets"]) - inserted
        import_record = {
            "id": batch, "hash": hash_value, "filename": file.filename,
            "created_at": now_iso(), "created_by": actor(user), "hoja": parsed["hoja"],
            "total": len(parsed["tickets"]), "insertados": inserted,
            "omitidos": omitted, "periodos": preview_summary(parsed)["periodos"],
        }
        # En ejecución simultánea del mismo archivo, el índice único impide duplicar el registro.
        try:
            await db.tp_sap_imports.insert_one(import_record)
        except Exception:
            existing_import = await db.tp_sap_imports.find_one({"hash": hash_value}, {"_id": 0})
            if not existing_import:
                raise
        return {"importacion_id": batch, "insertados": inserted, "omitidos": omitted,
                "repetido": False, "total": len(parsed["tickets"])}

    @router.get("/sap/importaciones")
    async def imports(user: dict = Depends(get_current_user)):
        await guard(user)
        items = await db.tp_sap_imports.find({}, {"_id": 0, "hash": 0}).sort("created_at", -1).to_list(100)
        return {"items": items}

    @router.get("/sap/tickets")
    async def tickets(periodo: str = "", tecnico_codigo: str = "", q: str = "",
                      skip: int = 0, limit: int = 50, user: dict = Depends(get_current_user)):
        await guard(user)
        if periodo and not re.fullmatch(r"\d{4}-\d{2}", periodo):
            raise HTTPException(400, "Período inválido. Use AAAA-MM")
        if skip < 0 or not 1 <= limit <= 200:
            raise HTTPException(400, "Paginación inválida")
        query = {}
        if periodo:
            query["periodo_solucion"] = periodo
        if tecnico_codigo:
            query["tecnico_codigo"] = tecnico_codigo
        if q.strip():
            query["ticket_id"] = {"$regex": re.escape(q.strip()), "$options": "i"}
        count = await db.tp_sap_tickets.count_documents(query)
        items = await db.tp_sap_tickets.find(query, {"_id": 0}).sort("ticket_id", 1).skip(skip).limit(limit).to_list(limit)
        return {"total": count, "items": items}

    return router, startup
