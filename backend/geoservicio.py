"""GeoServicio: importador del HTML portátil y consulta territorial autenticada.

El catálogo original de ~10MB se importa una vez desde la interfaz administrativa.
Las altas y correcciones se guardan en una colección independiente del HTML.
Las macrozonas de esas referencias se resuelven contra BASE_GENERAL.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from collections import defaultdict
from typing import Callable
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

MAX_UPLOAD = 13 * 1024 * 1024
STOP = set("""DE DEL LA LAS EL LOS Y EN A AL CERCA POR FRENTE JUNTO UNIDAD EDUCATIVA EDUCATIVO COLEGIO ESCUELA INSTITUTO FISCAL PARTICULAR FISCOMISIONAL MUNICIPAL CENTRO COMERCIAL CC C MERCADO IGLESIA ESTADIO UNIVERSIDAD POLITECNICA BARRIO SECTOR CIUDADELA URBANIZACION PARROQUIA UE UEB""".split())
CATEGORIES = [
    "Todos", "Barrios y sectores", "Escuelas y colegios", "Universidades",
    "Estadios y deportes", "Centros comerciales", "Iglesias", "Mercados",
    "Hospitales, clínicas y centros de salud", "Otros lugares", "Parroquia",
]


def normalize(value):
    plain = unicodedata.normalize("NFD", str(value or ""))
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", "".join(
        ch for ch in plain if unicodedata.category(ch) != "Mn").upper())).strip()


def core(value):
    return [t for t in normalize(value).split() if t not in STOP]


def distance(a, b, limit):
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, char in enumerate(a, 1):
        row = [i]
        for j, other in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[-1] + 1,
                           prev[j - 1] + int(char != other)))
        if min(row) > limit:
            return limit + 1
        prev = row
    return prev[-1]


def evaluate(record, query):
    if not query:
        return (1, "Listado")
    keys = [normalize(x) for x in [record.get("name"), *(record.get("aliases") or []),
                                   *(record.get("codes") or [])] if x]
    tokens = set(t for key in keys for t in key.split())
    best = 0
    for key in keys:
        if key == query:
            best = max(best, 120)
        elif key.startswith(query + " "):
            best = max(best, 96)
        elif len(query) >= 3 and query in key:
            best = max(best, 87)
    if best >= 87:
        return (best, "Exacta" if best == 120 else "Coincidencia")
    terms = core(query) or query.split()
    if not terms:
        return None
    if all(term in tokens for term in terms):
        return (78, "Coincidencia por palabras")
    if all(len(term) >= 3 and any(t.startswith(term) for t in tokens) for term in terms):
        return (70, "Coincidencia parcial")
    if any(len(term) < 4 for term in terms) or len(query) < 5:
        return None
    edits = 0
    for term in terms:
        limit = 2 if len(term) >= 8 else 1
        closest = min((distance(term, tok, limit) for tok in tokens
                       if abs(len(term) - len(tok)) <= limit), default=limit + 1)
        if closest > limit:
            return None
        edits += closest
    if 0 < edits <= max(1, len(terms)):
        return (50 - edits, "Nombre parecido")
    return None


def inferred_category(query):
    if re.search(r"\b(ESTADIO|COLISEO)\b", query):
        return "Estadios y deportes"
    if re.search(r"\b(HOSPITAL|CLINICA|CENTRO DE SALUD|PUESTO DE SALUD|CS)\b", query):
        return "Hospitales, clínicas y centros de salud"
    if re.search(r"\b(ESCUELA|COLEGIO|UNIDAD EDUCATIVA|IE|UE)\b", query):
        return "Escuelas y colegios"
    if re.search(r"\b(UNIVERSIDAD|POLITECNICA)\b", query):
        return "Universidades"
    if re.search(r"\b(CENTRO COMERCIAL|MALL)\b", query):
        return "Centros comerciales"
    if re.search(r"\b(IGLESIA|CAPILLA|CATEDRAL)\b", query):
        return "Iglesias"
    if re.search(r"\bMERCADO\b", query):
        return "Mercados"
    return ""


def route_summary(record, ambiguous=False, score=0):
    routes = record.get("routes") or []
    if (ambiguous or score < 70 or record.get("healthConflict")
            or record.get("healthNewCanton") or record.get("identityConflict")
            or any("agrupado" in str(v).lower() for v in record.get("review") or [])):
        return {"state": "validar", "message": "Asignación pendiente de validación con el cliente y planificador"}
    unique = list({(r.get("cs"), r.get("macro"), r.get("type")): r for r in routes}.values())
    if len(unique) != 1 or not unique[0].get("macro") or not unique[0].get("cs"):
        return {"state": "validar", "message": "Sin equivalencia única de macrozona y centro de servicio"}
    r = unique[0]
    return {"state": "orientativa", "macro": r.get("macro"), "cs": r.get("cs"),
            "type": r.get("type"), "days": r.get("days") or [], "sla": r.get("sla"),
            "message": "Valida el barrio y las calles antes de preasignar la ruta."}


def extract_portable_catalog(html):
    match = re.search(
        r'<script\b(?=[^>]*\bid=["\']geo-catalogo["\'])[^>]*>(.*?)</script\s*>',
        html, flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        raise ValueError("El HTML no contiene el catálogo geo-catalogo de GeoServicio")
    data = json.loads(match.group(1))
    records, provinces = data.get("records"), data.get("provinces")
    if not isinstance(records, list) or not isinstance(provinces, list):
        raise ValueError("Catálogo incompleto: faltan registros o provincias")
    if not records or not provinces or len(records) > 60000:
        raise ValueError("Cantidad de registros inválida")
    for item in records:
        if not isinstance(item, dict) or not all(item.get(k) for k in ("p", "c", "name", "cat")):
            raise ValueError("Referencia incompleta en el catálogo")
    return data


def territorial_key(record):
    return tuple(normalize(record.get(k)) for k in ("p", "c", "h"))


def reference_id(record):
    # Stable across imports of the same reference, regardless of Mongo ObjectId.
    identity = (*territorial_key(record), normalize(record.get("name")),
                record.get("cat"), sorted(map(str, record.get("codes") or [])))
    return "original-" + hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def reference_names(record):
    return {normalize(value) for value in [record.get("name"), *(record.get("aliases") or [])]
            if normalize(value)}


def parse_territorial_master(content):
    """Import only BASE_GENERAL; never derive a territory from a similar name."""
    with ZipFile(BytesIO(content)) as archive:
        if sum(info.file_size for info in archive.infolist()) > 200 * 1024 * 1024:
            raise ValueError("El Excel descomprimido supera el tamaño permitido")
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        if "BASE_GENERAL" not in workbook.sheetnames:
            raise ValueError("El Excel debe contener la hoja BASE_GENERAL")
        sheet = workbook["BASE_GENERAL"]
        header = next(sheet.iter_rows(min_row=2, max_row=2, max_col=29, values_only=True))
        expected = {1: "PROVINCIA", 2: "CANTON", 3: "PARROQUIA", 8: "MACROZONA", 28: "CS"}
        if any(normalize(header[i]) != label for i, label in expected.items()) or not normalize(header[5]).startswith("TIPO"):
            raise ValueError("La estructura de BASE_GENERAL no coincide con la esperada (fila 2, columnas B–D, F, I y AC)")
        grouped = {}
        skipped = []
        for i, row in enumerate(sheet.iter_rows(min_row=4, max_col=29, values_only=True), 4):
            if i > 10000:
                raise ValueError("BASE_GENERAL supera el máximo de 10.000 filas")
            if not any(row[1:4]):
                continue
            if not all(row[1:4]) or not all(normalize(v) for v in row[1:4]) or any(
                    str(v).startswith("#") for v in row[1:4]):
                skipped.append(i)
                continue
            key = tuple(normalize(v) for v in row[1:4])
            entry = grouped.setdefault(key, {
                "p": key[0], "c": key[1], "h": key[2],
                "province": str(row[1]).strip(), "canton": str(row[2]).strip(),
                "parish": str(row[3]).strip(), "routes": [], "invalid": False,
            })
            macro, cs, kind = (str(row[8] or "").strip(), str(row[28] or "").strip(), normalize(row[5]))
            if not macro or not cs or macro.startswith("#") or cs.startswith("#") or kind not in ("URBANO", "FORANEO"):
                entry["invalid"] = True
                continue
            days = [day for day, val in zip(("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb"), row[21:27])
                    if normalize(val) == "X"]
            route = {"macro": macro, "cs": cs, "type": kind, "days": days,
                     "sla": str(row[9] or "").strip()}
            # Ignore typography differences in the assignment; keep the union of visiting days.
            ident = tuple(normalize(route[k]) for k in ("macro", "cs", "type", "sla"))
            existing = next((r for r in entry["routes"]
                             if tuple(normalize(r[k]) for k in ("macro", "cs", "type", "sla")) == ident), None)
            if existing:
                existing["days"] = [day for day in ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb")
                                    if day in existing["days"] or day in days]
            else:
                entry["routes"].append(route)
        if len(grouped) > 6000:
            raise ValueError("BASE_GENERAL supera el máximo de 6.000 territorios")
        if not grouped:
            raise ValueError("BASE_GENERAL no contiene territorios válidos")
        rows = sorted(grouped.values(), key=territorial_key)
        for row in rows:
            row["state"] = "ok" if not row["invalid"] and len(row["routes"]) == 1 else "validar"
        return rows, skipped
    finally:
        workbook.close()


def merged_provinces(provinces, territories, manuals):
    """Add master/manual locations without losing imported display labels."""
    result = {p["id"]: {**p, "cantons": {c["id"]: dict(c) for c in p.get("cantons", [])}}
              for p in provinces}
    for row in [*territories, *manuals]:
        p, c, _ = territorial_key(row)
        if not p or not c:
            continue
        province = result.setdefault(p, {"id": p, "name": row.get("province") or p, "cantons": {}})
        province["cantons"].setdefault(c, {"id": c, "name": row.get("canton") or c, "count": 0})
    return [{**p, "cantons": sorted(p["cantons"].values(), key=lambda c: c["name"])}
            for p in sorted(result.values(), key=lambda p: p["name"])]


def apply_manual_master(record, master):
    territory = master.get(territorial_key(record))
    if territory and territory["state"] == "ok":
        record["routes"] = territory["routes"]
    else:
        record["routes"] = []
    return record


def ambiguous_names(records):
    """A same-name reference in multiple parishes must not suggest a unique route."""
    by_name = defaultdict(set)
    for row in records:
        p, c, h = territorial_key(row)
        for name in reference_names(row):
            by_name[(p, c, name)].add(h)
    return by_name


def has_name_conflict(record, by_name):
    p, c, _ = territorial_key(record)
    return any(len(by_name[(p, c, name)]) > 1 for name in reference_names(record))


def duplicate_identities(records):
    identities = defaultdict(set)
    for r in records:
        identities[(*territorial_key(r), normalize(r.get("name")))].add(r["id"])
    return identities


def is_duplicate(record, identities):
    return len(identities[(*territorial_key(record), normalize(record.get("name")))]) > 1


def excel_text(value):
    # Excel must not interpret reference names from imported/user input as formulas.
    raw = str(value if value is not None else "")
    return "'" + raw if raw.lstrip().startswith(("=", "+", "-", "@")) else raw


def build_catalog_workbook(records, territories):
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Referencias")
    ws.freeze_panes = "E2"
    ws.append(["Provincia", "Cantón", "Referencia", "Parroquia", "Macrozona", "Centro de servicio",
               "Tipo de ruta", "SLA", "Días de visita", "Categoría", "Origen", "Estado de asignación",
               "Fuentes", "Otros nombres", "Observaciones", "Códigos", "Enlaces", "Fecha de modificación", "Asignaciones de origen"])
    by_name = ambiguous_names(records)
    repeated = duplicate_identities(records)
    for row in sorted(records, key=lambda r: (*territorial_key(r)[:2], normalize(r.get("name")), r["id"])):
        route = route_summary(row, ambiguous=has_name_conflict(row, by_name), score=120)
        ws.append([excel_text(v) for v in [
            row.get("province"), row.get("canton"), row.get("name"), row.get("parish"),
            route.get("macro"), route.get("cs"), route.get("type"), route.get("sla"),
            ", ".join(route.get("days") or []), row.get("cat"), row.get("origin"),
            route["state"], " · ".join(row.get("sources") or []), " · ".join(row.get("aliases") or []),
            " · ".join([*(row.get("review") or []), route["message"], *([ "Nombre duplicado en la misma parroquia" ] if is_duplicate(row, repeated) else [])]),
            " · ".join(map(str, row.get("codes") or [])), " · ".join(row.get("urls") or []),
            row.get("updated_at"),
            " · ".join(f"{r.get('macro', '')} / {r.get('cs', '')} / {r.get('type', '')}" for r in row.get("routes", [])),
        ]])
    ts = wb.create_sheet("BASE_GENERAL")
    ts.append(["Provincia", "Cantón", "Parroquia", "Macrozona", "CS", "Tipo", "SLA", "Días", "Estado"])
    for row in territories:
        for route in row["routes"] or [{}]:
            ts.append([excel_text(v) for v in [row["province"], row["canton"], row["parish"],
                      route.get("macro"), route.get("cs"), route.get("type"), route.get("sla"),
                      ", ".join(route.get("days") or []), row["state"]]])
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


class ReferenceInput(BaseModel):
    provincia: str = Field(min_length=1, max_length=90)
    canton: str = Field(min_length=1, max_length=90)
    parroquia: str = Field(min_length=1, max_length=150)
    referencia: str = Field(min_length=1, max_length=200)
    categoria: str
    # Optional aliases are retained on edits and searchable.
    aliases: list[str] | None = None


def create_geoservicio_router(db, get_current_user: Callable, require_admin: Callable,
                             effective_perms: Callable):
    router = APIRouter(prefix="/api/geoservicio", tags=["GeoServicio"])

    async def view_user(user=Depends(get_current_user)):
        if user.get("role") == "admin":
            return user
        permissions = await effective_perms(user)
        if not permissions.get("geoservicio", {}).get("view") or not permissions.get("geo_consulta", {}).get("view"):
            raise HTTPException(403, "No tienes acceso al módulo GeoServicio")
        return user

    async def edit_user(user=Depends(view_user)):
        if user.get("role") not in ("admin", "lider"):
            raise HTTPException(403, "Solo administradores y líderes pueden crear o editar referencias")
        return user

    async def current_master():
        return await db.geoservicio_master.find_one({"_id": "activo"}) or {}

    async def merged_records(active, master, p=None, c=None):
        query = {"version": active["version"]} if active else None
        manual_query = {}
        if p is not None and c is not None:
            if query is not None:
                query.update({"p": p, "c": c})
            manual_query.update({"p": p, "c": c})
        originals = (await db.geoservicio_referencias.find(
            query, {"_id": 0, "version": 0}).to_list(None)) if query is not None else []
        # All override IDs are needed, even if the reference was moved to a different canton.
        overrides = await db.geoservicio_manuales.find(
            {"original_id": {"$exists": True}}, {"original_id": 1}).to_list(None)
        overridden = {r["original_id"] for r in overrides}
        manual_rows = await db.geoservicio_manuales.find(manual_query).to_list(None)
        records = []
        for record in originals:
            rid = reference_id(record)
            if rid not in overridden:
                records.append({**record, "id": rid, "origin": "original"})
        territory_map = {territorial_key(row): row for row in master.get("rows", [])}
        for record in manual_rows:
            rid = record.pop("_id")
            record.pop("normalized_names", None)
            record.pop("original_snapshot", None)
            records.append(apply_manual_master({**record, "id": rid,
                "origin": "editada" if record.get("original_id") else "nueva"}, territory_map))
        return records

    @router.get("/catalogo")
    async def get_catalog(user=Depends(view_user)):
        active = await db.geoservicio_catalogo.find_one({"_id": "activo"})
        master = await current_master()
        manual_rows = await db.geoservicio_manuales.find({}, {
            "p": 1, "c": 1, "h": 1, "province": 1, "canton": 1, "original_id": 1}).to_list(None)
        provinces = merged_provinces((active or {}).get("provinces", []), master.get("rows", []), manual_rows)
        # When edited originals still occur in the active HTML, they are replaced in the
        # visible catalog. Compute the exact count from the same merge used for export.
        total = (active or {}).get("total", 0) + len(manual_rows)
        if active and any(r.get("original_id") for r in manual_rows):
            total = len(await merged_records(active, master))
        return {"configured": bool(active or master or manual_rows), "provinces": provinces,
                "meta": (active or {}).get("meta"), "categories": CATEGORIES,
                "loaded_at": (active or {}).get("loaded_at"), "total": total,
                "original_configured": bool(active),
                "master_configured": bool(master),
                "manual_count": len(manual_rows),
                "can_edit": user.get("role") in ("admin", "lider")}

    @router.get("/territorios")
    async def get_territories(user=Depends(edit_user)):
        master = await current_master()
        return {"configured": bool(master), "rows": master.get("rows", []),
                "loaded_at": master.get("loaded_at"), "skipped": master.get("skipped", []),
                "conflicts": sum(row["state"] != "ok" for row in master.get("rows", []))}

    @router.post("/territorios/importar")
    async def import_master(file: UploadFile = File(...), user=Depends(require_admin)):
        if not (file.filename or "").lower().endswith(".xlsx"):
            raise HTTPException(422, "Selecciona el Excel original .xlsx con la hoja BASE_GENERAL")
        content = await file.read(15 * 1024 * 1024 + 1)
        if len(content) > 15 * 1024 * 1024:
            raise HTTPException(413, "El archivo supera 15 MB")
        try:
            rows, skipped = await run_in_threadpool(parse_territorial_master, content)
        except (ValueError, OSError, BadZipFile, InvalidFileException, KeyError, ParseError) as exc:
            raise HTTPException(422, f"No se pudo leer BASE_GENERAL: {exc}")
        await db.geoservicio_master.replace_one({"_id": "activo"}, {
            "_id": "activo", "rows": rows, "skipped": skipped, "filename": file.filename,
            "loaded_at": datetime.now(timezone.utc).isoformat(), "loaded_by": user.get("id"),
            "sha256": hashlib.sha256(content).hexdigest()}, upsert=True)
        return {"ok": True, "total": len(rows), "skipped": skipped,
                "conflicts": sum(row["state"] != "ok" for row in rows)}

    async def save_reference(payload, user, rid=None):
        active = await db.geoservicio_catalogo.find_one({"_id": "activo"})
        master = await current_master()
        key = tuple(map(normalize, (payload.provincia, payload.canton, payload.parroquia)))
        territory = next((row for row in master.get("rows", []) if territorial_key(row) == key), None)
        if not territory:
            raise HTTPException(422, "La parroquia no existe en BASE_GENERAL para esta provincia y cantón")
        if territory["state"] != "ok":
            raise HTTPException(409, "BASE_GENERAL no tiene una macrozona/CS/ruta inequívoca para esta parroquia. Solicita revisión al administrador.")
        name = payload.referencia.strip()
        if not normalize(name) or payload.categoria not in CATEGORIES[1:]:
            raise HTTPException(422, "Escribe una referencia válida y selecciona su clasificación")
        saved = await db.geoservicio_manuales.find_one({"_id": rid}) if rid else None
        old = saved
        if rid and not old:
            # Locate the original even if editing changes its territory.
            originals = await merged_records(active, master)
            old = next((r for r in originals if r["id"] == rid), None)
            if not old:
                raise HTTPException(404, "La referencia ya no está disponible; actualiza la búsqueda")
        if payload.aliases is not None and (len(payload.aliases) > 30 or any(len(a) > 200 for a in payload.aliases)):
            raise HTTPException(422, "Se permiten hasta 30 nombres alternativos de 200 caracteres")
        aliases = list(dict.fromkeys(a.strip() for a in (
            payload.aliases if payload.aliases is not None else (old or {}).get("aliases", []))
            if a.strip() and normalize(a) != normalize(name)))
        record = {**(old or {}), **{k: territory[k] for k in ("p", "c", "h", "province", "canton", "parish")},
                  "name": name, "cat": payload.categoria, "aliases": aliases,
                  "routes": territory["routes"],
                  "sources": list(dict.fromkeys([*((old or {}).get("sources") or []), "Registro manual"])),
                  "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": user.get("id")}
        for k in ("id", "origin"):
            record.pop(k, None)
        if not old:
            record.update({"urls": [], "codes": [], "review": [], "year": None})
        existing = await merged_records(active, master, key[0], key[1])
        names = reference_names(record)
        record["normalized_names"] = sorted(names)
        for other in existing:
            if other["id"] == rid:
                continue
            if names & reference_names(other):
                if territorial_key(other) == key:
                    raise HTTPException(409, f"Referencia duplicada: {other['name']} ya existe en {other.get('parish')}")
                raise HTTPException(409, f"Conflicto: {other['name']} ya está asociada a {other.get('parish')} en este cantón")
        if old and not saved:
            # An overlay preserves the exact original, including its audit and sources.
            record["original_id"] = rid
            record["original_snapshot"] = old
        if not saved:
            record["created_at"] = record["updated_at"]
            record["created_by"] = user.get("id")
        record["_id"] = rid or "manual-" + str(uuid.uuid4())
        # Uniqueness guards concurrent exact manual-name writes; imports remain separate.
        await db.geoservicio_manuales.create_index([("p", 1), ("c", 1), ("normalized_names", 1)], unique=True)
        try:
            if saved:
                result = await db.geoservicio_manuales.replace_one(
                    {"_id": rid, "updated_at": saved["updated_at"]}, record)
                if result.matched_count != 1:
                    raise HTTPException(409, "Otro usuario editó la referencia. Actualiza la búsqueda y vuelve a intentarlo.")
            else:
                await db.geoservicio_manuales.insert_one(record)
        except DuplicateKeyError:
            raise HTTPException(409, "La referencia ya fue registrada por otro usuario")
        return {"ok": True, "id": record["_id"], "route": route_summary(record, score=120)}

    @router.post("/referencias", status_code=201)
    async def create_reference(payload: ReferenceInput, user=Depends(edit_user)):
        return await save_reference(payload, user)

    @router.put("/referencias/{rid}")
    async def update_reference(rid: str, payload: ReferenceInput, user=Depends(edit_user)):
        return await save_reference(payload, user, rid)

    @router.get("/catalogo/descargar")
    async def download_catalog(user=Depends(view_user)):
        active = await db.geoservicio_catalogo.find_one({"_id": "activo"})
        master = await current_master()
        records = await merged_records(active, master)
        if not records:
            raise HTTPException(409, "No hay referencias en el catálogo vigente")
        output = await run_in_threadpool(build_catalog_workbook, records, master.get("rows", []))
        return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition": 'attachment; filename="GeoServicio_Catalogo_Vigente.xlsx"'})


    @router.post("/catalogo/importar")
    async def import_catalog(file: UploadFile = File(...), user=Depends(require_admin)):
        if not (file.filename or "").lower().endswith(".html"):
            raise HTTPException(422, "Selecciona el archivo HTML portátil original")
        content = await file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise HTTPException(413, "El archivo supera 13 MB")
        try:
            catalog = extract_portable_catalog(content.decode("utf-8-sig"))
        except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(422, str(exc))
        digest = hashlib.sha256(content).hexdigest()
        active = await db.geoservicio_catalogo.find_one({"_id": "activo"})
        if active and active.get("sha256") == digest:
            return {"ok": True, "unchanged": True, "total": len(catalog["records"])}
        version = str(uuid.uuid4())
        collection = db.geoservicio_referencias
        await collection.create_index([("version", 1), ("p", 1), ("c", 1)])
        batch = []
        try:
            for record in catalog["records"]:
                batch.append({"version": version, **record})
                if len(batch) == 500:
                    await collection.insert_many(batch, ordered=True)
                    batch = []
            if batch:
                await collection.insert_many(batch, ordered=True)
            # El lector usa exclusivamente la versión activa; nunca verá carga parcial.
            from datetime import datetime, timezone
            from pymongo import ReturnDocument
            await db.geoservicio_catalogo.find_one_and_update(
                {"_id": "activo"},
                {"$set": {"version": version, "sha256": digest,
                          "provinces": catalog["provinces"], "meta": catalog["meta"],
                          "loaded_at": datetime.now(timezone.utc).isoformat(),
                          "total": len(catalog["records"])}},
                upsert=True, return_document=ReturnDocument.BEFORE,
            )
        except Exception:
            await collection.delete_many({"version": version})
            raise
        # Conservar versiones originales como historial, sin incluirlas en la búsqueda vigente.
        # Las altas y ediciones manuales nunca se eliminan al activar otro HTML.
        return {"ok": True, "unchanged": False, "total": len(catalog["records"]),
                "provinces": len(catalog["provinces"])}

    @router.get("/buscar")
    async def search(provincia: str, canton: str, q: str = "", categoria: str = "Todos",
                     similares: bool = False, limite: int = 25, offset: int = 0,
                     user=Depends(view_user)):
        if not provincia or not canton:
            raise HTTPException(422, "Selecciona provincia y cantón")
        if len(q) > 150 or len(provincia) > 90 or len(canton) > 90 or not (0 <= offset <= 20000):
            raise HTTPException(422, "Filtro de búsqueda inválido")
        if categoria not in CATEGORIES:
            raise HTTPException(422, "Tipo de referencia no válido")
        limite = max(1, min(int(limite), 100))
        active = await db.geoservicio_catalogo.find_one({"_id": "activo"})
        master = await current_master()
        if not active and not master:
            raise HTTPException(409, "Carga primero el catálogo o BASE_GENERAL")
        provincia, canton = normalize(provincia), normalize(canton)
        docs = await merged_records(active, master, provincia, canton)
        query = normalize(q)
        category = categoria if categoria != "Todos" else inferred_category(query)
        matches = []
        for record in docs:
            if category and record.get("cat") != category and categoria != "Todos":
                continue
            result = evaluate(record, query)
            if category and categoria == "Todos" and record.get("cat") != category and (not result or result[0] != 120):
                continue
            if result:
                score, kind = result
                matches.append({"record": record, "score": score, "kind": kind})
        matches.sort(key=lambda x: (-x["score"],
                                   -int("Base REFERENCIAS" in x["record"].get("sources", [])),
                                   normalize(x["record"].get("name")), x["record"]["id"]))
        strong = [m for m in matches if m["score"] >= 70]
        if query and strong:
            matches = strong
        exact = [m for m in matches if m["score"] == 120]
        has_similar = bool(query and exact and len(matches) > len(exact))
        if has_similar and not similares:
            matches = exact
        top_score = matches[0]["score"] if matches else 0
        top_parishes = {m["record"].get("h") for m in matches if m["score"] == top_score}
        names_index = ambiguous_names(docs)
        repeated = duplicate_identities(docs)
        for match in matches:
            record = match["record"]
            ambiguous = (bool(query) and len(top_parishes) > 1 and match["score"] == top_score) or has_name_conflict(record, names_index)
            match["ambiguous"] = bool(ambiguous)
            match["duplicate"] = is_duplicate(record, repeated)
            match["route"] = route_summary(record, ambiguous=ambiguous, score=match["score"] if query else 120)
        return {"total": len(matches), "results": matches[offset:offset + limite],
                "has_similar": has_similar, "ambiguous": bool(query) and len(top_parishes) > 1,
                "query": q, "offset": offset, "limit": limite,
                "advisory": "Las referencias no confirman por sí solas la dirección del cliente."}

    return router

