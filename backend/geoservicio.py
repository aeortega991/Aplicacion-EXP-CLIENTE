"""GeoServicio: importador del HTML portátil y consulta territorial autenticada.

El catálogo original de ~10MB se importa una vez desde la interfaz administrativa.
Se conserva íntegro en MongoDB por versiones; nunca se inventan equivalencias.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from collections import defaultdict
from typing import Callable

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
    unique = list({(r.get("cs"), r.get("macro")): r for r in routes}.values())
    if len(unique) != 1:
        return {"state": "validar", "message": "Sin equivalencia única de macrozona y centro de servicio"}
    r = unique[0]
    return {"state": "orientativa", "macro": r.get("macro"), "cs": r.get("cs"),
            "type": r.get("type"), "days": r.get("days") or [],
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

    @router.get("/catalogo")
    async def get_catalog(user=Depends(view_user)):
        active = await db.geoservicio_catalogo.find_one({"_id": "activo"})
        if not active:
            return {"configured": False, "provinces": [], "meta": None, "categories": CATEGORIES}
        return {"configured": True, "provinces": active.get("provinces", []),
                "meta": active.get("meta"), "categories": CATEGORIES,
                "loaded_at": active.get("loaded_at")}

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
            old = await db.geoservicio_catalogo.find_one_and_update(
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
        # Retirar versiones anteriores después de activar la nueva.
        if old and old.get("version") and old["version"] != version:
            try:
                await collection.delete_many({"version": old["version"]})
            except Exception:
                import logging
                logging.exception("No se pudo limpiar catálogo GeoServicio antiguo")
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
        if not active:
            raise HTTPException(409, "Carga primero el catálogo GeoServicio")
        province = next((p for p in active["provinces"] if p.get("id") == provincia), None)
        if not province or not any(c.get("id") == canton for c in province.get("cantons", [])):
            raise HTTPException(422, "Provincia o cantón no pertenece al catálogo")
        docs = await db.geoservicio_referencias.find(
            {"version": active["version"], "p": provincia, "c": canton},
            {"_id": 0, "version": 0}).to_list(15000)
        query = normalize(q)
        category = categoria if categoria != "Todos" else inferred_category(query)
        matches = []
        for record in docs:
            if category and record.get("cat") != category:
                continue
            result = evaluate(record, query)
            if result:
                score, kind = result
                matches.append({"record": record, "score": score, "kind": kind})
        matches.sort(key=lambda x: (-x["score"],
                                   -int("Base REFERENCIAS" in x["record"].get("sources", [])),
                                   normalize(x["record"].get("name"))))
        strong = [m for m in matches if m["score"] >= 70]
        if query and strong:
            matches = strong
        exact = [m for m in matches if m["score"] == 120]
        has_similar = bool(query and exact and len(matches) > len(exact))
        if has_similar and not similares:
            matches = exact
        top_score = matches[0]["score"] if matches else 0
        top_parishes = {m["record"].get("h") for m in matches if m["score"] == top_score}
        names_by_cat = defaultdict(set)
        for record in docs:
            names_by_cat[(record.get("cat"), normalize(record.get("name")))].add(record.get("h"))
        for match in matches:
            record = match["record"]
            ambiguous = (len(top_parishes) > 1 and match["score"] == top_score) or (
                len(names_by_cat[(record.get("cat"), normalize(record.get("name")))]) > 1)
            match["ambiguous"] = bool(ambiguous)
            match["route"] = route_summary(record, ambiguous=ambiguous, score=match["score"])
        return {"total": len(matches), "results": matches[offset:offset + limite],
                "has_similar": has_similar, "ambiguous": len(top_parishes) > 1,
                "query": q, "offset": offset, "limit": limite,
                "advisory": "Las referencias no confirman por sí solas la dirección del cliente."}

    return router
