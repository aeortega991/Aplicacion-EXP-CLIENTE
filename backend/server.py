from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')
LOGO_PATH = str(ROOT_DIR / "assets" / "indurama-logo.jpg")

import os
import json
import uuid
import logging
import bcrypt
import jwt
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict, Any

from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, Response, status, BackgroundTasks, Header, UploadFile, File
from fastapi.responses import StreamingResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import httpx
import re
import ipaddress
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlparse
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
from pymongo.errors import BulkWriteError
from pydantic import BaseModel, Field, ConfigDict
from trips import create_trips_router, DONE_TRIPS, PROTECTED_TRIP_KEYS
from catalog import create_catalog_router, region_of_city as catalog_region_of_city, validate_location, catalog_lists

# ---- DB ----
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# ---- App ----
app = FastAPI(title="Control de Flota Vehicular")
api = APIRouter(prefix="/api")

JWT_ALG = "HS256"
JWT_SECRET = os.environ["JWT_SECRET"]
security = HTTPBearer(auto_error=False)

# ---- Utils ----
def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()

def verify_password(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode(), h.encode())
    except Exception:
        return False

def create_token(user_id: str, username: str, role: str) -> str:
    payload = {
        "sub": user_id,
        "username": username,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
        "type": "access",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)

async def get_current_user(request: Request, creds: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    token = None
    if creds and creds.credentials:
        token = creds.credentials
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401, detail="No autenticado")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Sesión expirada")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token inválido")
    user = await db.users.find_one({"id": payload["sub"]}, {"password_hash": 0})
    if not user:
        raise HTTPException(status_code=401, detail="Usuario no encontrado")
    user.pop("_id", None)
    return user

async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Requiere rol administrador")
    return user


# ---- Matriz de permisos por rol ----
PERMISSION_RESOURCES = [
    {"key": "vehiculos", "module": "Vehículos", "label": "Acceso al módulo", "editable": False},
    {"key": "veh_dashboard", "module": "Vehículos", "label": "Dashboard", "editable": False},
    {"key": "veh_alertas", "module": "Vehículos", "label": "Alertas", "editable": False},
    {"key": "veh_mapa", "module": "Vehículos", "label": "Mapa de Rutas", "editable": False},
    {"key": "veh_historial", "module": "Vehículos", "label": "Historial Vehículo", "editable": False},
    {"key": "veh_flota", "module": "Vehículos", "label": "Flota", "editable": True},
    {"key": "veh_seguros", "module": "Vehículos", "label": "Seguros", "editable": True},
    {"key": "veh_impuestos", "module": "Vehículos", "label": "Impuestos", "editable": True},
    {"key": "veh_talleres", "module": "Vehículos", "label": "Talleres", "editable": True},
    {"key": "veh_rutas", "module": "Vehículos", "label": "Viajes (salida / retorno)", "editable": True},
    {"key": "veh_rutas_servicio", "module": "Vehículos", "label": "Rutas de servicio", "editable": True},
    {"key": "veh_multas", "module": "Vehículos", "label": "Multas", "editable": True},
    {"key": "veh_mantenimiento", "module": "Vehículos", "label": "Mantenimiento", "editable": True},
    {"key": "geoservicio", "module": "GeoServicio", "label": "Acceso al módulo", "editable": False},
    {"key": "geo_consulta", "module": "GeoServicio", "label": "Localizador de parroquias", "editable": False},
    {"key": "herramientas", "module": "Herramientas", "label": "Acceso al módulo", "editable": False},
    {"key": "her_dashboard", "module": "Herramientas", "label": "Inicio", "editable": False},
    {"key": "her_inventario", "module": "Herramientas", "label": "Herramientas (inventario)", "editable": True},
    {"key": "her_bodegas", "module": "Herramientas", "label": "Bodegas", "editable": False},
    {"key": "her_asignaciones", "module": "Herramientas", "label": "Asignar", "editable": True},
    {"key": "her_devoluciones", "module": "Herramientas", "label": "Devoluciones", "editable": True},
    {"key": "her_traspasos", "module": "Herramientas", "label": "Traspasos", "editable": True},
    {"key": "her_reporte_actual", "module": "Herramientas", "label": "Reporte actual", "editable": False},
    {"key": "her_reporte_historico", "module": "Herramientas", "label": "Histórico", "editable": False},
    {"key": "her_historial_tecnico", "module": "Herramientas", "label": "Historial técnico", "editable": False},
    {"key": "her_bajas", "module": "Herramientas", "label": "Bajas", "editable": True},
    {"key": "her_metrologia", "module": "Herramientas", "label": "Metrología", "editable": True},
    {"key": "gastos", "module": "Gastos", "label": "Acceso al módulo", "editable": False},
    {"key": "gas_dashboard", "module": "Gastos", "label": "Dashboard", "editable": False},
    {"key": "gas_alertas", "module": "Gastos", "label": "Alertas", "editable": False},
    {"key": "gas_solicitudes", "module": "Gastos", "label": "Solicitudes", "editable": True},
    {"key": "gas_reportes", "module": "Gastos", "label": "Reportes", "editable": False},
    {"key": "tickets", "module": "Ticket servicio", "label": "Acceso al módulo", "editable": False, "roles": ["tecnico", "lider", "analista_tecnico"]},
    {"key": "ts_dashboard", "module": "Ticket servicio", "label": "Dashboard", "editable": False, "roles": ["tecnico", "lider", "analista_tecnico"]},
    {"key": "ts_tablero", "module": "Ticket servicio", "label": "Tablero", "editable": False, "roles": ["tecnico", "lider", "analista_tecnico"]},
    {"key": "ts_listado", "module": "Ticket servicio", "label": "Listado", "editable": False, "roles": ["tecnico", "lider", "analista_tecnico"]},
    {"key": "tallerpay", "module": "Pago a talleres", "label": "Acceso al módulo", "editable": False, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_dashboard", "module": "Pago a talleres", "label": "Dashboard", "editable": False, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_talleres", "module": "Pago a talleres", "label": "Talleres tercerizados", "editable": True, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_tarifarios", "module": "Pago a talleres", "label": "Tarifarios", "editable": True, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_codificador", "module": "Pago a talleres", "label": "Codificador ACT", "editable": True, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_promociones", "module": "Pago a talleres", "label": "Promociones comerciales", "editable": True, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_importacion", "module": "Pago a talleres", "label": "Importación SAP", "editable": True, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_liquidaciones", "module": "Pago a talleres", "label": "Liquidaciones", "editable": True, "roles": ["lider", "coordinador", "admin"]},
    {"key": "tp_historial", "module": "Pago a talleres", "label": "Historial de pagos", "editable": False, "roles": ["lider", "coordinador", "admin"]},
    {"key": "documentos", "module": "Entregas de documentos", "label": "Acceso al módulo", "editable": False},
    {"key": "doc_nueva", "module": "Entregas de documentos", "label": "Nueva entrega", "editable": False},
    {"key": "doc_recibidas", "module": "Entregas de documentos", "label": "Recibidas (aceptar)", "editable": False},
    {"key": "doc_enviadas", "module": "Entregas de documentos", "label": "Enviadas", "editable": False},
]
# Recursos limitados a ciertos roles (para el resto no aplican y siempre quedan sin acceso)
_ROLE_LIMITED = {r["key"]: set(r["roles"]) for r in PERMISSION_RESOURCES if r.get("roles")}
MATRIX_ROLES = ["user", "coordinador", "lider", "bodeguero", "tesorero", "gerente", "tecnico", "analista_tecnico"]
VEH_MODULE_RESOURCE = {
    "flota": "veh_flota", "seguros": "veh_seguros", "impuestos": "veh_impuestos",
    "talleres": "veh_talleres", "rutas": "veh_rutas", "multas": "veh_multas",
    "mantenimiento": "veh_mantenimiento",
}
_EDITABLE_KEYS = {r["key"] for r in PERMISSION_RESOURCES if r["editable"]}
_VALID_RES_KEYS = {r["key"] for r in PERMISSION_RESOURCES}


def _default_perms_for_role(role: str) -> dict:
    """Valores por defecto: ver=sí para todos; crear/editar=solo admin (false para el resto).
    Técnico: sin Herramientas; en Vehículos solo lectura; solo registra Rutas (sin ver listado)."""
    if role == "bodeguero":
        perms = {r["key"]: {"view": False, "edit": False} for r in PERMISSION_RESOURCES}
        for key in ("herramientas", "her_dashboard", "her_inventario", "her_bodegas", "her_asignaciones",
                    "her_devoluciones", "her_traspasos", "her_reporte_actual", "her_reporte_historico",
                    "her_historial_tecnico", "her_bajas", "her_metrologia"):
            if key in perms:
                perms[key] = {"view": True, "edit": False}  # Mínimo privilegio; admin puede otorgar edición
        return perms
    if role == "analista_tecnico":
        perms = {r["key"]: {"view": False, "edit": False} for r in PERMISSION_RESOURCES}
        for r in PERMISSION_RESOURCES:  # Entregas de documentos y Ticket servicio: visibles por defecto
            if r["module"] in ("Entregas de documentos", "Ticket servicio"):
                perms[r["key"]] = {"view": True, "edit": False}
        return perms
    perms = {r["key"]: {"view": True, "edit": r["editable"] and r["module"] in ("Herramientas", "Gastos")} for r in PERMISSION_RESOURCES}
    if role == "tecnico":
        for r in PERMISSION_RESOURCES:
            if r["module"] == "Herramientas":
                perms[r["key"]] = {"view": False, "edit": False}
        perms["veh_rutas"] = {"view": False, "edit": True}
    for k, allowed in _ROLE_LIMITED.items():
        if role not in allowed:
            perms[k] = {"view": False, "edit": False}
    return perms


def _merge_stored(base: dict, stored: Optional[dict], role: Optional[str] = None) -> dict:
    if stored and isinstance(stored.get("perms"), dict):
        for k, v in stored["perms"].items():
            if k in base:
                base[k] = {"view": bool(v.get("view")), "edit": bool(v.get("edit")) and k in _EDITABLE_KEYS}
    for k, allowed in _ROLE_LIMITED.items():
        if role and role not in allowed:
            base[k] = {"view": False, "edit": False}
    return base


async def _effective_perms(user: dict) -> dict:
    role = user.get("role")
    if role == "admin":
        return {r["key"]: {"view": True, "edit": r["editable"]} for r in PERMISSION_RESOURCES}
    base = _default_perms_for_role(role)
    stored = await db.role_permissions.find_one({"role": role}, {"_id": 0})
    return _merge_stored(base, stored, role)


async def _require_resource_edit(resource_key: str, user: dict):
    """Autoriza crear/editar/eliminar en un recurso editable según la matriz (admin siempre)."""
    if user.get("role") == "admin":
        return
    perms = await _effective_perms(user)
    if not perms.get(resource_key, {}).get("edit"):
        raise HTTPException(status_code=403, detail="No tienes permiso para crear o editar en este módulo")


# ---- Models ----
class LoginIn(BaseModel):
    username: str
    password: str

ALLOWED_ROLES = ("admin", "user", "coordinador", "lider", "bodeguero", "tesorero", "gerente", "tecnico", "analista_tecnico")

class UserCreate(BaseModel):
    username: Optional[str] = None
    documento: Optional[str] = None
    password: str
    name: str
    email: Optional[str] = None
    role: str = "user"  # admin | user | coordinador | lider | tesorero | gerente | tecnico
    ciudad: Optional[str] = None
    region: Optional[str] = None  # 'R1' | 'R2' | None

class UserUpdate(BaseModel):
    name: Optional[str] = None
    documento: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    password: Optional[str] = None
    ciudad: Optional[str] = None
    region: Optional[str] = None

class UserOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    username: str
    name: str
    email: Optional[str] = None
    role: str
    created_at: Optional[str] = None

# Generic module models: each record is a dict with 'id' + arbitrary fields
class RecordIn(BaseModel):
    data: Dict[str, Any]

# ---- Auth Endpoints ----
@api.post("/auth/login")
async def login(payload: LoginIn):
    user = await db.users.find_one({"username": payload.username.lower().strip()})
    if not user or not verify_password(payload.password, user.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")
    token = create_token(user["id"], user["username"], user["role"])
    return {
        "token": token,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "name": user["name"],
            "email": user.get("email"),
            "role": user["role"],
            "ciudad": user.get("ciudad"),
            "region": user.get("region"),
        },
    }

@api.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    return user


class MatrixIn(BaseModel):
    matrix: Dict[str, Dict[str, Dict[str, bool]]]


@api.get("/permissions/matrix")
async def get_permissions_matrix(user: dict = Depends(require_admin)):
    matrix = {}
    for role in MATRIX_ROLES:
        base = _default_perms_for_role(role)
        stored = await db.role_permissions.find_one({"role": role}, {"_id": 0})
        matrix[role] = _merge_stored(base, stored, role)
    return {"resources": PERMISSION_RESOURCES, "roles": MATRIX_ROLES, "matrix": matrix}


@api.put("/permissions/matrix")
async def save_permissions_matrix(payload: MatrixIn, user: dict = Depends(require_admin)):
    for role, perms in payload.matrix.items():
        if role not in MATRIX_ROLES or not isinstance(perms, dict):
            continue
        clean = {}
        for k, v in perms.items():
            if k not in _VALID_RES_KEYS:
                continue
            clean[k] = {"view": bool(v.get("view")), "edit": bool(v.get("edit")) and k in _EDITABLE_KEYS}
        await db.role_permissions.update_one({"role": role}, {"$set": {"role": role, "perms": clean}}, upsert=True)
    return {"ok": True}


@api.get("/me/permissions")
async def my_permissions(user: dict = Depends(get_current_user)):
    return {"role": user.get("role"), "perms": await _effective_perms(user)}

# ---- Microsoft Entra ID (Active Directory / Microsoft 365) SSO ----
# Inicio de sesión corporativo con las cuentas de la organización (Outlook / M365).
# Queda LISTO A NIVEL DE CÓDIGO: se activa automáticamente SOLO cuando las variables
# de entorno ENTRA_* están configuradas. Si faltan, el SSO permanece desactivado y el
# login por usuario/contraseña sigue funcionando sin cambios.
ENTRA_TENANT_ID = os.environ.get("ENTRA_TENANT_ID", "").strip()
ENTRA_CLIENT_ID = os.environ.get("ENTRA_CLIENT_ID", "").strip()
ENTRA_CLIENT_SECRET = os.environ.get("ENTRA_CLIENT_SECRET", "").strip()
ENTRA_REDIRECT_URI = os.environ.get("ENTRA_REDIRECT_URI", "").strip()
ENTRA_POST_LOGIN_REDIRECT = os.environ.get("ENTRA_POST_LOGIN_REDIRECT", "").strip()
ENTRA_AUTO_PROVISION = os.environ.get("ENTRA_AUTO_PROVISION", "false").strip().lower() == "true"
ENTRA_DEFAULT_ROLE = (os.environ.get("ENTRA_DEFAULT_ROLE", "user").strip() or "user")
ENTRA_SCOPES = ["openid", "profile", "email"]
_oauth_idx_ready = False


def _entra_enabled() -> bool:
    return all([ENTRA_TENANT_ID, ENTRA_CLIENT_ID, ENTRA_CLIENT_SECRET, ENTRA_REDIRECT_URI])


def _msal_app():
    import msal
    authority = f"https://login.microsoftonline.com/{ENTRA_TENANT_ID}"
    return msal.ConfidentialClientApplication(
        ENTRA_CLIENT_ID, authority=authority, client_credential=ENTRA_CLIENT_SECRET,
    )


def _frontend_base() -> str:
    base = ENTRA_POST_LOGIN_REDIRECT or os.environ.get("APP_BASE_URL", "").strip() or ""
    return base.rstrip("/")


@api.get("/auth/microsoft/config")
async def microsoft_sso_config():
    """Indica si el SSO de Microsoft está configurado (NO expone secretos)."""
    return {"enabled": _entra_enabled()}


@api.get("/auth/microsoft/login")
async def microsoft_sso_login():
    """Inicia el flujo OAuth2 Authorization Code hacia Microsoft Entra ID."""
    global _oauth_idx_ready
    if not _entra_enabled():
        raise HTTPException(status_code=404, detail="SSO de Microsoft no configurado")
    if not _oauth_idx_ready:
        try:
            await db.oauth_states.create_index("expires_at", expireAfterSeconds=0)
        except Exception:
            pass
        _oauth_idx_ready = True
    flow = _msal_app().initiate_auth_code_flow(
        scopes=ENTRA_SCOPES, redirect_uri=ENTRA_REDIRECT_URI, response_mode="query",
    )
    if "error" in flow:
        raise HTTPException(status_code=502, detail=flow.get("error_description", "No se pudo iniciar el SSO"))
    await db.oauth_states.update_one(
        {"_id": flow["state"]},
        {"$set": {"flow": flow, "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10)}},
        upsert=True,
    )
    return RedirectResponse(flow["auth_uri"])


@api.get("/auth/microsoft/callback")
async def microsoft_sso_callback(request: Request):
    """Recibe el retorno de Microsoft, valida el token, vincula al usuario y
    emite el JWT propio de la app. Redirige al frontend con el token en el fragmento."""
    frontend = _frontend_base()
    cb = f"{frontend}/sso/callback"
    if not _entra_enabled():
        return RedirectResponse(f"{frontend}/login")
    params = dict(request.query_params)
    state = params.get("state")
    if not state:
        return RedirectResponse(f"{cb}#error=estado_invalido")
    saved = await db.oauth_states.find_one_and_delete({"_id": state})
    if not saved:
        return RedirectResponse(f"{cb}#error=estado_expirado")
    try:
        result = _msal_app().acquire_token_by_auth_code_flow(saved["flow"], params)
    except ValueError:
        return RedirectResponse(f"{cb}#error=respuesta_invalida")
    if "error" in result or "id_token_claims" not in result:
        return RedirectResponse(f"{cb}#error=autenticacion_fallida")
    claims = result["id_token_claims"]
    # Validaciones de seguridad: audiencia y tenant exactos (single-tenant).
    if claims.get("aud") != ENTRA_CLIENT_ID or claims.get("tid") != ENTRA_TENANT_ID:
        return RedirectResponse(f"{cb}#error=tenant_no_valido")
    email = (claims.get("preferred_username") or claims.get("email") or "").strip().lower()
    display_name = claims.get("name") or email
    if not email:
        return RedirectResponse(f"{cb}#error=sin_correo")
    # Vincula por correo con un usuario existente (los roles se gestionan en la app).
    user = await db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}})
    if not user and ENTRA_AUTO_PROVISION:
        role = ENTRA_DEFAULT_ROLE if ENTRA_DEFAULT_ROLE in ALLOWED_ROLES else "user"
        user = {
            "id": str(uuid.uuid4()),
            "username": email,
            "documento": email,
            "name": display_name,
            "email": email,
            "role": role,
            "ciudad": None,
            "region": None,
            "password_hash": hash_password(uuid.uuid4().hex),  # sin login por contraseña
            "sso_provider": "entra",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.users.insert_one(dict(user))
    if not user:
        return RedirectResponse(f"{cb}#error=usuario_no_registrado")
    token = create_token(user["id"], user["username"], user["role"])
    return RedirectResponse(f"{cb}#token={token}", status_code=303)


# ---- Users mgmt (admin) ----
@api.get("/users")
async def list_users(user: dict = Depends(require_admin)):
    docs = await db.users.find({}, {"_id": 0, "password_hash": 0}).to_list(5000)
    return docs


async def _sync_tecnico_mirror(u: dict):
    """Mantiene db.tool_technicians sincronizado con los usuarios rol 'tecnico' (mismo id),
    para que el módulo de Herramientas siga funcionando sin cambios."""
    try:
        if u.get("role") == "tecnico":
            name = (u.get("name") or "").strip()
            parts = name.split()
            nombre = parts[0] if parts else name
            apellido = " ".join(parts[1:]) if len(parts) > 1 else ""
            codigo = u.get("documento") or u.get("username")
            await db.tool_technicians.update_one(
                {"id": u["id"]},
                {"$set": {
                    "id": u["id"],
                    "codigo": codigo,
                    "nombre": nombre or name,
                    "apellido": apellido,
                    "ciudad": u.get("ciudad"),
                    "email": u.get("email"),
                    "cedula": u.get("documento"),
                }},
                upsert=True,
            )
        else:
            await db.tool_technicians.delete_one({"id": u["id"]})
    except Exception as e:
        logging.warning(f"tecnico mirror sync failed: {e}")


@api.post("/users")
async def create_user(payload: UserCreate, user: dict = Depends(require_admin)):
    documento = (payload.documento or payload.username or "").strip()
    username = (payload.username or payload.documento or "").lower().strip()
    if not username:
        raise HTTPException(status_code=400, detail="Documento de identidad requerido")
    exists = await db.users.find_one({"username": username})
    if exists:
        raise HTTPException(status_code=400, detail="Usuario/documento ya existe")
    if payload.role not in ALLOWED_ROLES:
        raise HTTPException(status_code=400, detail="Rol inválido")
    ciudad, region = await validate_location(db, payload.ciudad, payload.region, payload.role)
    doc = {
        "id": str(uuid.uuid4()),
        "username": username,
        "documento": documento or username,
        "name": payload.name.strip(),
        "email": payload.email,
        "role": payload.role,
        "ciudad": ciudad,
        "region": region,
        "password_hash": hash_password(payload.password),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.users.insert_one(doc)
    await _sync_tecnico_mirror(doc)
    doc.pop("password_hash", None)
    doc.pop("_id", None)
    return doc

USER_TEMPLATE_HEADERS = ["documento", "name", "email", "role", "ciudad", "region", "password"]
USER_DEFAULT_PASSWORD = "indurama123"


@api.get("/users/template")
async def users_template(user: dict = Depends(require_admin)):
    """Plantilla Excel para carga masiva de usuarios. Solo administradores."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from io import BytesIO
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Usuarios"
    ws.append(USER_TEMPLATE_HEADERS)
    ws.append(["0102030405", "Juan Pérez", "juan.perez@indurama.com", "lider", "AMBATO", "R1", ""])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0033A0")
    for i, h in enumerate(USER_TEMPLATE_HEADERS, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(16, len(h) + 10)
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="plantilla_usuarios.xlsx"'},
    )


@api.post("/users/bulk-import")
async def users_bulk_import(file: UploadFile = File(...), user: dict = Depends(require_admin)):
    """Carga masiva de usuarios desde Excel. Solo administradores. 'documento' = login.
    Si la contraseña viene vacía se asigna la contraseña por defecto."""
    import openpyxl
    from io import BytesIO
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Archivo Excel inválido (.xlsx)")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise HTTPException(status_code=400, detail="El archivo está vacío")
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    inserted = 0
    errors = []
    seen = set()
    for idx, row in enumerate(rows[1:], start=2):
        if row is None or all(c is None or str(c).strip() == "" for c in row):
            continue
        rec = {headers[i]: row[i] for i in range(min(len(headers), len(row))) if headers[i]}
        documento = str(rec.get("documento") or "").strip()
        name = str(rec.get("name") or rec.get("nombre") or "").strip()
        if not documento:
            errors.append(f"Fila {idx}: falta 'documento'"); continue
        if not name:
            errors.append(f"Fila {idx}: falta 'name'"); continue
        username = documento.lower()
        role = str(rec.get("role") or "user").strip().lower()
        if role not in ALLOWED_ROLES:
            errors.append(f"Fila {idx}: rol inválido '{role}'"); continue
        if username in seen:
            errors.append(f"Fila {idx}: documento duplicado en el archivo '{documento}'"); continue
        if await db.users.find_one({"username": username}):
            errors.append(f"Fila {idx}: el documento '{documento}' ya existe"); continue
        seen.add(username)
        try:
            ciudad, region = await validate_location(db, rec.get("ciudad"), rec.get("region"), role)
        except HTTPException as e:
            errors.append(f"Fila {idx}: {e.detail}"); continue
        password = str(rec.get("password") or "").strip() or USER_DEFAULT_PASSWORD
        doc = {
            "id": str(uuid.uuid4()),
            "username": username,
            "documento": documento,
            "name": name,
            "email": (str(rec.get("email")).strip() if rec.get("email") else None),
            "role": role,
            "ciudad": ciudad,
            "region": region,
            "password_hash": hash_password(password),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.users.insert_one(doc)
        await _sync_tecnico_mirror(doc)
        inserted += 1
    return {"inserted": inserted, "errors": errors, "total_filas": len(rows) - 1}


@api.patch("/users/{user_id}")
async def update_user(user_id: str, payload: UserUpdate, user: dict = Depends(require_admin)):
    update: Dict[str, Any] = {}
    if payload.name is not None: update["name"] = payload.name
    if payload.email is not None: update["email"] = payload.email
    if payload.documento is not None:
        doc_val = (payload.documento or "").strip()
        if doc_val:
            # el documento es el identificador de login (usuario)
            new_username = doc_val.lower()
            clash = await db.users.find_one({"username": new_username, "id": {"$ne": user_id}})
            if clash:
                raise HTTPException(status_code=400, detail="Otro usuario ya tiene ese documento")
            update["documento"] = doc_val
            update["username"] = new_username
    if payload.role is not None:
        if payload.role not in ALLOWED_ROLES:
            raise HTTPException(status_code=400, detail="Rol inválido")
        update["role"] = payload.role
    if payload.ciudad is not None or payload.region is not None or payload.role is not None:
        current = await db.users.find_one({"id": user_id}, {"_id": 0, "ciudad": 1, "region": 1, "role": 1})
        if not current:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        ciudad, region = await validate_location(
            db,
            payload.ciudad if payload.ciudad is not None else current.get("ciudad"),
            payload.region if payload.region is not None else current.get("region"),
            payload.role or current.get("role"),
            user_id,
        )
        update["ciudad"], update["region"] = ciudad, region
    if payload.password:
        update["password_hash"] = hash_password(payload.password)
    if not update:
        raise HTTPException(status_code=400, detail="Sin cambios")
    res = await db.users.update_one({"id": user_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    updated = await db.users.find_one({"id": user_id}, {"_id": 0, "password_hash": 0})
    if updated:
        await _sync_tecnico_mirror(updated)
    return {"ok": True}

@api.delete("/users/{user_id}")
async def delete_user(user_id: str, user: dict = Depends(require_admin)):
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="No puedes eliminarte a ti mismo")
    await db.users.delete_one({"id": user_id})
    await db.tool_technicians.delete_one({"id": user_id})
    return {"ok": True}

# ---- Generic CRUD for modules ----
MODULES = {
    "flota": "flota",
    "seguros": "seguros",
    "impuestos": "impuestos",
    "talleres": "talleres",
    "conductores": "conductores",
    "multas": "multas",
    "mantenimiento": "mantenimiento",
    "rutas": "rutas",
}

def _norm(s):
    return str(s or "").strip().upper()

async def _resolve_cities(module: str, user: dict, ciudades_param: Optional[str]) -> Optional[set]:
    """Return set of uppercase city names to keep, or None to keep everything."""
    if module in ("talleres", "conductores"):
        return None
    if user.get("role") == "user":
        c = _norm(user.get("ciudad"))
        return {c} if c else set()
    if not ciudades_param:
        return None
    parts = [_norm(p) for p in ciudades_param.split(",") if p and p.strip()]
    return set(parts) if parts else None

async def _filter_by_cities(module: str, docs: list, cities: Optional[set]) -> list:
    if cities is None:
        return docs
    if not cities:
        return []
    if module == "flota":
        return [d for d in docs if _norm(d.get("Ubicacion")) in cities]
    if module == "impuestos":
        return [d for d in docs if _norm(d.get("Ciudad")) in cities]
    flota_docs = await db.flota.find({}, {"_id": 0, "Placa Vehiculo": 1, "Ubicacion": 1}).to_list(5000)
    placas_ok = {_norm(f.get("Placa Vehiculo")) for f in flota_docs if _norm(f.get("Ubicacion")) in cities}
    def get_placa(d):
        v = d.get("Placa Vehículo") or d.get("Placa Vehiculo")
        return _norm(v)
    return [d for d in docs if get_placa(d) in placas_ok]



async def _flota_city(data: dict):
    """La ubicación del vehículo debe existir en el catálogo de ciudades."""
    if str(data.get("Ubicacion") or "").strip():
        c = _norm(data["Ubicacion"])
        if not await db.cities.find_one({"nombre": c}):
            raise HTTPException(status_code=400, detail=f"La ciudad {c} no existe. Créala en el menú Ciudades")
        data["Ubicacion"] = c


def _validate_module(m: str) -> str:
    if m not in MODULES:
        raise HTTPException(status_code=404, detail="Módulo no existe")
    return MODULES[m]


async def _fleet_derived_metrics() -> Dict[str, Dict[str, Any]]:
    """Por placa calcula: odómetro actual (de la última ruta ingresada, campo
    'Km Regreso' = Kms Final), odómetro del último mantenimiento (cualquier tipo), y
    km faltantes para el próximo preventivo (5000 km desde el último preventivo)."""
    MNTO_INTERVALO_KM = 5000
    mnto_all = await db.mantenimiento.find({}, {"_id": 0}).to_list(20000)
    rutas_all = await db.rutas.find(DONE_TRIPS, {"_id": 0}).to_list(50000)

    def _placa(x):
        return str(x.get("Placa Vehiculo") or x.get("Placa Vehículo") or "").strip().upper()

    def _ts(*vals):
        for v in vals:
            d = _parse_dt(v)
            if d:
                try:
                    return d.timestamp()
                except Exception:
                    return 0.0
        return 0.0

    def _route_key(r):
        return (_ts(r.get("Fecha de Llegada"), r.get("Fecha de Salida")), str(r.get("_created_at") or ""), _num(r.get("Kms Final (Odómetro)")))

    def _mnto_key(m):
        return (_ts(m.get("Fecha Salida"), m.get("Fecha Entrada")), str(m.get("_created_at") or ""), _num(m.get("Kilometraje del Odómetro")))

    rutas_by: Dict[str, list] = {}
    mnto_by: Dict[str, list] = {}
    for r in rutas_all:
        p = _placa(r)
        if p:
            rutas_by.setdefault(p, []).append(r)
    for m in mnto_all:
        p = _placa(m)
        if p:
            mnto_by.setdefault(p, []).append(m)

    metrics: Dict[str, Dict[str, Any]] = {}
    for p in set(rutas_by) | set(mnto_by):
        actual = None
        rutas_ok = [r for r in rutas_by.get(p, []) if _num(r.get("Kms Final (Odómetro)")) > 0]
        if rutas_ok:
            actual = _num(max(rutas_ok, key=_route_key).get("Kms Final (Odómetro)"))
        ultimo_mnto = None
        base_prev = None
        mnto_ok = [m for m in mnto_by.get(p, []) if _num(m.get("Kilometraje del Odómetro")) > 0]
        if mnto_ok:
            ultimo_mnto = _num(max(mnto_ok, key=_mnto_key).get("Kilometraje del Odómetro"))
            prevs = [m for m in mnto_ok if str(m.get("Tipo") or "").strip().lower() == "preventivo"]
            if prevs:
                base_prev = _num(max(prevs, key=_mnto_key).get("Kilometraje del Odómetro"))
        falta = None
        if base_prev is not None and actual is not None:
            falta = max(0, int(round(base_prev + MNTO_INTERVALO_KM - actual)))
        metrics[p] = {
            "odom_actual": int(round(actual)) if actual is not None else None,
            "odom_ultimo_mnto": int(round(ultimo_mnto)) if ultimo_mnto is not None else None,
            "falta_prox": falta,
        }
    return metrics


@api.get("/modules/{module}")
async def list_records(module: str, ciudades: Optional[str] = None, user: dict = Depends(get_current_user)):
    if module == "tecnicos":
        techs = await db.users.find({"role": "tecnico"}, {"_id": 0, "password_hash": 0}).to_list(10000)
        return [
            {
                "id": t["id"],
                "nombre": t.get("name"),
                "documento": t.get("documento") or t.get("username"),
                "ciudad": t.get("ciudad"),
                "Ubicacion": t.get("ciudad"),
            }
            for t in sorted(techs, key=lambda x: (x.get("name") or ""))
        ]
    col = _validate_module(module)
    docs = await db[col].find({}, {"_id": 0}).to_list(5000)
    cities = await _resolve_cities(module, user, ciudades)
    result = await _filter_by_cities(module, docs, cities)
    if module == "flota":
        metrics = await _fleet_derived_metrics()
        for d in result:
            p = str(d.get("Placa Vehiculo") or "").strip().upper()
            m = metrics.get(p) or {}
            if m.get("odom_actual") is not None:
                d["Kms Odómetro Actual"] = m["odom_actual"]
            if m.get("odom_ultimo_mnto") is not None:
                d["Kms Odómetro Mnnto. Preventivo"] = m["odom_ultimo_mnto"]
            d["Falta para el próximo Mnnto Prev. (Km)"] = m.get("falta_prox")
    return result

async def _multa_trip_fields(code: str, user: dict) -> dict:
    """Los campos vinculados siempre se derivan del viaje real; nunca del navegador."""
    code = str(code or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="Selecciona un código de viaje")
    trip = await db.rutas.find_one({"Codigo Viaje": code},
                                   {"_id": 0, "Codigo Viaje": 1, "Placa Vehiculo": 1, "Conductor": 1})
    if not trip:
        raise HTTPException(status_code=400, detail="El código de viaje seleccionado no existe")
    cities = await _resolve_cities("rutas", user, None)
    if cities is not None:
        allowed = await _filter_by_cities("rutas", [trip], cities)
        if not allowed:
            raise HTTPException(status_code=403, detail="Este viaje no corresponde a tu ciudad autorizada")
    plate = str(trip.get("Placa Vehiculo") or "").strip()
    driver = str(trip.get("Conductor") or "").strip()
    if not plate or not driver:
        raise HTTPException(status_code=400, detail="El viaje no tiene placa o conductor registrado")
    return {"Nro Viaje": code, "Placa Vehículo": plate, "Conductor": driver}


@api.get("/modules/multas/viajes")
async def multa_trip_options(user: dict = Depends(get_current_user)):
    """Listado para multas, independiente del permiso de consulta de Viaje salida."""
    if user.get("role") != "admin":
        perms = await _effective_perms(user)
        if not (perms.get("veh_multas", {}).get("view") or perms.get("veh_multas", {}).get("edit")):
            raise HTTPException(status_code=403, detail="Sin permiso de consulta de multas")
    trips = await db.rutas.find(
        {"Codigo Viaje": {"$exists": True, "$ne": ""}},
        {"_id": 0, "Codigo Viaje": 1, "Placa Vehiculo": 1, "Conductor": 1}
    ).sort("Codigo Viaje", -1).to_list(50000)
    cities = await _resolve_cities("rutas", user, None)
    return await _filter_by_cities("rutas", trips, cities)


async def _next_multa_number():
    """Secuencial atómico incluso con varios usuarios creando multas a la vez."""
    last = await db.multas.find({}, {"Nro": 1, "_id": 0}).to_list(50000)
    max_existing = max((int(x.get("Nro")) for x in last
                        if str(x.get("Nro") or "").isdigit()), default=0)
    await db.counters.update_one({"_id": "multas_nro"},
                                 {"$max": {"seq": max_existing}}, upsert=True)
    counter = await db.counters.find_one_and_update(
        {"_id": "multas_nro"}, {"$inc": {"seq": 1}},
        return_document=ReturnDocument.AFTER)
    return counter["seq"]


@api.get("/modules/impuestos/lideres")
async def tax_leaders(user: dict = Depends(get_current_user)):
    """Opciones de responsables: únicamente líderes vigentes con ciudad."""
    if user.get("role") != "admin":
        perms = await _effective_perms(user)
        if not (perms.get("veh_impuestos", {}).get("view") or perms.get("veh_impuestos", {}).get("edit")):
            raise HTTPException(403, "Sin permiso para consultar responsables de impuestos")
    cities = await _resolve_cities("impuestos", user, None)
    users = await db.users.find({"role": "lider"}, {"_id": 0, "id": 1, "name": 1,
                                                      "ciudad": 1}).sort("name", 1).to_list(10000)
    return [{"nombre": u.get("name"), "ciudad": _norm(u.get("ciudad"))}
            for u in users if u.get("name") and u.get("ciudad")
            and (cities is None or _norm(u.get("ciudad")) in cities)]


async def _validate_tax_fields(data: dict, user: dict) -> dict:
    """Valida contra catálogos vivos; no aceptar valores inyectados desde cliente."""
    plate = str(data.get("Placa Vehiculo") or "").strip().upper()
    if not plate or not await db.flota.find_one({"Placa Vehiculo": plate}, {"_id": 1}):
        raise HTTPException(400, "Selecciona una placa existente en Flota")
    city = _norm(data.get("Ciudad"))
    if not city or not await db.cities.find_one({"nombre": city}, {"_id": 1}):
        raise HTTPException(400, "Selecciona una ciudad del catálogo")
    allowed = await _resolve_cities("impuestos", user, None)
    if allowed is not None and city not in allowed:
        raise HTTPException(403, "Ciudad no autorizada")
    name = str(data.get("Responsable") or "").strip()
    leader = await db.users.find_one({"role": "lider", "name": name, "ciudad": city}, {"_id": 0, "id": 1})
    if not leader:
        raise HTTPException(400, "El responsable debe ser un líder asignado a la ciudad seleccionada")
    due = str(data.get("Fecha caducidad") or "").strip()
    if not due:
        raise HTTPException(400, "La fecha de caducidad es obligatoria")
    if due:
        try:
            if datetime.strptime(due, "%Y-%m-%d").strftime("%Y-%m-%d") != due:
                raise ValueError("invalid")
        except ValueError:
            raise HTTPException(400, "Fecha caducidad inválida; use AAAA-MM-DD")
    data.update({"Placa Vehiculo": plate, "Ciudad": city, "Responsable": name,
                 "Fecha caducidad": due or None})
    return data


async def _next_impuesto_number() -> int:
    """Secuencial único con reserva atómica, respetando los datos históricos."""
    existing = await db.impuestos.find({}, {"_id": 0, "Nro": 1}).to_list(50000)
    maximum = max((int(x["Nro"]) for x in existing if str(x.get("Nro") or "").isdigit()), default=0)
    await db.counters.update_one({"_id": "impuestos_nro"},
                                 {"$max": {"seq": maximum}}, upsert=True)
    counter = await db.counters.find_one_and_update(
        {"_id": "impuestos_nro"}, {"$inc": {"seq": 1}}, return_document=ReturnDocument.AFTER)
    return counter["seq"]


async def _validate_insurance_fields(data: dict, user: dict) -> dict:
    """La placa proviene del catálogo de flota; su ciudad controla el acceso."""
    plate = _norm(data.get("Placa Vehiculo"))
    vehicle = await db.flota.find_one({"Placa Vehiculo": plate},
                                     {"_id": 0, "Placa Vehiculo": 1, "Ubicacion": 1})
    if not vehicle:
        raise HTTPException(400, "Selecciona una placa existente en Flota")
    city = _norm(vehicle.get("Ubicacion"))
    allowed = await _resolve_cities("seguros", user, None)
    if allowed is not None and city not in allowed:
        raise HTTPException(403, "El vehículo no corresponde a tu ciudad autorizada")
    due = str(data.get("Fecha de Vencimiento") or "").strip()
    if not due:
        raise HTTPException(400, "La fecha de vencimiento del seguro es obligatoria")
    if due:
        try:
            if datetime.strptime(due, "%Y-%m-%d").strftime("%Y-%m-%d") != due:
                raise ValueError("invalid date")
        except ValueError:
            raise HTTPException(400, "Fecha de vencimiento inválida (AAAA-MM-DD)")
    data["Placa Vehiculo"] = plate
    return data


async def _next_insurance_number() -> int:
    """Reservar un número consecutivo sin aceptar un valor enviado por el usuario."""
    historic = await db.seguros.find({}, {"_id": 0, "Nro": 1}).to_list(50000)
    highest = max((int(d["Nro"]) for d in historic
                   if str(d.get("Nro") or "").isdigit()), default=0)
    await db.counters.update_one({"_id": "seguros_nro"},
                                 {"$max": {"seq": highest}}, upsert=True)
    counter = await db.counters.find_one_and_update(
        {"_id": "seguros_nro"}, {"$inc": {"seq": 1}},
        return_document=ReturnDocument.AFTER)
    return counter["seq"]


async def _validate_vehicle_workshop_fields(data: dict) -> dict:
    """Talleres de flota: Ciudad debe existir en el catálogo compartido."""
    city = _norm(data.get("Ciudad"))
    if not city or not await db.cities.find_one({"nombre": city}, {"_id": 1}):
        raise HTTPException(400, "Selecciona una ciudad existente en el menú Ciudades")
    data["Ciudad"] = city
    return data


async def _next_vehicle_workshop_number() -> int:
    """Secuencia atómica que comienza después del mayor Nro histórico."""
    historic = await db.talleres.find({}, {"_id": 0, "Nro": 1}).to_list(50000)
    highest = max((int(str(d["Nro"])) for d in historic
                   if str(d.get("Nro") or "").isdigit()), default=0)
    await db.counters.update_one({"_id": "veh_talleres_nro"},
                                 {"$max": {"seq": highest}}, upsert=True)
    counter = await db.counters.find_one_and_update(
        {"_id": "veh_talleres_nro"}, {"$inc": {"seq": 1}},
        return_document=ReturnDocument.AFTER)
    return counter["seq"]


@api.post("/modules/{module}")
async def create_record(module: str, payload: RecordIn, user: dict = Depends(get_current_user)):
    col = _validate_module(module)
    reskey = VEH_MODULE_RESOURCE.get(module)
    if reskey:
        await _require_resource_edit(reskey, user)
    data = dict(payload.data)
    if module == "rutas":
        raise HTTPException(status_code=400, detail="Registra los viajes desde Viaje salida")
    if module == "flota":
        await _flota_city(data)
    if module == "talleres":
        data = await _validate_vehicle_workshop_fields(data)
        data["Nro"] = await _next_vehicle_workshop_number()
        data.pop("Dirección", None)
    if module == "seguros":
        data = await _validate_insurance_fields(data, user)
        data["Nro"] = await _next_insurance_number()
    if module == "impuestos":
        data = await _validate_tax_fields(data, user)
        data["Nro"] = await _next_impuesto_number()
    if module == "multas":
        data.update(await _multa_trip_fields(data.get("Nro Viaje"), user))
        data["Nro"] = await _next_multa_number()
    # Auto-generate ascending Nro for mantenimiento/flota if not supplied
    if module in ("mantenimiento", "flota") and not data.get("Nro"):
        docs = await db[col].find({}, {"Nro": 1, "_id": 0}).to_list(20000)
        max_nro = 0
        for d in docs:
            try:
                n = int(d.get("Nro") or 0)
                if n > max_nro: max_nro = n
            except Exception:
                pass
        data["Nro"] = max_nro + 1
    doc = {"id": str(uuid.uuid4()), **data, "_created_by": user["username"], "_created_at": datetime.now(timezone.utc).isoformat()}
    await db[col].insert_one(doc)
    doc.pop("_id", None)

    # Notify by email when a multa is created without payment date
    if module == "multas" and not data.get("Fecha de pago"):
        try:
            await _notify_multa_sin_pago(data)
        except Exception as e:
            logging.warning(f"Multa notify failed: {e}")

    return doc

@api.put("/modules/{module}/{record_id}")
async def update_record(module: str, record_id: str, payload: RecordIn, user: dict = Depends(get_current_user)):
    col = _validate_module(module)
    reskey = VEH_MODULE_RESOURCE.get(module)
    if reskey:
        await _require_resource_edit(reskey, user)
    data = {k: v for k, v in payload.data.items() if k != "id"}
    if module == "rutas":
        data = {k: v for k, v in data.items() if k not in PROTECTED_TRIP_KEYS}
        cur = await db.rutas.find_one({"id": record_id}, {"_id": 0, "Estado Viaje": 1})
        if cur and cur.get("Estado Viaje") == "En curso":
            raise HTTPException(status_code=400, detail="Completa este viaje desde Viaje retorno")
    if module == "flota":
        await _flota_city(data)
    if module == "talleres":
        original_workshop = await db.talleres.find_one({"id": record_id}, {"_id": 0})
        if not original_workshop:
            raise HTTPException(404, "Taller no encontrado")
        data = await _validate_vehicle_workshop_fields({**original_workshop, **data})
        data["Nro"] = original_workshop.get("Nro")  # Inmutable incluso en API.
        data.pop("Dirección", None)  # Se conserva el campo histórico en MongoDB.
    if module == "seguros":
        original_insurance = await db.seguros.find_one({"id": record_id}, {"_id": 0})
        if not original_insurance:
            raise HTTPException(404, "Póliza no encontrada")
        data = await _validate_insurance_fields({**original_insurance, **data}, user)
        data["Nro"] = original_insurance.get("Nro")  # El secuencial no puede editarse.
    if module == "impuestos":
        original = await db.impuestos.find_one({"id": record_id}, {"_id": 0})
        if not original:
            raise HTTPException(404, "Impuesto no encontrado")
        data = await _validate_tax_fields({**original, **data}, user)
        data["Nro"] = original.get("Nro")  # Nunca permitir modificar secuencial
    if module == "multas":
        existing = await db.multas.find_one({"id": record_id}, {"_id": 0,
            "Nro": 1, "Nro Viaje": 1, "Placa Vehículo": 1, "Conductor": 1})
        if not existing:
            raise HTTPException(status_code=404, detail="Multa no encontrada")
        data["Nro"] = existing.get("Nro")  # Secuencial inmutable.
        trip_code = str(data.get("Nro Viaje") or existing.get("Nro Viaje") or "").strip()
        if trip_code.startswith("VJ-"):
            data.update(await _multa_trip_fields(trip_code, user))
        else:
            # Multas antiguas sin viaje válido: conservar datos, no permitir sobrescribirlos.
            for key in ("Nro Viaje", "Placa Vehículo", "Conductor"):
                data[key] = existing.get(key)
    data["_updated_by"] = user["username"]
    data["_updated_at"] = datetime.now(timezone.utc).isoformat()
    res = await db[col].update_one({"id": record_id}, {"$set": data})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Registro no encontrado")
    return {"ok": True}

@api.delete("/modules/{module}/{record_id}")
async def delete_record(module: str, record_id: str, user: dict = Depends(get_current_user)):
    col = _validate_module(module)
    reskey = VEH_MODULE_RESOURCE.get(module)
    if reskey:
        await _require_resource_edit(reskey, user)
    await db[col].delete_one({"id": record_id})
    return {"ok": True}

# ---- Dashboard ----
def _num(v):
    try:
        if v is None or v == "":
            return 0.0
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).replace("$", "").replace(",", "").strip()
        return float(s)
    except Exception:
        return 0.0

def _parse_dt(s):
    if not s: return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        try:
            return datetime.strptime(str(s)[:10], "%Y-%m-%d")
        except Exception:
            return None

@api.get("/dashboard")
async def dashboard(
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
    ciudades: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    flota_all = await db.flota.find({}, {"_id": 0}).to_list(5000)
    seguros_all = await db.seguros.find({}, {"_id": 0}).to_list(5000)
    impuestos_all = await db.impuestos.find({}, {"_id": 0}).to_list(5000)
    multas_all = await db.multas.find({}, {"_id": 0}).to_list(5000)
    mantenimiento_all = await db.mantenimiento.find({}, {"_id": 0}).to_list(5000)

    # Resolve city set (uses user's ciudad if role=user, else the query param for admin)
    cities = await _resolve_cities("flota", user, ciudades)

    flota = await _filter_by_cities("flota", flota_all, cities)
    seguros = await _filter_by_cities("seguros", seguros_all, cities)
    impuestos = await _filter_by_cities("impuestos", impuestos_all, cities)
    multas = await _filter_by_cities("multas", multas_all, cities)
    mantenimiento = await _filter_by_cities("mantenimiento", mantenimiento_all, cities)

    # placa -> ubicacion & data
    placa_to_ciudad = {v.get("Placa Vehiculo"): v.get("Ubicacion") or "Sin ciudad" for v in flota if v.get("Placa Vehiculo")}

    # Gasto por vehiculo (placa)
    gasto_por_vehiculo: Dict[str, float] = {}
    def add(placa, val):
        if not placa: return
        gasto_por_vehiculo[placa] = gasto_por_vehiculo.get(placa, 0) + _num(val)

    for r in seguros: add(r.get("Placa Vehiculo"), r.get("Importe Pagado ()") or r.get("Importe Pagado ($)"))
    for r in impuestos: add(r.get("Placa Vehiculo"), r.get("Impuesto ($)"))
    for r in multas: add(r.get("Placa Vehículo") or r.get("Placa Vehiculo"), r.get("Importe pagado ($)") or r.get("Importe multa ($)"))
    for r in mantenimiento: add(r.get("Placa Vehiculo"), r.get("Costo Total ($)"))

    # Gasto por ciudad
    gasto_por_ciudad: Dict[str, float] = {}
    for placa, total in gasto_por_vehiculo.items():
        c = placa_to_ciudad.get(placa, "Sin ciudad")
        gasto_por_ciudad[c] = gasto_por_ciudad.get(c, 0) + total

    # Multas por conductor
    multas_por_conductor: Dict[str, Dict[str, float]] = {}
    for r in multas:
        cond = (r.get("Conductor") or "Sin conductor").strip() or "Sin conductor"
        if cond not in multas_por_conductor:
            multas_por_conductor[cond] = {"cantidad": 0, "total": 0.0, "pagado": 0.0, "debe": 0.0}
        multas_por_conductor[cond]["cantidad"] += 1
        multas_por_conductor[cond]["total"] += _num(r.get("Importe multa ($)"))
        multas_por_conductor[cond]["pagado"] += _num(r.get("Importe pagado ($)"))
        multas_por_conductor[cond]["debe"] += _num(r.get("Debe ($)"))

    # Consumo por vehículo (a partir de flota: km recorrido = actual - inicial; combustible aproximado)
    consumo_por_vehiculo = []
    total_km = 0.0
    total_gasto_mantenimiento = 0.0
    for v in flota:
        placa = v.get("Placa Vehiculo")
        if not placa: continue
        km_ini = _num(v.get("Kms Odómetro Inicial"))
        km_act = _num(v.get("Kms Odómetro Actual"))
        km = max(km_act - km_ini, 0)
        total_km += km
        consumo_por_vehiculo.append({
            "placa": placa,
            "modelo": f"{v.get('Marca','')} {v.get('Modelo','')}".strip(),
            "km_recorridos": km,
            "km_actual": km_act,
        })
    for r in mantenimiento:
        total_gasto_mantenimiento += _num(r.get("Costo Total ($)"))

    # Consumo combustible desde Rutas (con filtro de fecha)
    rutas_all = await db.rutas.find(DONE_TRIPS, {"_id": 0}).to_list(20000)
    rutas = await _filter_by_cities("rutas", rutas_all, cities)
    d_from = _parse_dt(desde) if desde else None
    d_to = _parse_dt(hasta) if hasta else None
    combustible_por_vehiculo: Dict[str, Dict[str, float]] = {}
    for r in rutas:
        fecha = _parse_dt(r.get("Fecha de Salida"))
        if d_from and fecha and fecha < d_from: continue
        if d_to and fecha and fecha > d_to: continue
        placa = r.get("Placa Vehiculo")
        if not placa: continue
        # Km from odometer diff (source of truth, ignore stored "Kms Recorridos" which may be dirty)
        km_ini = _num(r.get("Kms Inicial (Odómetro)"))
        km_fin = _num(r.get("Kms Final (Odómetro)"))
        km = km_fin - km_ini
        if km <= 0 or km > 3000:  # ignore outliers / invalid rows
            continue
        precio = _num(r.get("Precio x Galón ($/gal)"))
        total_comb = _num(r.get("Total Combustible ($)"))
        vol = _num(r.get("Volumen de Combustible (gal)"))
        # Prefer computed volume from precio+total if consistent; else use stored volume
        if precio > 0 and total_comb > 0:
            vol = total_comb / precio
        # Only count fuel figures if we actually have consumption data
        if vol <= 0 or total_comb <= 0:
            vol = 0
            total_comb = 0
        if placa not in combustible_por_vehiculo:
            combustible_por_vehiculo[placa] = {"km": 0.0, "galones": 0.0, "gasto": 0.0, "viajes": 0, "km_con_comb": 0.0}
        combustible_por_vehiculo[placa]["km"] += km
        combustible_por_vehiculo[placa]["galones"] += vol
        combustible_por_vehiculo[placa]["gasto"] += total_comb
        combustible_por_vehiculo[placa]["viajes"] += 1
        if vol > 0:
            combustible_por_vehiculo[placa]["km_con_comb"] += km

    consumo_combustible = []
    for placa, s in combustible_por_vehiculo.items():
        # Use only km_con_comb (km on trips where we had fuel data) for the ratio
        km_gal = (s["km_con_comb"] / s["galones"]) if s["galones"] > 0 else 0
        # Sanity cap: realistic vehicle range 3-30 km/gal; anything outside is dirty
        if km_gal > 60 or km_gal < 0:
            km_gal = 0
        consumo_combustible.append({
            "placa": placa,
            "km_recorridos": round(s["km"], 2),
            "galones": round(s["galones"], 2),
            "gasto": round(s["gasto"], 2),
            "km_por_galon": round(km_gal, 2),
            "viajes": s["viajes"],
        })
    # Sort by rendimiento (km/gal) for the fuel efficiency chart
    consumo_combustible.sort(key=lambda x: -x["km_por_galon"])

    total_gasto = sum(gasto_por_vehiculo.values())
    promedio_km = (total_km / len(consumo_por_vehiculo)) if consumo_por_vehiculo else 0
    total_galones = sum(x["galones"] for x in consumo_combustible)
    # Average km/gal computed only from vehicles with valid km/gal (>0)
    valid = [x for x in consumo_combustible if x["km_por_galon"] > 0]
    km_gal_prom = sum(x["km_por_galon"] for x in valid) / len(valid) if valid else 0

    return {
        "kpis": {
            "total_vehiculos": len(flota),
            "total_conductores": len((await db.conductores.find({}, {"_id": 0}).to_list(5000))),
            "gasto_total": round(total_gasto, 2),
            "km_total": round(total_km, 2),
            "km_promedio": round(promedio_km, 2),
            "gasto_mantenimiento": round(total_gasto_mantenimiento, 2),
            "total_galones": round(total_galones, 2),
            "km_por_galon_prom": round(km_gal_prom, 2),
            "ciudades_activas": sorted(list(cities)) if cities else None,
        },
        "consumo_combustible": consumo_combustible,
        "gasto_por_vehiculo": [
            {"placa": p, "gasto": round(t, 2)} for p, t in sorted(gasto_por_vehiculo.items(), key=lambda x: -x[1])
        ],
        "gasto_por_ciudad": [
            {"ciudad": c, "gasto": round(t, 2)} for c, t in sorted(gasto_por_ciudad.items(), key=lambda x: -x[1])
        ],
        "multas_por_conductor": [
            {"conductor": c, **{k: round(v, 2) for k, v in stats.items()}}
            for c, stats in sorted(multas_por_conductor.items(), key=lambda x: -x[1]["total"])
        ],
        "consumo_por_vehiculo": sorted(consumo_por_vehiculo, key=lambda x: -x["km_recorridos"])[:20],
    }

@api.get("/cities")
async def list_cities(user: dict = Depends(get_current_user)):
    _, cities = await catalog_lists(db)
    return {"cities": [c["nombre"] for c in cities]}

# ---- Alerts / Export / Map ----
CITY_COORDS = {
    "AMBATO": [-1.2544, -78.6267],
    "CUENCA": [-2.9006, -78.9962],
    "GUAYAQUIL": [-2.1709, -79.9224],
    "MACHALA": [-3.2581, -79.9553],
    "LOJA": [-3.9931, -79.2042],
    "MANTA": [-0.9677, -80.7089],
    "QUEVEDO": [-1.0233, -79.4677],
    "QUITO": [-0.1807, -78.4678],
    "STO DOMINGO": [-0.2542, -79.1719],
    "SANTO DOMINGO": [-0.2542, -79.1719],
    "MILAGRO": [-2.1342, -79.5872],
    "BUENA FE": [-0.8853, -79.4967],
    "DAULE": [-1.8635, -79.9739],
    "BABAHOYO": [-1.8016, -79.5346],
    "DURAN": [-2.1717, -79.8300],
    "LIBERTAD": [-2.2333, -80.9000],
    "LA LIBERTAD": [-2.2333, -80.9000],
    "TRIUNFO": [-2.3833, -79.4667],
    "EL TRIUNFO": [-2.3833, -79.4667],
    "LA MANA": [-0.9439, -79.2264],
    "SALITRE": [-1.8500, -79.7833],
    "SAMBORONDON": [-1.9614, -79.7239],
    "RUTA DEL SOL": [-1.9500, -80.7500],
    "VIA A DAULE": [-1.9500, -79.9739],
    "VIA LA COSTA": [-2.1800, -80.2000],
    "CDLAS NORTE": [-2.1200, -79.9000],
    "GUASMO - CENTRO": [-2.2500, -79.8800],
    "GUASMO": [-2.2500, -79.8800],
    "DURAN - VIA SAMBORONDON": [-2.0500, -79.7800],
    "SAMBORONDON-SALITRE": [-1.9000, -79.7500],
}

def _norm_city(name):
    if not name: return None
    return str(name).strip().upper()

def _iso_date(v):
    if not v: return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None

@api.get("/alerts")
async def get_alerts(dias: int = 30, user: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    limit = now + timedelta(days=dias)
    alerts = []

    seguros = await db.seguros.find({}, {"_id": 0}).to_list(5000)
    flota = await db.flota.find({}, {"_id": 0}).to_list(5000)
    city_by_plate = {_norm(x.get("Placa Vehiculo")): _norm(x.get("Ubicacion"))
                     for x in flota}
    visible_cities = await _resolve_cities("seguros", user, None)
    today_ec = datetime.now(timezone(timedelta(hours=-5))).date()
    for s in seguros:
        plate = _norm(s.get("Placa Vehiculo"))
        if visible_cities is not None and city_by_plate.get(plate) not in visible_cities:
            continue
        try:
            due = datetime.strptime(str(s.get("Fecha de Vencimiento") or "")[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        remaining = (due - today_ec).days
        # Avisar desde siete días antes; el plazo elegido en el filtro no amplía esa ventana.
        if remaining <= min(dias, 7):
            alerts.append({
                "tipo": "Seguro", "modulo": "seguros", "placa": plate,
                "descripcion": f"Póliza {s.get('Aseguradora') or s.get('Poliza seguro') or ''}".strip(),
                "fecha_vencimiento": due.isoformat(), "dias_restantes": remaining,
                "severity": "vencido" if remaining < 0 else "critico",
            })

    for f in flota:
        estado = str(f.get("Estado Mantenimiento Preventivo") or "").lower()
        falta = _num(f.get("Falta para el próximo Mnnto Prev. (Km)"))
        if estado == "ingresar a taller" or falta < 0:
            alerts.append({
                "tipo": "Mantenimiento",
                "modulo": "flota",
                "placa": f.get("Placa Vehiculo"),
                "descripcion": f"Mnto preventivo vencido — {f.get('Marca','')} {f.get('Modelo','')}".strip(),
                "fecha_vencimiento": None,
                "dias_restantes": None,
                "severity": "critico",
                "km_atraso": abs(int(falta)) if falta < 0 else 0,
            })
        elif 0 <= falta <= 500:
            alerts.append({
                "tipo": "Mantenimiento",
                "modulo": "flota",
                "placa": f.get("Placa Vehiculo"),
                "descripcion": f"Mnto próximo — faltan {int(falta)} Km",
                "fecha_vencimiento": None,
                "dias_restantes": None,
                "severity": "advertencia",
                "km_restantes": int(falta),
            })

    # Mantenimiento preventivo por kilometraje: cada 5000 km desde el último preventivo.
    MNTO_INTERVALO_KM = 5000
    mnto_all = await db.mantenimiento.find({}, {"_id": 0}).to_list(20000)
    rutas_all = await db.rutas.find(DONE_TRIPS, {"_id": 0}).to_list(50000)
    # Último odómetro por placa (de la última ruta: mayor Kms Final)
    odom_actual = {}
    for r in rutas_all:
        p = str(r.get("Placa Vehiculo") or "").strip().upper()
        if not p:
            continue
        kf = _num(r.get("Kms Final (Odómetro)"))
        if kf and kf > odom_actual.get(p, 0):
            odom_actual[p] = kf
    # Último odómetro de mantenimiento preventivo por placa (base)
    base_prev = {}
    for m in mnto_all:
        if str(m.get("Tipo") or "").strip().lower() != "preventivo":
            continue
        p = str(m.get("Placa Vehiculo") or "").strip().upper()
        if not p:
            continue
        km = _num(m.get("Kilometraje del Odómetro"))
        if km and km >= base_prev.get(p, 0):
            base_prev[p] = km
    for p, base in base_prev.items():
        actual = odom_actual.get(p)
        if not actual:
            continue
        recorrido = actual - base
        proximo = base + MNTO_INTERVALO_KM
        falta = proximo - actual
        if recorrido >= MNTO_INTERVALO_KM:
            alerts.append({
                "tipo": "Mantenimiento",
                "modulo": "mantenimiento",
                "placa": p,
                "descripcion": f"Mnto preventivo requerido — {int(recorrido):,} Km desde el último preventivo (cada {MNTO_INTERVALO_KM:,} Km)",
                "fecha_vencimiento": None,
                "dias_restantes": None,
                "severity": "critico",
                "km_atraso": int(recorrido - MNTO_INTERVALO_KM),
            })
        elif 0 <= falta <= 500:
            alerts.append({
                "tipo": "Mantenimiento",
                "modulo": "mantenimiento",
                "placa": p,
                "descripcion": f"Mnto preventivo próximo — faltan {int(falta):,} Km (cada {MNTO_INTERVALO_KM:,} Km)",
                "fecha_vencimiento": None,
                "dias_restantes": None,
                "severity": "advertencia",
                "km_restantes": int(falta),
            })

    impuestos = await db.impuestos.find({}, {"_id": 0}).to_list(5000)
    today_ec = datetime.now(timezone(timedelta(hours=-5))).date()
    visible_cities = await _resolve_cities("impuestos", user, None)
    for i in impuestos:
        ciudad_impuesto = _norm(i.get("Ciudad"))
        if visible_cities is not None and ciudad_impuesto not in visible_cities:
            continue
        due = str(i.get("Fecha caducidad") or "").strip()
        date_due = None
        try:
            date_due = datetime.strptime(due, "%Y-%m-%d").date() if due else None
        except ValueError:
            pass  # Fechas históricas mal formadas: no inventar vencimientos.
        days_left = (date_due - today_ec).days if date_due else None
        # Un vencimiento se alerta aun si ya figura un pago anterior: puede requerir renovación.
        if days_left is not None and days_left <= min(dias, 7):
            alerts.append({
                "tipo": "Impuesto",
                "modulo": "impuestos",
                "placa": i.get("Placa Vehiculo"),
                "descripcion": f"{i.get('Tipo Impuesto','')} — caduca {due} · {ciudad_impuesto}",
                "fecha_vencimiento": due,
                "dias_restantes": days_left,
                "severity": "vencido" if days_left < 0 else ("critico" if days_left <= 7 else "advertencia"),
            })
        elif not date_due and not i.get("Fecha de pago"):
            alerts.append({
                "tipo": "Impuesto", "modulo": "impuestos",
                "placa": i.get("Placa Vehiculo"),
                "descripcion": f"{i.get('Tipo Impuesto','')} {i.get('Año Impuesto','')} sin pago",
                "fecha_vencimiento": None, "dias_restantes": None, "severity": "critico",
            })

    # Sort: severity (vencido > critico > advertencia), then by dias_restantes asc
    order = {"vencido": 0, "critico": 1, "advertencia": 2}
    alerts.sort(key=lambda a: (order.get(a["severity"], 3), a.get("dias_restantes") if a.get("dias_restantes") is not None else 999))

    return {
        "total": len(alerts),
        "por_tipo": {
            "seguros": sum(1 for a in alerts if a["tipo"] == "Seguro"),
            "mantenimiento": sum(1 for a in alerts if a["tipo"] == "Mantenimiento"),
            "impuestos": sum(1 for a in alerts if a["tipo"] == "Impuesto"),
        },
        "alertas": alerts,
    }

@api.get("/modules/{module}/export")
async def export_module(module: str, user: dict = Depends(get_current_user)):
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from io import BytesIO
    col = _validate_module(module)
    docs = await db[col].find({}, {"_id": 0}).to_list(50000)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = module.capitalize()
    if not docs:
        ws.append(["Sin datos"])
    else:
        # Collect headers, put 'id' first
        headers = list(dict.fromkeys(k for d in docs for k in d.keys() if not k.startswith("_")))
        if "id" in headers:
            headers.remove("id")
            headers = ["id"] + headers
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="D92D20")
        for d in docs:
            ws.append([d.get(h) if not isinstance(d.get(h), (list, dict)) else str(d.get(h)) for h in headers])
        for i, h in enumerate(headers, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(12, min(40, len(str(h)) + 4))
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"{module}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _module_headers(docs: list) -> list:
    """Encabezados para plantilla/import: claves de los documentos, sin 'id' ni internos."""
    headers = list(dict.fromkeys(k for d in docs for k in d.keys() if not k.startswith("_") and k != "id"))
    return headers


@api.get("/modules/{module}/template")
async def module_template(module: str, user: dict = Depends(require_admin)):
    """Plantilla Excel (solo encabezados) para carga masiva. Solo administradores."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from io import BytesIO
    col = _validate_module(module)
    docs = await db[col].find({}, {"_id": 0}).to_list(2000)
    headers = _module_headers(docs)
    if not headers:
        headers = ["Placa Vehiculo"] if module == "flota" else ["Nombre"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Plantilla"
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0033A0")
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(14, min(42, len(str(h)) + 4))
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="plantilla_{module}.xlsx"'},
    )


@api.post("/modules/{module}/bulk-import")
async def module_bulk_import(module: str, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    """Carga masiva desde Excel. Solo administradores. La primera fila debe ser los encabezados."""
    import openpyxl
    from io import BytesIO
    col = _validate_module(module)
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Archivo Excel inválido (.xlsx)")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise HTTPException(status_code=400, detail="El archivo está vacío")
    headers = [str(h).strip() if h is not None else "" for h in rows[0]]
    inserted = 0
    errors = []
    to_insert = []
    for idx, row in enumerate(rows[1:], start=2):
        if row is None or all(c is None or str(c).strip() == "" for c in row):
            continue
        doc = {"id": str(uuid.uuid4())}
        for h, val in zip(headers, row):
            if not h or h.lower() == "id":
                continue
            if val is None:
                continue
            doc[h] = val
        if len(doc) <= 1:
            continue
        if module == "flota" and str(doc.get("Ubicacion") or "").strip():
            try:
                await _flota_city(doc)
            except HTTPException as e:
                errors.append(f"Fila {idx}: {e.detail}")
                continue
        # Auto Nro para mantenimiento si no viene
        to_insert.append(doc)
    if to_insert:
        try:
            await db[col].insert_many(to_insert)
            inserted = len(to_insert)
        except Exception as e:
            errors.append(str(e))
    return {"inserted": inserted, "errors": errors, "total_filas": len(rows) - 1}



@api.get("/rutas/map")
async def rutas_map(desde: Optional[str] = None, hasta: Optional[str] = None, user: dict = Depends(get_current_user)):
    rutas = await db.rutas.find(DONE_TRIPS, {"_id": 0}).to_list(20000)
    d_from = _parse_dt(desde) if desde else None
    d_to = _parse_dt(hasta) if hasta else None

    ciudades: Dict[str, Dict[str, Any]] = {}
    rutas_agg: Dict[tuple, int] = {}
    unknown = set()

    for r in rutas:
        fecha = _parse_dt(r.get("Fecha de Salida"))
        if d_from and fecha and fecha < d_from: continue
        if d_to and fecha and fecha > d_to: continue
        origen = _norm_city(r.get("Origen"))
        destino = _norm_city(r.get("Destino"))
        if not origen or not destino: continue
        for c in (origen, destino):
            if c in CITY_COORDS:
                if c not in ciudades:
                    ciudades[c] = {"nombre": c, "lat": CITY_COORDS[c][0], "lng": CITY_COORDS[c][1], "viajes": 0}
                ciudades[c]["viajes"] += 1
            else:
                unknown.add(c)
        if origen in CITY_COORDS and destino in CITY_COORDS and origen != destino:
            key = tuple(sorted([origen, destino]))
            rutas_agg[key] = rutas_agg.get(key, 0) + 1

    rutas_list = [
        {
            "origen": a,
            "destino": b,
            "viajes": count,
            "coords": [CITY_COORDS[a], CITY_COORDS[b]],
        }
        for (a, b), count in sorted(rutas_agg.items(), key=lambda x: -x[1])
    ]

    return {
        "ciudades": sorted(ciudades.values(), key=lambda c: -c["viajes"]),
        "rutas": rutas_list,
        "no_mapeadas": sorted(list(unknown)),
    }

# ---- Vehicle history + PDF + Email ----
EMAIL_BASE_URL = "https://integrations.emergentagent.com"
EMAIL_KEY = os.environ.get("EMERGENT_EMAIL_KEY", "")
EMAIL_FROM_NAME = os.environ.get("EMAIL_FROM_NAME", "Control de Flota")
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO")

_SHORTENERS = ("bit.ly", "tinyurl.com", "t.co", "is.gd", "cutt.ly", "goo.gl", "rebrand.ly")
_CRED_ASK = ("reply with your password", "reply with the code", "send your password", "cvv",
             "send us your password", "enter your password below", "confirm your card number",
             "your full card number", "seed phrase", "recovery phrase", "verify your card",
             "social security number", "confirm your bank details")
_HOSTISH = re.compile(r"\b(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})", re.I)

def _host_ok(host: str) -> bool:
    if not host or "xn--" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return not any(host == s or host.endswith("." + s) for s in _SHORTENERS)

def _same_site(shown: str, real: str) -> bool:
    return shown == real or real.endswith("." + shown) or shown.endswith("." + real)

class _EmailScan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.urls, self.anchors = set(), [], []
        self._href, self._text = None, []
    def handle_starttag(self, tag, attrs):
        self.tags.add(tag.lower())
        self.urls += [v for k, v in attrs if k.lower() in ("href", "src") and v]
        if tag.lower() == "a":
            self._href = dict((k.lower(), v) for k, v in attrs).get("href")
            self._text = []
    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)
    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            self.anchors.append((self._href, "".join(self._text)))
            self._href, self._text = None, []

def _assert_safe_email(subject: str, html: str) -> None:
    scan = _EmailScan(); scan.feed(html)
    if scan.tags & {"form", "input", "textarea", "select"}:
        raise ValueError("No forms or input fields in email (G2)")
    body = f"{subject}\n{html}".lower()
    for p in _CRED_ASK:
        if p in body:
            raise ValueError(f"Email asks for credentials: {p!r} (G2)")
    for url in scan.urls:
        low = url.strip().lower()
        if low.startswith(("mailto:", "tel:", "cid:", "#")):
            continue
        if not low.startswith("https://"):
            raise ValueError(f"Email links must be https: {url!r} (G3)")
        host = urlparse(low).hostname or ""
        if not _host_ok(host) or urlparse(low).username is not None:
            raise ValueError(f"Bad URL: {url!r} (G3)")
    for href, text in scan.anchors:
        real = urlparse(href.strip().lower()).hostname or ""
        if not real: continue
        for m in _HOSTISH.finditer(text):
            if not _same_site(m.group(1).lower(), real):
                raise ValueError(f"Anchor text {m.group(1)!r} != real host {real!r} (G3)")

async def _send_email(*, to: str, subject: str, html: str) -> Optional[str]:
    if not EMAIL_KEY:
        raise HTTPException(status_code=503, detail="Servicio de email no configurado")
    _assert_safe_email(subject, html)
    payload = {"to": [to], "subject": subject, "html": html, "from_name": EMAIL_FROM_NAME}
    if EMAIL_REPLY_TO:
        payload["contact_email"] = EMAIL_REPLY_TO
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{EMAIL_BASE_URL}/api/v1/email/send",
                headers={"X-Email-Key": EMAIL_KEY},
                json=payload,
            )
        resp.raise_for_status()
        return resp.json().get("id")
    except httpx.HTTPStatusError as e:
        logging.error(f"Email send failed: {e.response.status_code} {e.response.text}")
        raise HTTPException(status_code=502, detail=f"Envío falló: {e.response.status_code}")

@api.get("/vehicles/{placa}/history")
async def vehicle_history(placa: str, user: dict = Depends(get_current_user)):
    placa = placa.upper().strip()
    vehiculo = await db.flota.find_one({"Placa Vehiculo": placa}, {"_id": 0})
    if not vehiculo:
        raise HTTPException(status_code=404, detail="Vehículo no encontrado")

    seguros = await db.seguros.find({"Placa Vehiculo": placa}, {"_id": 0}).to_list(500)
    impuestos = await db.impuestos.find({"Placa Vehiculo": placa}, {"_id": 0}).to_list(500)
    mantenimiento = await db.mantenimiento.find({"Placa Vehiculo": placa}, {"_id": 0}).to_list(500)
    rutas = await db.rutas.find({"Placa Vehiculo": placa, **DONE_TRIPS}, {"_id": 0}).to_list(2000)
    multas_a = await db.multas.find({"Placa Vehículo": placa}, {"_id": 0}).to_list(500)
    multas_b = await db.multas.find({"Placa Vehiculo": placa}, {"_id": 0}).to_list(500)
    multas = multas_a + multas_b

    total_seguros = sum(_num(s.get("Importe Pagado ()") or s.get("Importe Pagado ($)")) for s in seguros)
    total_impuestos = sum(_num(i.get("Impuesto ($)")) for i in impuestos)
    total_mnto = sum(_num(m.get("Costo Total ($)")) for m in mantenimiento)
    total_multas = sum(_num(m.get("Importe pagado ($)")) for m in multas)
    total_combustible = sum(_num(r.get("Total Combustible ($)")) for r in rutas)
    km_rutas = 0.0
    for r in rutas:
        km = _num(r.get("Kms Final (Odómetro)")) - _num(r.get("Kms Inicial (Odómetro)"))
        if 0 < km < 3000: km_rutas += km

    return {
        "vehiculo": vehiculo,
        "seguros": seguros,
        "impuestos": impuestos,
        "mantenimiento": mantenimiento,
        "rutas": rutas,
        "multas": multas,
        "totales": {
            "seguros": round(total_seguros, 2),
            "impuestos": round(total_impuestos, 2),
            "mantenimiento": round(total_mnto, 2),
            "multas": round(total_multas, 2),
            "combustible": round(total_combustible, 2),
            "gasto_total": round(total_seguros + total_impuestos + total_mnto + total_multas + total_combustible, 2),
            "km_recorridos": round(km_rutas, 2),
            "rutas_count": len(rutas),
        },
    }

@api.get("/vehicles/history/summary")
async def vehicles_history_summary(
    placas: Optional[str] = None,
    ciudad: Optional[str] = None,
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    """Resumen de rutas por periodo para uno o varios vehículos, o todos los de una ciudad.
    Devuelve total de km recorridos, consumo promedio (Km/gal), galones y combustible ($)."""
    flota = await db.flota.find({}, {"_id": 0}).to_list(10000)
    placa_set = None
    if placas:
        placa_set = {p.strip().upper() for p in placas.split(",") if p.strip()}
    ciudad_norm = (ciudad or "").strip().upper()
    target = {}
    for v in flota:
        p = str(v.get("Placa Vehiculo") or "").strip().upper()
        if not p:
            continue
        if placa_set is not None and p not in placa_set:
            continue
        if ciudad_norm and str(v.get("Ubicacion") or "").strip().upper() != ciudad_norm:
            continue
        target[p] = v
    placas_objetivo = list(target.keys())

    def _in_range(r):
        f = str(r.get("Fecha de Salida") or "")[:10]
        if desde and f and f < desde:
            return False
        if hasta and f and f > hasta:
            return False
        return True

    per_vehiculo = {}
    total_km = 0.0
    total_gal = 0.0
    total_comb = 0.0
    total_rutas = 0
    if placas_objetivo:
        rutas = await db.rutas.find({"Placa Vehiculo": {"$in": placas_objetivo}, **DONE_TRIPS}, {"_id": 0}).to_list(50000)
        for r in rutas:
            if not _in_range(r):
                continue
            p = str(r.get("Placa Vehiculo") or "").strip().upper()
            km = _num(r.get("Kms Final (Odómetro)")) - _num(r.get("Kms Inicial (Odómetro)"))
            if not (0 < km < 3000):
                km = 0.0
            gal = _num(r.get("Volumen de Combustible (gal)"))
            comb = _num(r.get("Total Combustible ($)"))
            pv = per_vehiculo.setdefault(p, {"placa": p, "ciudad": target[p].get("Ubicacion"),
                                             "marca": target[p].get("Marca"), "modelo": target[p].get("Modelo"),
                                             "km": 0.0, "galones": 0.0, "combustible": 0.0, "rutas": 0})
            pv["km"] += km
            pv["galones"] += gal
            pv["combustible"] += comb
            pv["rutas"] += 1
            total_km += km
            total_gal += gal
            total_comb += comb
            total_rutas += 1

    detalle = []
    for pv in per_vehiculo.values():
        pv["consumo_promedio"] = round(pv["km"] / pv["galones"], 2) if pv["galones"] > 0 else 0
        pv["km"] = round(pv["km"], 2)
        pv["galones"] = round(pv["galones"], 2)
        pv["combustible"] = round(pv["combustible"], 2)
        detalle.append(pv)
    detalle.sort(key=lambda x: -x["km"])

    return {
        "filtros": {"placas": placas_objetivo, "ciudad": ciudad_norm or None, "desde": desde, "hasta": hasta},
        "totales": {
            "vehiculos": len(placas_objetivo),
            "km_recorridos": round(total_km, 2),
            "galones": round(total_gal, 2),
            "combustible": round(total_comb, 2),
            "consumo_promedio": round(total_km / total_gal, 2) if total_gal > 0 else 0,
            "rutas_count": total_rutas,
        },
        "por_vehiculo": detalle,
    }


def _fmt_money(v):
    try: return f"${float(v):,.2f}"
    except Exception: return "-"

def _fmt_date(v):
    if not v: return "-"
    s = str(v)
    if "T" in s: s = s.split("T")[0]
    return s

def _pdf_brand_header(title: str, subtitle: Optional[str] = None, content_width_in: float = 7.2):
    """Encabezado de marca Indurama para los PDF: banda azul (#0033a0) con el logo y el titulo.
    El fondo azul del logo coincide con la banda, integrandose de forma limpia.

    @author Equipo de ingenieria
    @since 2026-10-02
    """
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Image, Table, TableStyle, Paragraph, Spacer

    try:
        logo = Image(LOGO_PATH, width=0.92 * inch, height=0.67 * inch)
    except Exception:
        logo = Paragraph('<b>indurama</b>', ParagraphStyle("lg", textColor=colors.white, fontSize=15))

    tstyle = ParagraphStyle("pdfbh", textColor=colors.white, fontName="Helvetica-Bold", fontSize=16, leading=19)
    sstyle = ParagraphStyle("pdfbhs", textColor=colors.HexColor("#AFC7E8"), fontSize=9, leading=12)
    right = [Paragraph(escape(str(title)), tstyle)]
    if subtitle:
        right.append(Paragraph(escape(str(subtitle)), sstyle))
    logo_w = 1.15 * inch
    total_w = content_width_in * inch
    tbl = Table([[logo, right]], colWidths=[logo_w, total_w - logo_w])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0033A0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
    ]))
    return [tbl, Spacer(1, 14)]



@api.get("/vehicles/{placa}/history/pdf")
async def vehicle_history_pdf(placa: str, user: dict = Depends(get_current_user)):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from io import BytesIO

    hist = await vehicle_history(placa, user)
    v = hist["vehiculo"]
    t = hist["totales"]

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.5*inch, bottomMargin=0.5*inch, leftMargin=0.5*inch, rightMargin=0.5*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="H1red", parent=styles["Heading1"], textColor=colors.HexColor("#0033A0"), spaceAfter=6))
    styles.add(ParagraphStyle(name="H2s", parent=styles["Heading2"], textColor=colors.HexColor("#111827"), spaceBefore=14, spaceAfter=4, fontSize=12))
    styles.add(ParagraphStyle(name="small", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#6B7280")))

    story = []
    story.extend(_pdf_brand_header("Historial de Vehículo", f"Placa: {placa.upper()} · Generado: {datetime.now().strftime('%Y-%m-%d %H:%M')}", 7.5))
    story.append(Spacer(1, 12))

    ficha = [
        ["Marca", str(v.get("Marca","-") or "-"), "Modelo", str(v.get("Modelo","-") or "-")],
        ["Tipo", str(v.get("Tipo","-") or "-"), "Año", str(v.get("Año de fabricacion","-") or "-")],
        ["Color", str(v.get("Color","-") or "-"), "Empresa", str(v.get("Empresa","-") or "-")],
        ["Ciudad", str(v.get("Ubicacion","-") or "-"), "Estado", str(v.get("Estado Vehiculo","-") or "-")],
        ["Usuario Asignado", str(v.get("Usuario asignado","-") or "-"), "Status", str(v.get("Status","-") or "-")],
        ["Km Actual", f"{_num(v.get('Kms Odómetro Actual')):,.0f}", "Estado Mnto", str(v.get("Estado Mantenimiento Preventivo","-") or "-")],
    ]
    tbl = Table(ficha, colWidths=[1.4*inch, 2.1*inch, 1.4*inch, 2.1*inch])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (0,-1), colors.HexColor("#F3F4F6")),
        ("BACKGROUND", (2,0), (2,-1), colors.HexColor("#F3F4F6")),
        ("FONTNAME", (0,0), (0,-1), "Helvetica-Bold"),
        ("FONTNAME", (2,0), (2,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#E5E7EB")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING", (0,0), (-1,-1), 6), ("RIGHTPADDING", (0,0), (-1,-1), 6),
        ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4),
    ]))
    story.append(tbl)

    story.append(Paragraph("Resumen Económico", styles["H2s"]))
    tot = [
        ["Gasto Total", _fmt_money(t["gasto_total"])],
        ["Seguros", _fmt_money(t["seguros"])],
        ["Impuestos", _fmt_money(t["impuestos"])],
        ["Mantenimiento", _fmt_money(t["mantenimiento"])],
        ["Multas", _fmt_money(t["multas"])],
        ["Combustible", _fmt_money(t["combustible"])],
        ["Km recorridos (rutas)", f"{t['km_recorridos']:,.0f} Km"],
        ["Total viajes", str(t["rutas_count"])],
    ]
    tt = Table(tot, colWidths=[3*inch, 2*inch])
    tt.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#0033A0")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("FONTNAME", (0,0), (0,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#E5E7EB")),
        ("ALIGN", (1,0), (1,-1), "RIGHT"),
    ]))
    story.append(tt)

    def _section(title, rows, headers):
        story.append(Paragraph(title, styles["H2s"]))
        if not rows:
            story.append(Paragraph("<i>Sin registros.</i>", styles["Normal"]))
            return
        data = [headers] + rows
        tab = Table(data, repeatRows=1)
        tab.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#111827")),
            ("TEXTCOLOR", (0,0), (-1,0), colors.white),
            ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("GRID", (0,0), (-1,-1), 0.4, colors.HexColor("#E5E7EB")),
            ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#F9FAFB")]),
        ]))
        story.append(tab)

    _section("Seguros", [
        [_fmt_date(s.get("Fecha de inicio")), _fmt_date(s.get("Fecha de Vencimiento")),
         str(s.get("Aseguradora") or "-")[:24], str(s.get("Poliza seguro") or "-")[:18],
         _fmt_money(s.get("Importe Pagado ()") or s.get("Importe Pagado ($)")),
         str(s.get("Estado Poliza") or "-")[:12]]
        for s in hist["seguros"]
    ], ["Inicio", "Vencimiento", "Aseguradora", "Póliza", "Importe", "Estado"])

    _section("Impuestos", [
        [str(i.get("Año Impuesto") or "-"), str(i.get("Tipo Impuesto") or "-")[:18],
         _fmt_money(i.get("Impuesto ($)")), _fmt_date(i.get("Fecha de pago")),
         str(i.get("Ciudad") or "-")[:14], str(i.get("Responsable") or "-")[:18]]
        for i in hist["impuestos"]
    ], ["Año", "Tipo", "Impuesto", "F. Pago", "Ciudad", "Responsable"])

    _section("Mantenimiento", [
        [str(m.get("Nro") or "-"), _fmt_date(m.get("Fecha Entrada")), _fmt_date(m.get("Fecha Salida")),
         str(m.get("Taller") or "-")[:20], str(m.get("Tipo") or "-")[:12],
         str(m.get("Paquete de Mantenimiento") or "-")[:22],
         _fmt_money(m.get("Costo Total ($)"))]
        for m in hist["mantenimiento"]
    ], ["Nro", "Entrada", "Salida", "Taller", "Tipo", "Paquete", "Costo"])

    _section("Multas", [
        [_fmt_date(m.get("Fecha")), str(m.get("Conductor") or "-")[:20],
         str(m.get("Infracción") or "-")[:26],
         _fmt_money(m.get("Importe multa ($)")), _fmt_money(m.get("Importe pagado ($)")),
         str(m.get("Estado Pago") or "-")[:10]]
        for m in hist["multas"]
    ], ["Fecha", "Conductor", "Infracción", "Multa", "Pagado", "Estado"])

    rutas_rows = []
    for r in hist["rutas"][:60]:
        km = _num(r.get("Kms Final (Odómetro)")) - _num(r.get("Kms Inicial (Odómetro)"))
        rutas_rows.append([
            _fmt_date(r.get("Fecha de Salida")),
            _fmt_date(r.get("Fecha de Llegada")),
            str(r.get("Origen") or r.get("Ciudad") or "-")[:14],
            str(r.get("Destino") or r.get("Ruta") or "-")[:14],
            f"{max(km, 0):,.0f}",
            _fmt_money(r.get("Total Combustible ($)")),
            _fmt_money(r.get("Gasto Total ($)")),
        ])
    _section(f"Rutas (mostrando {min(60, len(hist['rutas']))} de {len(hist['rutas'])})", rutas_rows,
             ["Salida", "Llegada", "Origen", "Destino", "Km", "Combustible", "Gasto Total"])

    doc.build(story)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="historial_{placa.upper()}.pdf"'},
    )

@api.post("/alerts/send-mnto-emails")
async def send_mnto_emails(user: dict = Depends(require_admin)):
    flota = await db.flota.find({}, {"_id": 0}).to_list(5000)
    users_list = await db.users.find({}, {"_id": 0}).to_list(2000)
    users_by_username = {u.get("username", "").lower(): u for u in users_list}

    sent, skipped = [], []
    for f in flota:
        estado = str(f.get("Estado Mantenimiento Preventivo") or "").lower()
        falta = _num(f.get("Falta para el próximo Mnnto Prev. (Km)"))
        if not (estado == "ingresar a taller" or falta < 0):
            continue
        placa = f.get("Placa Vehiculo") or "—"
        asignado_raw = f.get("Usuario asignado") or ""
        asignado = str(asignado_raw).strip().lower()
        u = users_by_username.get(asignado)
        email = (u.get("email") if u else None) or None
        if not email:
            skipped.append({"placa": placa, "razon": f"Sin email para usuario '{asignado_raw or '—'}'"})
            continue
        km_atraso = abs(int(falta)) if falta < 0 else 0
        marca_modelo = f"{f.get('Marca','')} {f.get('Modelo','')}".strip()
        subject = f"Mantenimiento vencido — Vehículo {placa}"
        html = (
            '<table role="presentation" width="100%" style="max-width:560px;margin:0 auto;'
            'font-family:Arial,sans-serif;background:#ffffff">'
            '<tr><td style="padding:24px;border-bottom:3px solid #0033A0">'
            f'<h2 style="margin:0;color:#111827;font-size:20px">Aviso de Mantenimiento Vencido</h2>'
            f'<p style="margin:4px 0 0;color:#6B7280;font-size:12px">Enviado por {escape(EMAIL_FROM_NAME)}</p>'
            '</td></tr>'
            '<tr><td style="padding:20px 24px;color:#111827;font-size:14px;line-height:1.5">'
            f'<p>Hola <strong>{escape(str(u.get("name","Responsable")))}</strong>,</p>'
            f'<p>El vehículo asignado presenta mantenimiento preventivo <strong>vencido</strong>:</p>'
            '<table style="width:100%;border-collapse:collapse;margin:12px 0;font-size:13px">'
            f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold;width:35%">Placa</td>'
            f'<td style="padding:8px;background:#FEF2F2;font-family:monospace">{escape(str(placa))}</td></tr>'
            f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Vehículo</td>'
            f'<td style="padding:8px">{escape(marca_modelo)}</td></tr>'
            f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Km de atraso</td>'
            f'<td style="padding:8px;font-family:monospace;color:#0033A0"><strong>{km_atraso:,} Km</strong></td></tr>'
            f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Odómetro actual</td>'
            f'<td style="padding:8px;font-family:monospace">{_num(f.get("Kms Odómetro Actual")):,.0f} Km</td></tr>'
            '</table>'
            '<p>Por favor coordina el ingreso a taller lo antes posible.</p>'
            '</td></tr>'
            '<tr><td style="padding:16px 24px;background:#F9FAFB;color:#6B7280;font-size:11px;border-top:1px solid #E5E7EB">'
            f'Este mensaje fue generado automáticamente por {escape(EMAIL_FROM_NAME)}. Nunca pedimos '
            'contraseñas ni datos de tarjeta por correo.'
            '</td></tr></table>'
        )
        try:
            eid = await _send_email(to=email, subject=subject, html=html)
            sent.append({"placa": placa, "email": email, "usuario": u.get("name"), "email_id": eid})
        except HTTPException as e:
            skipped.append({"placa": placa, "razon": f"Error: {e.detail}"})

    return {"total_enviados": len(sent), "total_omitidos": len(skipped), "enviados": sent, "omitidos": skipped}

async def _notify_multa_sin_pago(multa: dict) -> Optional[str]:
    """Send email to the vehicle's assigned user when a fine is created without payment date."""
    placa = multa.get("Placa Vehículo") or multa.get("Placa Vehiculo")
    if not placa:
        return None
    veh = await db.flota.find_one({"Placa Vehiculo": placa}, {"_id": 0})
    if not veh:
        return None
    asignado_raw = veh.get("Usuario asignado") or ""
    asignado = str(asignado_raw).strip().lower()
    u = await db.users.find_one({"username": asignado}, {"_id": 0}) if asignado else None
    email = (u.get("email") if u else None) or None
    if not email:
        logging.info(f"Multa {placa}: sin email para usuario '{asignado_raw or '—'}'")
        return None

    conductor = escape(str(multa.get("Conductor") or "—"))
    infraccion = escape(str(multa.get("Infracción") or "—"))
    fecha_multa = escape(str(multa.get("Fecha") or "—")[:10])
    importe = _num(multa.get("Importe multa ($)"))
    debe = _num(multa.get("Debe ($)"))
    marca_modelo = escape(f"{veh.get('Marca','')} {veh.get('Modelo','')}".strip())
    subject = f"Multa pendiente de pago — Vehículo {placa}"
    html = (
        '<table role="presentation" width="100%" style="max-width:560px;margin:0 auto;'
        'font-family:Arial,sans-serif;background:#ffffff">'
        '<tr><td style="padding:24px;border-bottom:3px solid #F59E0B">'
        f'<h2 style="margin:0;color:#111827;font-size:20px">Multa registrada sin fecha de pago</h2>'
        f'<p style="margin:4px 0 0;color:#6B7280;font-size:12px">Enviado por {escape(EMAIL_FROM_NAME)}</p>'
        '</td></tr>'
        '<tr><td style="padding:20px 24px;color:#111827;font-size:14px;line-height:1.5">'
        f'<p>Hola <strong>{escape(str(u.get("name","Responsable")))}</strong>,</p>'
        f'<p>Se registró una nueva multa asociada al vehículo bajo tu cargo y aún <strong>no tiene fecha de pago</strong>:</p>'
        '<table style="width:100%;border-collapse:collapse;margin:12px 0;font-size:13px">'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold;width:35%">Placa</td>'
        f'<td style="padding:8px;background:#FEF3C7;font-family:monospace">{escape(str(placa))}</td></tr>'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Vehículo</td>'
        f'<td style="padding:8px">{marca_modelo}</td></tr>'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Conductor</td>'
        f'<td style="padding:8px">{conductor}</td></tr>'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Fecha de la multa</td>'
        f'<td style="padding:8px">{fecha_multa}</td></tr>'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Infracción</td>'
        f'<td style="padding:8px">{infraccion}</td></tr>'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Importe</td>'
        f'<td style="padding:8px;font-family:monospace"><strong>${importe:,.2f}</strong></td></tr>'
        f'<tr><td style="padding:8px;background:#F3F4F6;font-weight:bold">Saldo por pagar</td>'
        f'<td style="padding:8px;font-family:monospace;color:#0033A0"><strong>${debe:,.2f}</strong></td></tr>'
        '</table>'
        '<p>Por favor coordina el pago y registra la fecha en el sistema.</p>'
        '</td></tr>'
        '<tr><td style="padding:16px 24px;background:#F9FAFB;color:#6B7280;font-size:11px;border-top:1px solid #E5E7EB">'
        f'Este mensaje fue generado automáticamente por {escape(EMAIL_FROM_NAME)}. Nunca pedimos '
        'contraseñas ni datos de tarjeta por correo.'
        '</td></tr></table>'
    )
    return await _send_email(to=email, subject=subject, html=html)


async def seed_admin_and_data():
    # Admin user
    admin_username = os.environ.get("ADMIN_USERNAME", "aeortega").lower()
    admin_email = os.environ.get("ADMIN_EMAIL", "aeortega@indurama.com")
    admin_password = os.environ.get("ADMIN_PASSWORD", "admin123")
    admin_name = os.environ.get("ADMIN_NAME", "Alejandro Ortega")

    existing = await db.users.find_one({"username": admin_username})
    if not existing:
        await db.users.insert_one({
            "id": str(uuid.uuid4()),
            "username": admin_username,
            "name": admin_name,
            "email": admin_email,
            "role": "admin",
            "password_hash": hash_password(admin_password),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    else:
        # Ensure password matches env for reproducibility
        if not verify_password(admin_password, existing.get("password_hash", "")):
            await db.users.update_one({"id": existing["id"]}, {"$set": {"password_hash": hash_password(admin_password)}})

    # Sample regular user
    if not await db.users.find_one({"username": "operador"}):
        await db.users.insert_one({
            "id": str(uuid.uuid4()),
            "username": "operador",
            "name": "Operador Demo",
            "email": None,
            "role": "user",
            "password_hash": hash_password("operador123"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

    # Seed module data from JSON if collections empty
    seed_file = ROOT_DIR / "seed_data.json"
    if seed_file.exists():
        with open(seed_file, encoding="utf-8") as f:
            data = json.load(f)
        mapping = {
            "Flota": "flota", "Seguros": "seguros", "Impuestos": "impuestos",
            "Talleres": "talleres", "Conductores": "conductores",
            "Multas": "multas", "Mantenimiento": "mantenimiento",
            "Rutas": "rutas",
        }
        for sheet, col in mapping.items():
            existing_count = await db[col].count_documents({})
            if existing_count == 0 and sheet in data:
                docs = []
                for rec in data[sheet]:
                    docs.append({"id": str(uuid.uuid4()), **rec})
                if docs:
                    await db[col].insert_many(docs)

    # Indexes
    await db.users.create_index("username", unique=True)
    await db.users.create_index("id", unique=True)

@app.on_event("startup")
async def _startup():
    await seed_admin_and_data()
    await _seed_warehouses()
    await _central_warehouse()
    try:  # una herramienta solo puede tener una ubicación vigente (evita asignaciones duplicadas)
        await db.tool_assignments.create_index(
            "tool_id", name="uniq_tool_vigente", unique=True, partialFilterExpression={"estado": "Vigente"})
    except Exception:
        logging.exception("No se pudo crear el índice único de asignaciones vigentes")
    await _seed_expenses_module()
    await _migrate_unify_tecnicos()

@app.on_event("shutdown")
async def _shutdown():
    client.close()


# ---- Tools module ----
class ToolIn(BaseModel):
    marca: str
    imagen_data: Optional[str] = None
    tiene_vencimiento: bool = False
    fecha_vencimiento: Optional[str] = None
    metrologia: bool = False
    modelo: Optional[str] = None
    serie: Optional[str] = None
    descripcion: Optional[str] = None
    fecha_compra: Optional[str] = None
    valor: Optional[float] = 0

class ToolUpdate(BaseModel):
    marca: Optional[str] = None
    imagen_data: Optional[str] = None
    tiene_vencimiento: Optional[bool] = None
    fecha_vencimiento: Optional[str] = None
    metrologia: Optional[bool] = None
    modelo: Optional[str] = None
    serie: Optional[str] = None
    descripcion: Optional[str] = None
    fecha_compra: Optional[str] = None
    valor: Optional[float] = None
    estado: Optional[str] = None  # Activa | Inactiva

class TechIn(BaseModel):
    nombre: str
    apellido: str
    codigo: str
    ciudad: Optional[str] = None
    email: Optional[str] = None
    cedula: Optional[str] = None

class TechUpdate(BaseModel):
    nombre: Optional[str] = None
    apellido: Optional[str] = None
    codigo: Optional[str] = None
    ciudad: Optional[str] = None
    email: Optional[str] = None
    cedula: Optional[str] = None

class AssignmentIn(BaseModel):
    tool_id: str
    technician_id: str

class AssignmentBatchIn(BaseModel):
    technician_id: Optional[str] = None
    warehouse_id: Optional[str] = None
    tool_ids: List[str]
    destination_type: str = "technician"  # "technician" | "warehouse"
    source_warehouse_id: Optional[str] = None  # bodega de origen (obligatoria para técnico)


class ReturnBatchIn(BaseModel):
    technician_id: str
    assignment_ids: List[str]  # ids of tool_assignments (Vigente) to return


class TransferIn(BaseModel):
    from_warehouse_id: str
    to_warehouse_id: str
    tool_ids: List[str]
    notas: Optional[str] = None


class WarehouseIn(BaseModel):
    nombre: str
    ciudad: str
    email: Optional[str] = None


class BulkDeactivateIn(BaseModel):
    tool_ids: List[str]
    action: str = "deactivate"  # "deactivate" | "reactivate"

async def _next_tool_code() -> str:
    docs = await db.tools.find({}, {"_id": 0, "tool_id": 1}).to_list(20000)
    max_n = 0
    for d in docs:
        code = str(d.get("tool_id") or "")
        if code.startswith("TL-"):
            try:
                n = int(code[3:])
                if n > max_n: max_n = n
            except Exception:
                pass
    return f"TL-{max_n + 1:04d}"

@api.get("/tools/tools")
async def list_tools(user: dict = Depends(get_current_user)):
    docs = await db.tools.find({}, {"_id": 0}).to_list(5000)
    return docs

TOOL_TEMPLATE_HEADERS = ["marca", "modelo", "serie", "descripcion", "fecha_compra", "valor"]


@api.get("/tools/tools/template")
async def tools_template(user: dict = Depends(require_admin)):
    """Plantilla Excel para carga masiva de herramientas. Solo administradores."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from io import BytesIO
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Plantilla"
    ws.append(TOOL_TEMPLATE_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0033A0")
    for i, h in enumerate(TOOL_TEMPLATE_HEADERS, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(16, len(h) + 6)
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="plantilla_herramientas.xlsx"'},
    )


@api.post("/tools/tools/bulk-import")
async def tools_bulk_import(file: UploadFile = File(...), user: dict = Depends(require_admin)):
    await _require_resource_edit("her_inventario", user)
    """Carga masiva de herramientas desde Excel. Solo administradores."""
    import openpyxl
    from io import BytesIO
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Archivo Excel inválido (.xlsx)")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise HTTPException(status_code=400, detail="El archivo está vacío")
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    inserted = 0
    errors = []
    docs = []
    # numeración secuencial a partir del último código
    base_docs = await db.tools.find({}, {"_id": 0, "tool_id": 1}).to_list(20000)
    max_n = 0
    for d in base_docs:
        code = str(d.get("tool_id") or "")
        if code.startswith("TL-"):
            try:
                n = int(code[3:])
                if n > max_n:
                    max_n = n
            except Exception:
                pass
    for idx, row in enumerate(rows[1:], start=2):
        if row is None or all(c is None or str(c).strip() == "" for c in row):
            continue
        rec = {headers[i]: row[i] for i in range(min(len(headers), len(row))) if headers[i]}
        marca = str(rec.get("marca") or "").strip()
        if not marca:
            errors.append(f"Fila {idx}: falta 'marca'")
            continue
        valor = rec.get("valor")
        try:
            valor = float(valor) if valor not in (None, "") else 0.0
        except Exception:
            valor = 0.0
        max_n += 1
        docs.append({
            "id": str(uuid.uuid4()),
            "tool_id": f"TL-{max_n:04d}",
            "marca": marca,
            "modelo": (str(rec.get("modelo")).strip() if rec.get("modelo") else None),
            "serie": (str(rec.get("serie")).strip() if rec.get("serie") else None),
            "descripcion": (str(rec.get("descripcion")).strip() if rec.get("descripcion") else None),
            "fecha_compra": (str(rec.get("fecha_compra")).strip() if rec.get("fecha_compra") else None),
            "valor": valor,
            "estado": "Activa",
            "_created_by": user["username"],
            "_created_at": datetime.now(timezone.utc).isoformat(),
        })
    if docs:
        try:
            await db.tools.insert_many(docs)
            inserted = len(docs)
            await _place_in_central([d["id"] for d in docs], user)
        except Exception as e:
            errors.append(str(e))
    return {"inserted": inserted, "errors": errors, "total_filas": len(rows) - 1, "bodega": CENTRAL_WAREHOUSE_NAME}



def _validate_tool_image(value: Optional[str], required: bool = False) -> Optional[str]:
    """Imagen de referencia JPEG/PNG/WEBP (data URI), tamaño acotado para MongoDB."""
    import base64
    import binascii
    if not value:
        if required:
            raise HTTPException(status_code=422, detail="Adjunta una fotografía de la herramienta")
        return None
    match = re.fullmatch(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})", value)
    if not match or len(value) > 380000:
        raise HTTPException(status_code=422, detail="Imagen inválida o demasiado grande (máximo 280 KB)")
    try:
        raw = base64.b64decode(match.group(2), validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(status_code=422, detail="Imagen codificada incorrectamente")
    if len(raw) > 280000 or len(raw) < 20:
        raise HTTPException(status_code=422, detail="Imagen fuera del tamaño permitido")
    kind = match.group(1)
    correct = ((kind == "jpeg" and raw.startswith(bytes.fromhex("ffd8ff"))) or
               (kind == "png" and raw.startswith(bytes.fromhex("89504e470d0a1a0a"))) or
               (kind == "webp" and raw[0:4] == b"RIFF" and raw[8:12] == b"WEBP"))
    if not correct:
        raise HTTPException(status_code=422, detail="El contenido no corresponde al formato de la imagen")
    return value


def _tool_due_date(value, label="fecha de vencimiento"):
    from datetime import date
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail=f"Formato inválido para {label}; usa AAAA-MM-DD")


def _metrology_status(tool, today=None):
    from datetime import date
    today = today or datetime.now(timezone(timedelta(hours=-5))).date()
    when = _tool_due_date(tool.get("metrologia_proxima_calibracion"), "próxima calibración")
    if not when:
        return "Sin configurar"
    days = (when - today).days
    return "Atrasado" if days < 0 else ("Cercano" if days <= 5 else "OK")


def _metrology_next_date(calibrated, frequency):
    import calendar
    months = {"Mensual": 1, "Semestral": 6, "Anual": 12}
    if frequency not in months:
        raise HTTPException(status_code=422, detail="Frecuencia inválida")
    month_index = (calibrated.year * 12 + calibrated.month - 1) + months[frequency]
    year, month = divmod(month_index, 12)
    return calibrated.replace(year=year, month=month + 1,
                              day=min(calibrated.day, calendar.monthrange(year, month + 1)[1]))


@api.post("/tools/tools")
async def create_tool(payload: ToolIn, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_inventario", user)
    image = _validate_tool_image(payload.imagen_data, required=True)
    if payload.tiene_vencimiento and not payload.fecha_vencimiento:
        raise HTTPException(422, "Debe ingresar la fecha de vencimiento")
    if payload.fecha_vencimiento:
        _tool_due_date(payload.fecha_vencimiento)
    doc = {
        "id": str(uuid.uuid4()),
        "tool_id": await _next_tool_code(),
        "marca": payload.marca.strip(),
        "imagen_data": image,
        "tiene_vencimiento": payload.tiene_vencimiento,
        "fecha_vencimiento": payload.fecha_vencimiento if payload.tiene_vencimiento else None,
        "metrologia": payload.metrologia,
        "metrologia_frecuencia": None,
        "metrologia_proxima_calibracion": None,
        "metrologia_historial": [],
        "modelo": (payload.modelo or "").strip() or None,
        "serie": (payload.serie or "").strip() or None,
        "descripcion": (payload.descripcion or "").strip() or None,
        "fecha_compra": payload.fecha_compra,
        "valor": float(payload.valor or 0),
        "estado": "Activa",
        "_created_by": user["username"],
        "_created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.tools.insert_one(doc)
    doc.pop("_id", None)
    central = await _place_in_central([doc["id"]], user)
    doc["bodega"] = central.get("nombre")
    return doc

@api.patch("/tools/tools/{tool_id}")
async def update_tool(tool_id: str, payload: ToolUpdate, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_inventario", user)
    update = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k in ("modelo","serie","descripcion","fecha_compra")}
    if "imagen_data" in update:
        update["imagen_data"] = _validate_tool_image(update["imagen_data"], required=True)
    current = await db.tools.find_one({"id": tool_id}, {"_id": 0})
    if not current:
        raise HTTPException(404, "Herramienta no encontrada")
    if update.get("tiene_vencimiento", current.get("tiene_vencimiento", False)):
        expiry = update.get("fecha_vencimiento", current.get("fecha_vencimiento"))
        if not expiry:
            raise HTTPException(422, "Debe ingresar la fecha de vencimiento")
        _tool_due_date(expiry)
    elif "tiene_vencimiento" in update:
        update["fecha_vencimiento"] = None
    elif update.get("fecha_vencimiento"):
        _tool_due_date(update["fecha_vencimiento"])
    if "estado" in update and update["estado"] not in ("Activa", "Inactiva"):
        raise HTTPException(status_code=400, detail="Estado inválido")
    if not update:
        raise HTTPException(status_code=400, detail="Sin cambios")
    prev = await db.tools.find_one({"id": tool_id}, {"_id": 0, "estado": 1})
    res = await db.tools.update_one({"id": tool_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Herramienta no encontrada")
    if update.get("estado") == "Activa" and (prev or {}).get("estado") == "Inactiva":
        await _reactivate_to_central([tool_id], user)
    # If deactivated, auto-close any active assignments
    if update.get("estado") == "Inactiva":
        today = datetime.now(timezone.utc).date().isoformat()
        await db.tool_assignments.update_many(
            {"tool_id": tool_id, "estado": "Vigente"},
            {"$set": {"estado": "Devuelta", "fecha_devolucion": today}},
        )
    return {"ok": True}

class MetrologyConfigIn(BaseModel):
    frecuencia: str
    proxima_calibracion: str


class MetrologyCalibrationIn(BaseModel):
    fecha_calibracion: str
    certificado_url: str


@api.get("/tools/metrologia")
async def list_metrology_tools(user: dict = Depends(get_current_user)):
    docs = await db.tools.find({"metrologia": True}, {"_id": 0, "imagen_data": 0}).to_list(5000)
    return [{**d, "metrologia_estado": _metrology_status(d)} for d in docs]


@api.put("/tools/metrologia/{tool_id}/config")
async def configure_metrology(tool_id: str, payload: MetrologyConfigIn,
                              user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_metrologia", user)
    if payload.frecuencia not in ("Mensual", "Semestral", "Anual"):
        raise HTTPException(422, "Frecuencia debe ser Mensual, Semestral o Anual")
    when = _tool_due_date(payload.proxima_calibracion, "próxima calibración")
    if not when:
        raise HTTPException(422, "Ingrese una fecha de próxima calibración")
    tool = await db.tools.find_one({"id": tool_id, "metrologia": True}, {"_id": 0})
    if not tool:
        raise HTTPException(404, "Herramienta de metrología no encontrada")
    # No reemplazar silenciosamente una fecha vencida: exigir certificado e historial.
    if tool.get("metrologia_proxima_calibracion") and _metrology_status(tool) == "Atrasado":
        raise HTTPException(409, "Calibración atrasada: registre fecha y certificado para renovar")
    if tool.get("metrologia_historial"):
        raise HTTPException(409, "La próxima calibración se renueva únicamente registrando una calibración")
    await db.tools.update_one({"id": tool_id}, {"$set": {
        "metrologia_frecuencia": payload.frecuencia,
        "metrologia_proxima_calibracion": when.isoformat(),
    }})
    return {"ok": True, "metrologia_estado": _metrology_status({"metrologia_proxima_calibracion": when.isoformat()})}


@api.post("/tools/metrologia/{tool_id}/calibraciones")
async def register_metrology_calibration(tool_id: str, payload: MetrologyCalibrationIn,
                                         user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_metrologia", user)
    from urllib.parse import urlparse
    url = payload.certificado_url.strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or len(url) > 2000:
        raise HTTPException(422, "El certificado debe ser un enlace HTTPS válido")
    calibrated = _tool_due_date(payload.fecha_calibracion, "fecha de calibración")
    if not calibrated:
        raise HTTPException(422, "Ingrese la fecha de calibración")
    today = datetime.now(timezone(timedelta(hours=-5))).date()
    if calibrated > today:
        raise HTTPException(422, "La calibración no puede tener una fecha futura")
    tool = await db.tools.find_one({"id": tool_id, "metrologia": True}, {"_id": 0})
    if not tool:
        raise HTTPException(404, "Herramienta de metrología no encontrada")
    frequency = tool.get("metrologia_frecuencia")
    if frequency not in ("Mensual", "Semestral", "Anual"):
        raise HTTPException(422, "Configure primero la frecuencia de metrología")
    history = tool.get("metrologia_historial") or []
    if history and calibrated.isoformat() <= history[-1].get("fecha_calibracion", ""):
        raise HTTPException(422, "La fecha debe ser posterior a la última calibración registrada")
    next_date = _metrology_next_date(calibrated, frequency)
    if next_date <= today:
        raise HTTPException(422, "La calibración registrada ya se encuentra vencida; revise la fecha")
    record = {
        "id": str(uuid.uuid4()), "fecha_calibracion": calibrated.isoformat(),
        "certificado_url": url, "frecuencia": frequency,
        "proxima_calibracion": next_date.isoformat(),
        "registrado_por": user.get("username"),
        "registrado_el": datetime.now(timezone.utc).isoformat(),
    }
    # Una sola actualización atómica mantiene el historial junto con la fecha vigente.
    await db.tools.update_one({"id": tool_id, "metrologia": True}, {
        "$push": {"metrologia_historial": record},
        "$set": {"metrologia_proxima_calibracion": next_date.isoformat()},
    })
    return {"ok": True, "registro": record, "metrologia_estado": _metrology_status({"metrologia_proxima_calibracion": next_date.isoformat()})}


async def _tool_responsible_city(tool_id: str, techs: dict, warehouses: dict):
    active = await db.tool_assignments.find({"tool_id": tool_id, "estado": "Vigente"},
                                            {"_id": 0}).to_list(20)
    for assignment in active:
        technician_id = assignment.get("technician_id")
        if technician_id and assignment.get("destination_type") != "warehouse":
            return (techs.get(technician_id) or {}).get("ciudad")
    for assignment in active:
        if assignment.get("warehouse_id"):
            return (warehouses.get(assignment["warehouse_id"]) or {}).get("ciudad")
    return None


async def _process_tool_expirations():
    """Ejecutar diariamente: aviso interno 5..0; correo solo a partir del día siguiente."""
    from datetime import date
    today = datetime.now(timezone(timedelta(hours=-5))).date()
    tools = await db.tools.find({"tiene_vencimiento": True}, {"_id": 0, "imagen_data": 0}).to_list(5000)
    users = await db.users.find({"role": {"$in": ["lider", "bodeguero"]}},
                                {"_id": 0}).to_list(5000)
    technicians = {t["id"]: t for t in await db.tool_technicians.find({}, {"_id": 0}).to_list(5000)}
    warehouses = {w["id"]: w for w in await db.tool_warehouses.find({}, {"_id": 0}).to_list(500)}
    result = {"internas": 0, "correos": 0, "fallidos": 0}
    for tool in tools:
        due = _tool_due_date(tool.get("fecha_vencimiento"))
        if not due:
            continue
        days = (due - today).days
        if days > 5:
            continue
        city = await _tool_responsible_city(tool["id"], technicians, warehouses)
        if not city:
            continue
        recipients = [u for u in users if _norm(u.get("ciudad")) == _norm(city)]
        for recipient in recipients:
            uid = recipient.get("id")
            if not uid:
                continue
            event = f"{tool['id']}:{due.isoformat()}:{uid}"
            if 0 <= days <= 5:
                key = f"tool:pre:{event}"
                existing = await db.tool_notifications.find_one({"_id": key})
                if not existing:
                    await db.tool_notifications.update_one({"_id": key}, {"$setOnInsert": {
                        "user_id": uid, "tool_id": tool["id"], "tool_code": tool.get("tool_id"),
                        "ciudad": city, "tipo": "Vencimiento próximo",
                        "mensaje": f"La herramienta {tool.get('tool_id')} vence el {due.isoformat()}.",
                        "fecha_vencimiento": due.isoformat(), "leida": False,
                        "creada": datetime.now(timezone.utc).isoformat(),
                    }}, upsert=True)
                    result["internas"] += 1
            elif days < 0 and recipient.get("email"):
                key = f"tool:expired-email:{event}"
                existing = await db.tool_expiry_emails.find_one({"_id": key})
                if existing and existing.get("estado") == "enviado":
                    continue
                try:
                    await _send_email(
                        to=recipient["email"],
                        subject=f"Herramienta vencida: {tool.get('tool_id')}",
                        html=(f"<p>La herramienta <b>{escape(str(tool.get('tool_id') or ''))}</b> "
                              f"asignada a la ciudad <b>{escape(str(city))}</b> "
                              f"venció el <b>{due.isoformat()}</b>.</p>"
                              f"<p>Revise el inventario en el módulo de Herramientas.</p>"),
                    )
                    await db.tool_expiry_emails.update_one({"_id": key}, {"$set": {
                        "estado": "enviado", "enviado": datetime.now(timezone.utc).isoformat(),
                    }}, upsert=True)
                    result["correos"] += 1
                except Exception:
                    logging.exception("No se pudo notificar vencimiento de herramienta %s", tool.get("tool_id"))
                    result["fallidos"] += 1
    return result


@api.post("/cron/herramientas-vencimiento")
async def cron_tools_expiration(background_tasks: BackgroundTasks,
                                authorization: Optional[str] = Header(None)):
    import hmac
    token = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else ""
    if not WEBHOOK_CRON_SECRET or not hmac.compare_digest(token, WEBHOOK_CRON_SECRET):
        raise HTTPException(status_code=401, detail="No autorizado")
    background_tasks.add_task(_process_tool_expirations)
    return {"queued": True}


@api.get("/tools/notificaciones")
async def list_tool_notifications(user: dict = Depends(get_current_user)):
    records = await db.tool_notifications.find({"user_id": user["id"]}, {"_id": 1, "user_id": 1,
        "tool_code": 1, "ciudad": 1, "tipo": 1, "mensaje": 1, "fecha_vencimiento": 1,
        "leida": 1, "creada": 1}).to_list(500)
    return sorted(records, key=lambda r: r.get("creada", ""), reverse=True)


@api.patch("/tools/notificaciones/{notification_id}/leer")
async def mark_tool_notification_read(notification_id: str, user: dict = Depends(get_current_user)):
    result = await db.tool_notifications.update_one({"_id": notification_id, "user_id": user["id"]},
                                                    {"$set": {"leida": True}})
    if not result.matched_count:
        raise HTTPException(404, "Notificación no encontrada")
    return {"ok": True}


@api.get("/tools/technicians")
async def list_techs(user: dict = Depends(get_current_user)):
    docs = await db.tool_technicians.find({}, {"_id": 0}).to_list(5000)
    return docs

@api.post("/tools/technicians")
async def create_tech(payload: TechIn, user: dict = Depends(get_current_user)):
    exists = await db.tool_technicians.find_one({"codigo": payload.codigo.strip()})
    if exists:
        raise HTTPException(status_code=400, detail="Código de técnico ya existe")
    doc = {
        "id": str(uuid.uuid4()),
        "nombre": payload.nombre.strip(),
        "apellido": payload.apellido.strip(),
        "codigo": payload.codigo.strip(),
        "ciudad": (payload.ciudad or "").strip() or None,
        "email": (payload.email or "").strip() or None,
        "cedula": (payload.cedula or "").strip() or None,
        "_created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.tool_technicians.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.patch("/tools/technicians/{tech_id}")
async def update_tech(tech_id: str, payload: TechUpdate, user: dict = Depends(get_current_user)):
    update = {k: v for k, v in payload.model_dump(exclude_unset=True).items()}
    if not update:
        raise HTTPException(status_code=400, detail="Sin cambios")
    res = await db.tool_technicians.update_one({"id": tech_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    return {"ok": True}

async def _enrich_assignments(assignments: list) -> list:
    tools_map = {t["id"]: t for t in await db.tools.find({}, {"_id": 0}).to_list(5000)}
    techs_map = {t["id"]: t for t in await db.tool_technicians.find({}, {"_id": 0}).to_list(5000)}
    wh_map = {w["id"]: w for w in await db.tool_warehouses.find({}, {"_id": 0}).to_list(500)}
    out = []
    for a in assignments:
        t = tools_map.get(a.get("tool_id"), {})
        tech = techs_map.get(a.get("technician_id"), {}) if a.get("technician_id") else {}
        wh = wh_map.get(a.get("warehouse_id"), {}) if a.get("warehouse_id") else {}
        ciudad = tech.get("ciudad") or wh.get("ciudad")
        out.append({
            **a,
            "tool_code": t.get("tool_id"),
            "tool_marca": t.get("marca"),
            "tool_modelo": t.get("modelo"),
            "tool_serie": t.get("serie"),
            "tool_valor": t.get("valor"),
            "technician_codigo": tech.get("codigo"),
            "technician_nombre": tech.get("nombre"),
            "technician_apellido": tech.get("apellido"),
            "warehouse_nombre": wh.get("nombre"),
            "warehouse_ciudad": wh.get("ciudad"),
            "ciudad": ciudad,
        })
    return out

@api.post("/tools/assignments")
async def create_assignment(payload: AssignmentIn, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_asignaciones", user)
    tool = await db.tools.find_one({"id": payload.tool_id}, {"_id": 0})
    if not tool:
        raise HTTPException(status_code=404, detail="Herramienta no encontrada")
    if tool.get("estado") != "Activa":
        raise HTTPException(status_code=400, detail="La herramienta está inactiva y no puede asignarse")
    tech = await db.tool_technicians.find_one({"id": payload.technician_id}, {"_id": 0})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    # Ensure the tool is not already assigned
    active = await db.tool_assignments.find_one({"tool_id": payload.tool_id, "estado": "Vigente"})
    if active:
        raise HTTPException(status_code=400, detail="La herramienta ya está asignada actualmente")
    doc = {
        "id": str(uuid.uuid4()),
        "tool_id": payload.tool_id,
        "technician_id": payload.technician_id,
        "fecha_asignacion": datetime.now(timezone.utc).date().isoformat(),
        "fecha_devolucion": None,
        "estado": "Vigente",
        "_created_by": user["username"],
    }
    await db.tool_assignments.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.patch("/tools/assignments/{assignment_id}/return")
async def return_assignment(assignment_id: str, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_devoluciones", user)
    today = datetime.now(timezone.utc).date().isoformat()
    a = await db.tool_assignments.find_one_and_update(
        {"id": assignment_id, "estado": "Vigente"},
        {"$set": {"estado": "Devuelta", "fecha_devolucion": today, "_returned_by": user["username"]}},
        projection={"_id": 0},
    )
    if not a:
        raise HTTPException(status_code=404, detail="Asignación vigente no encontrada")
    if a.get("source_warehouse_id") and a.get("technician_id"):
        # la herramienta vuelve a estar disponible en su bodega de origen
        await db.tool_assignments.insert_one({
            "id": str(uuid.uuid4()), "tool_id": a["tool_id"], "technician_id": None,
            "warehouse_id": a["source_warehouse_id"], "destination_type": "warehouse", "batch_id": None,
            "fecha_asignacion": today, "fecha_devolucion": None, "estado": "Vigente",
            "_created_by": user["username"], "source": "return",
        })
    return {"ok": True}

def _build_assignment_pdf(recipient: dict, tools_list: list, batch_id: str, creator_name: str, kind: str = "technician", title: Optional[str] = None,
                          codigo: Optional[str] = None, extra_rows: Optional[list] = None, fecha_hora: Optional[str] = None) -> bytes:
    """kind: 'technician' | 'warehouse' | 'return' | 'transfer'"""
    from reportlab.lib.pagesizes import letter
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from io import BytesIO

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.5*inch, bottomMargin=0.5*inch, leftMargin=0.6*inch, rightMargin=0.6*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Hred", parent=styles["Heading1"], textColor=colors.HexColor("#0033A0"), spaceAfter=4))
    styles.add(ParagraphStyle(name="Small", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#6B7280")))
    styles.add(ParagraphStyle(name="H2s", parent=styles["Heading2"], textColor=colors.HexColor("#111827"), spaceBefore=14, spaceAfter=4, fontSize=12))

    if not title:
        titles = {
            "technician": "Acta de Entrega de Herramientas — Técnico",
            "warehouse": "Acta de Entrega a Bodega",
            "return": "Acta de Devolución de Herramientas",
            "transfer": "Acta de Traspaso entre Bodegas",
        }
        title = titles.get(kind, "Acta de Herramientas")

    story = []
    story.append(Paragraph(escape(str(title)), styles["Hred"]))
    ref = escape(codigo) if codigo else batch_id[:8]
    story.append(Paragraph(f"{'Código' if codigo else 'Batch'}: <b>{ref}</b> · Fecha: {escape(str(fecha_hora or datetime.now().strftime('%Y-%m-%d %H:%M')))} · Generado por: {escape(str(creator_name or '-'))}", styles["Small"]))
    story.append(Spacer(1, 12))

    # Recipient section varies by kind
    if kind in ("technician", "return"):
        header_label = "Técnico"
        tech_data = [
            [f"Nombre {header_label}", f"{recipient.get('nombre','')} {recipient.get('apellido','')}", "Código", recipient.get("codigo","-")],
            ["Cédula", recipient.get("cedula") or "-", "Ciudad", recipient.get("ciudad") or "-"],
            ["Correo", recipient.get("email") or "-", "", ""],
        ]
        tech_data += [list(r) for r in (extra_rows or [])]
    elif kind == "warehouse":
        tech_data = [
            ["Bodega", recipient.get("nombre","-"), "Ciudad", recipient.get("ciudad") or "-"],
            ["Correo bodega", recipient.get("email") or "-", "", ""],
        ]
    else:  # transfer -> recipient is {"from": wh, "to": wh}
        f = recipient.get("from") or {}
        t = recipient.get("to") or {}
        tech_data = [
            ["Bodega ORIGEN", f.get("nombre","-"), "Ciudad", f.get("ciudad") or "-"],
            ["Bodega DESTINO", t.get("nombre","-"), "Ciudad", t.get("ciudad") or "-"],
        ]

    tech_data = [[str(value if value is not None else "-") for value in row] for row in tech_data]
    tbl = Table(tech_data, colWidths=[1.3*inch, 2.3*inch, 1.1*inch, 2.0*inch])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (0,-1), colors.HexColor("#F3F4F6")),
        ("BACKGROUND", (2,0), (2,-1), colors.HexColor("#F3F4F6")),
        ("FONTNAME", (0,0), (0,-1), "Helvetica-Bold"),
        ("FONTNAME", (2,0), (2,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#E5E7EB")),
        ("LEFTPADDING", (0,0), (-1,-1), 6), ("RIGHTPADDING", (0,0), (-1,-1), 6),
        ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4),
    ]))
    story.append(tbl)

    section_titles = {
        "technician": "Herramientas Entregadas",
        "warehouse": "Herramientas Entregadas a Bodega",
        "return": "Herramientas Devueltas",
        "transfer": "Herramientas Trasladadas",
    }
    story.append(Paragraph(section_titles.get(kind, "Herramientas"), styles["H2s"]))
    rows = [["ID", "Marca", "Modelo", "Serie", "F. Compra", "Valor"]]
    total = 0.0
    for tool in tools_list:
        val = float(tool.get("valor") or 0)
        total += val
        rows.append([
            str(tool.get("tool_id") or "-"),
            str(tool.get("marca") or "-")[:22],
            str(tool.get("modelo") or "-")[:22],
            str(tool.get("serie") or "-")[:20],
            str(tool.get("fecha_compra") or "-")[:10],
            f"${val:,.2f}",
        ])
    rows.append(["", "", "", "", "TOTAL", f"${total:,.2f}"])
    tt = Table(rows, repeatRows=1, colWidths=[0.8*inch, 1.3*inch, 1.3*inch, 1.4*inch, 1.0*inch, 1.0*inch])
    tt.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("BACKGROUND", (-2,-1), (-1,-1), colors.HexColor("#0033A0")),
        ("TEXTCOLOR", (-2,-1), (-1,-1), colors.white),
        ("FONTNAME", (-2,-1), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("ALIGN", (-1,1), (-1,-1), "RIGHT"),
        ("GRID", (0,0), (-1,-1), 0.4, colors.HexColor("#E5E7EB")),
        ("ROWBACKGROUNDS", (0,1), (-1,-2), [colors.white, colors.HexColor("#F9FAFB")]),
    ]))
    story.append(tt)
    story.append(Spacer(1, 30))
    firma_labels = {
        "technician": ("Entrega (Responsable)", f"Recibe: {recipient.get('nombre','')} {recipient.get('apellido','')}"),
        "warehouse": ("Entrega (Responsable)", f"Recibe Bodega: {recipient.get('nombre','')}"),
        "return": (f"Devuelve: {recipient.get('nombre','')} {recipient.get('apellido','')}", "Recibe Bodega (Responsable)"),
        "transfer": (f"Origen: {(recipient.get('from') or {}).get('nombre','')}", f"Destino: {(recipient.get('to') or {}).get('nombre','')}"),
    }
    l1, l2 = firma_labels.get(kind, ("", ""))
    firma = [["", ""], ["_____________________________", "_____________________________"], [l1, l2]]
    fs = Table(firma, colWidths=[3.2*inch, 3.2*inch])
    fs.setStyle(TableStyle([("FONTSIZE", (0,0), (-1,-1), 9), ("ALIGN", (0,0), (-1,-1), "CENTER")]))
    story.append(fs)

    doc.build(story)
    pdf_bytes = buf.getvalue()
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("ReportLab no devolvió un archivo PDF válido")
    return pdf_bytes

async def _next_assignment_code() -> str:
    year = datetime.now(timezone(timedelta(hours=-5))).year
    c = await db.counters.find_one_and_update({"_id": f"tool_assignment_{year}"}, {"$inc": {"seq": 1}},
                                             upsert=True, return_document=ReturnDocument.AFTER)
    return f"AS-{year}-{c['seq']:06d}"


def _assignment_pdf_from_batch(b: dict, tech: dict, tools_docs: list) -> bytes:
    return _build_assignment_pdf(
        tech, tools_docs, b["id"], b.get("creator_name") or b.get("created_by") or "-", kind="technician",
        codigo=b.get("codigo"), fecha_hora=b.get("fecha_hora"),
        extra_rows=[["Bodega origen", b.get("source_warehouse_nombre") or "-", "Ciudad", b.get("ciudad") or "-"],
                    ["Responsable", b.get("creator_name") or "-", "Cantidad", str(len(tools_docs))]],
    )


async def _assign_from_warehouse_to_tech(payload: "AssignmentBatchIn", user: dict) -> dict:
    """Flujo Ciudad → Bodega → Herramientas → Técnico. Valida todo antes de escribir y
    revierte si otra operación toma alguna herramienta en paralelo (sin asignaciones parciales)."""
    if not payload.source_warehouse_id:
        raise HTTPException(status_code=400, detail="Selecciona la bodega de origen")
    if not payload.technician_id:
        raise HTTPException(status_code=400, detail="Selecciona un técnico")
    wh = await db.tool_warehouses.find_one({"id": payload.source_warehouse_id}, {"_id": 0})
    if not wh:
        raise HTTPException(status_code=404, detail="Bodega no encontrada")
    tech = await db.tool_technicians.find_one({"id": payload.technician_id}, {"_id": 0})
    if not tech or tech.get("activo") is False:
        raise HTTPException(status_code=404, detail="Técnico no encontrado o inactivo")
    ciudad = _norm_city(wh.get("ciudad"))
    if not ciudad or _norm_city(tech.get("ciudad")) != ciudad:
        raise HTTPException(status_code=400, detail="El técnico y la bodega deben pertenecer a la misma ciudad")

    tools_docs, wh_assignments = [], []
    for tid in payload.tool_ids:
        tool = await db.tools.find_one({"id": tid}, {"_id": 0})
        if not tool:
            raise HTTPException(status_code=404, detail=f"Herramienta no encontrada: {tid}")
        if tool.get("estado") != "Activa":
            raise HTTPException(status_code=400, detail=f"{tool.get('tool_id')} está inactiva y no puede asignarse")
        a = await db.tool_assignments.find_one({"tool_id": tid, "estado": "Vigente", "destination_type": "warehouse",
                                                "warehouse_id": wh["id"]}, {"_id": 0})
        if not a or await db.tool_assignments.find_one({"tool_id": tid, "estado": "Vigente", "technician_id": {"$ne": None}}):
            raise HTTPException(status_code=409, detail=f"{tool.get('tool_id')} ya no está disponible en {wh.get('nombre')}")
        tools_docs.append(tool)
        wh_assignments.append(a)

    batch_id = str(uuid.uuid4())
    now_local = datetime.now(timezone(timedelta(hours=-5)))
    today = datetime.now(timezone.utc).date().isoformat()
    closed = []
    try:
        for a in wh_assignments:  # retiro atómico de la bodega
            r = await db.tool_assignments.update_one(
                {"id": a["id"], "estado": "Vigente"},
                {"$set": {"estado": "Devuelta", "fecha_devolucion": today, "_returned_by": user["username"], "assign_batch_id": batch_id}})
            if r.modified_count != 1:
                raise HTTPException(status_code=409, detail="Otra operación tomó una de las herramientas. Actualiza e intenta de nuevo.")
            closed.append(a["id"])
        await db.tool_assignments.insert_many([{
            "id": str(uuid.uuid4()), "tool_id": t["id"], "technician_id": tech["id"], "warehouse_id": None,
            "source_warehouse_id": wh["id"], "destination_type": "technician", "batch_id": batch_id,
            "fecha_asignacion": today, "fecha_devolucion": None, "estado": "Vigente", "_created_by": user["username"],
            "_created_at": datetime.now(timezone.utc).isoformat(),
        } for t in tools_docs], ordered=True)
    except Exception as e:
        await db.tool_assignments.delete_many({"batch_id": batch_id, "destination_type": "technician"})
        if closed:
            await db.tool_assignments.update_many(
                {"id": {"$in": closed}, "assign_batch_id": batch_id},
                {"$set": {"estado": "Vigente", "fecha_devolucion": None}, "$unset": {"_returned_by": "", "assign_batch_id": ""}})
        if isinstance(e, HTTPException):
            raise
        if isinstance(e, BulkWriteError):
            raise HTTPException(status_code=409, detail="Una de las herramientas ya fue asignada. No se realizó ningún cambio.")
        raise

    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    creator_name = (creator.get("name") if creator else None) or user.get("username")
    batch = {
        "id": batch_id, "codigo": await _next_assignment_code(), "technician_id": tech["id"],
        "technician_nombre": f"{tech.get('nombre', '')} {tech.get('apellido', '')}".strip(),
        "warehouse_id": None, "source_warehouse_id": wh["id"], "source_warehouse_nombre": wh.get("nombre"),
        "ciudad": wh.get("ciudad"), "destination_type": "technician", "kind": "technician",
        "tool_ids": [t["id"] for t in tools_docs], "fecha": today, "fecha_hora": now_local.strftime("%Y-%m-%d %H:%M"),
        "created_by": user["username"], "creator_name": creator_name, "pdf_hex": None,
    }
    try:
        batch["pdf_hex"] = _assignment_pdf_from_batch(batch, tech, tools_docs).hex()
    except Exception:
        logging.exception("Fallo al generar el acta %s (se podrá regenerar)", batch["codigo"])
    await db.tool_assignment_batches.insert_one(dict(batch))

    total = sum(float(t.get("valor") or 0) for t in tools_docs)
    rows = "".join(
        f'<tr><td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("tool_id") or ""))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB">{escape(str(t.get("marca") or ""))} {escape(str(t.get("modelo") or ""))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("serie") or "-"))}</td></tr>'
        for t in tools_docs)
    html = (
        '<table role="presentation" width="100%" style="max-width:640px;margin:0 auto;font-family:Arial,sans-serif;background:#ffffff">'
        f'<tr><td style="padding:22px 24px;border-bottom:3px solid #0033A0"><h2 style="margin:0;color:#111827">Acta de entrega de herramientas {escape(batch["codigo"])}</h2>'
        f'<p style="margin:4px 0 0;color:#6B7280;font-size:12px">Enviado por {escape(EMAIL_FROM_NAME)}</p></td></tr>'
        '<tr><td style="padding:18px 24px;color:#111827;font-size:14px">'
        f'<p><strong>Técnico:</strong> {escape(batch["technician_nombre"])} · <strong>Ciudad:</strong> {escape(str(wh.get("ciudad") or "—"))}</p>'
        f'<p><strong>Bodega origen:</strong> {escape(str(wh.get("nombre") or "—"))} · <strong>Fecha:</strong> {escape(batch["fecha_hora"])} · <strong>Entregado por:</strong> {escape(creator_name)}</p>'
        f'<p><strong>Cantidad:</strong> {len(tools_docs)} herramientas</p>'
        '<table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:12px"><thead><tr style="background:#111827;color:white">'
        '<th style="padding:6px 8px;text-align:left">ID</th><th style="padding:6px 8px;text-align:left">Herramienta</th><th style="padding:6px 8px;text-align:left">Serie</th></tr></thead>'
        f'<tbody>{rows}</tbody></table>'
        '<p style="margin-top:12px;color:#6B7280;font-size:12px">El acta oficial en PDF está disponible para descarga en el sistema.</p></td></tr>'
        '<tr><td style="padding:14px 24px;background:#F9FAFB;color:#6B7280;font-size:11px;border-top:1px solid #E5E7EB">'
        f'Este correo fue generado automáticamente por {escape(EMAIL_FROM_NAME)}. Nunca solicitamos contraseñas ni datos de tarjeta por correo.</td></tr></table>')
    recipients = []
    if tech.get("email"):
        recipients.append(("Técnico", tech["email"]))
    if creator and creator.get("email"):
        recipients.append(("Responsable", creator["email"]))
    emails_sent, emails_skipped = [], []
    for who, addr in recipients:
        try:
            eid = await _send_email(to=addr, subject=f"Acta de entrega de herramientas {batch['codigo']} — {batch['technician_nombre']}", html=html)
            emails_sent.append({"tipo": who, "email": addr, "email_id": eid})
        except Exception as e:
            emails_skipped.append({"tipo": who, "email": addr, "error": str(e)})
    return {
        "batch_id": batch_id, "codigo": batch["codigo"], "total_herramientas": len(tools_docs),
        "valor_total": round(total, 2), "destination_type": "technician", "pdf_ok": bool(batch["pdf_hex"]),
        "emails_enviados": emails_sent, "emails_omitidos": emails_skipped,
    }


@api.post("/tools/assignments/batch")
async def create_assignments_batch(payload: AssignmentBatchIn, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_asignaciones", user)
    if not payload.tool_ids:
        raise HTTPException(status_code=400, detail="Selecciona al menos una herramienta")
    dest = (payload.destination_type or "technician").lower()
    if dest not in ("technician", "warehouse"):
        raise HTTPException(status_code=400, detail="Tipo de destino inválido")

    tech = None
    wh = None
    if len(set(payload.tool_ids)) != len(payload.tool_ids):
        raise HTTPException(status_code=400, detail="Hay herramientas repetidas en la selección")
    if dest == "technician":
        return await _assign_from_warehouse_to_tech(payload, user)
    else:
        if not payload.warehouse_id:
            raise HTTPException(status_code=400, detail="Selecciona una bodega")
        wh = await db.tool_warehouses.find_one({"id": payload.warehouse_id}, {"_id": 0})
        if not wh:
            raise HTTPException(status_code=404, detail="Bodega no encontrada")

    tools_docs = []
    for tid in payload.tool_ids:
        tool = await db.tools.find_one({"id": tid}, {"_id": 0})
        if not tool:
            raise HTTPException(status_code=404, detail=f"Herramienta no encontrada: {tid}")
        if tool.get("estado") != "Activa":
            raise HTTPException(status_code=400, detail=f"{tool.get('tool_id')} está inactiva y no puede asignarse")
        active = await db.tool_assignments.find_one({"tool_id": tid, "estado": "Vigente"})
        if active:
            # Auto-close a warehouse-only active assignment (moving tool out of warehouse)
            if active.get("technician_id"):
                raise HTTPException(status_code=400, detail=f"{tool.get('tool_id')} ya está asignada a un técnico")
            # else: warehouse assignment, close it silently
            await db.tool_assignments.update_one(
                {"id": active["id"]},
                {"$set": {"estado": "Devuelta", "fecha_devolucion": datetime.now(timezone.utc).date().isoformat(), "_returned_by": user["username"]}},
            )
        tools_docs.append(tool)

    batch_id = str(uuid.uuid4())
    today = datetime.now(timezone.utc).date().isoformat()
    for tool in tools_docs:
        assignment_doc = {
            "id": str(uuid.uuid4()),
            "tool_id": tool["id"],
            "technician_id": payload.technician_id if dest == "technician" else None,
            "warehouse_id": payload.warehouse_id if dest == "warehouse" else None,
            "destination_type": dest,
            "batch_id": batch_id,
            "fecha_asignacion": today,
            "fecha_devolucion": None,
            "estado": "Vigente",
            "_created_by": user["username"],
        }
        await db.tool_assignments.insert_one(assignment_doc)

    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    creator_name = (creator.get("name") if creator else None) or user.get("username")

    if dest == "technician":
        pdf_bytes = _build_assignment_pdf(tech, tools_docs, batch_id, creator_name, kind="technician")
    else:
        pdf_bytes = _build_assignment_pdf(wh, tools_docs, batch_id, creator_name, kind="warehouse",
                                          title=f"Acta de Entrega a Bodega {wh.get('ciudad') or ''}".strip())

    await db.tool_assignment_batches.insert_one({
        "id": batch_id,
        "technician_id": payload.technician_id,
        "warehouse_id": payload.warehouse_id,
        "destination_type": dest,
        "tool_ids": payload.tool_ids,
        "fecha": today,
        "pdf_hex": pdf_bytes.hex(),
        "created_by": user["username"],
        "kind": dest,
    })

    # Build email
    total = sum(float(t.get("valor") or 0) for t in tools_docs)
    tool_rows_html = "".join([
        f'<tr><td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("tool_id") or ""))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB">{escape(str(t.get("marca") or ""))} {escape(str(t.get("modelo") or ""))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("serie") or "-"))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace;text-align:right">${_num(t.get("valor")):,.2f}</td></tr>'
        for t in tools_docs
    ])

    if dest == "technician":
        subject = f"Acta de entrega de herramientas — {tech.get('nombre')} {tech.get('apellido')}"
        recipient_line = (
            f'<p><strong>Técnico:</strong> {escape(str(tech.get("nombre") or ""))} {escape(str(tech.get("apellido") or ""))} — Código {escape(str(tech.get("codigo") or ""))}</p>'
            f'<p><strong>Cédula:</strong> {escape(str(tech.get("cedula") or "—"))} · <strong>Ciudad:</strong> {escape(str(tech.get("ciudad") or "—"))}</p>'
        )
    else:
        subject = f"Acta de entrega a Bodega {wh.get('ciudad') or ''} — {len(tools_docs)} herramientas"
        recipient_line = (
            f'<p><strong>Bodega:</strong> {escape(str(wh.get("nombre") or ""))}</p>'
            f'<p><strong>Ciudad:</strong> {escape(str(wh.get("ciudad") or "—"))}</p>'
        )

    html = (
        '<table role="presentation" width="100%" style="max-width:640px;margin:0 auto;font-family:Arial,sans-serif;background:#ffffff">'
        f'<tr><td style="padding:22px 24px;border-bottom:3px solid #0033A0">'
        f'<h2 style="margin:0;color:#111827">{"Acta de entrega a bodega" if dest == "warehouse" else "Acta de entrega de herramientas"}</h2>'
        f'<p style="margin:4px 0 0;color:#6B7280;font-size:12px">Enviado por {escape(EMAIL_FROM_NAME)}</p></td></tr>'
        '<tr><td style="padding:18px 24px;color:#111827;font-size:14px">'
        f'{recipient_line}'
        f'<p><strong>Fecha:</strong> {today} · <strong>Entregado por:</strong> {escape(creator_name)}</p>'
        '<table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:12px">'
        '<thead><tr style="background:#111827;color:white">'
        '<th style="padding:6px 8px;text-align:left">ID</th><th style="padding:6px 8px;text-align:left">Herramienta</th>'
        '<th style="padding:6px 8px;text-align:left">Serie</th><th style="padding:6px 8px;text-align:right">Valor</th></tr></thead>'
        f'<tbody>{tool_rows_html}'
        f'<tr><td colspan="3" style="padding:8px;text-align:right;background:#0033A0;color:white;font-weight:bold">TOTAL</td>'
        f'<td style="padding:8px;text-align:right;background:#0033A0;color:white;font-weight:bold;font-family:monospace">${total:,.2f}</td></tr>'
        '</tbody></table>'
        f'<p style="margin-top:12px;color:#6B7280;font-size:12px">Se adjunta el acta oficial en PDF (descargable desde el sistema).</p>'
        '</td></tr>'
        '<tr><td style="padding:14px 24px;background:#F9FAFB;color:#6B7280;font-size:11px;border-top:1px solid #E5E7EB">'
        f'Este correo fue generado automáticamente por {escape(EMAIL_FROM_NAME)}. Nunca solicitamos contraseñas ni datos de tarjeta por correo.'
        '</td></tr></table>'
    )
    recipients = []
    if dest == "technician" and tech.get("email"):
        recipients.append(("Técnico", tech["email"]))
    if dest == "warehouse" and wh.get("email"):
        recipients.append(("Bodega", wh["email"]))
    if creator and creator.get("email"):
        recipients.append(("Responsable", creator["email"]))

    emails_sent, emails_skipped = [], []
    for who, addr in recipients:
        try:
            eid = await _send_email(to=addr, subject=subject, html=html)
            emails_sent.append({"tipo": who, "email": addr, "email_id": eid})
        except Exception as e:
            emails_skipped.append({"tipo": who, "email": addr, "error": str(e)})

    return {
        "batch_id": batch_id,
        "traspaso_confirmado": True,
        "pdf_disponible": bool(pdf_bytes),
        "total_herramientas": len(tools_docs),
        "valor_total": round(total, 2),
        "destination_type": dest,
        "emails_enviados": emails_sent,
        "emails_omitidos": emails_skipped,
    }

@api.get("/tools/assignments/batch/{batch_id}/pdf")
async def get_batch_pdf(batch_id: str, user: dict = Depends(get_current_user)):
    b = await db.tool_assignment_batches.find_one({"id": batch_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Acta no encontrada")
    stored_hex = b.get("pdf_hex")
    try:
        stored_pdf = bytes.fromhex(stored_hex) if stored_hex else b""
    except (ValueError, TypeError):
        stored_pdf = b""
    if not stored_pdf.startswith(b"%PDF-"):  # regenerar sin repetir la asignación
        tech = await db.tool_technicians.find_one({"id": b.get("technician_id")}, {"_id": 0}) or {}
        tools_docs = await db.tools.find({"id": {"$in": b.get("tool_ids", [])}}, {"_id": 0}).to_list(5000)
        try:
            pdf_hex = _assignment_pdf_from_batch(b, tech, tools_docs).hex()
        except Exception:
            logging.exception("Fallo al regenerar acta %s", batch_id)
            raise HTTPException(status_code=500, detail="No se pudo generar el acta. Intenta nuevamente.")
        await db.tool_assignment_batches.update_one({"id": batch_id}, {"$set": {"pdf_hex": pdf_hex}})
        stored_pdf = bytes.fromhex(pdf_hex)
    pdf_bytes = stored_pdf
    from io import BytesIO
    fname = b.get("codigo") or f"acta_{batch_id[:8]}"
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}.pdf"'},
    )

@api.get("/tools/reports/current")
async def report_current(ciudad: Optional[str] = None, technician_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    query = {"estado": "Vigente", "destination_type": {"$ne": "warehouse"}}
    if technician_id: query["technician_id"] = technician_id
    docs = await db.tool_assignments.find(query, {"_id": 0}).to_list(5000)
    enriched = await _enrich_assignments(docs)
    if ciudad:
        enriched = [e for e in enriched if _norm(e.get("ciudad")) == _norm(ciudad)]
    return enriched

def _build_current_technician_inventory_pdf(tech: dict, items: list, generated_by: str) -> bytes:
    """Reporte de inventario vigente del técnico, sin alterar asignaciones ni crear actas."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from io import BytesIO

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.5*inch,
                            bottomMargin=0.5*inch, leftMargin=0.6*inch, rightMargin=0.6*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="InventoryTitle", parent=styles["Heading1"],
                              textColor=colors.HexColor("#0033A0"), spaceAfter=10))
    styles.add(ParagraphStyle(name="InventorySmall", parent=styles["Normal"], fontSize=9,
                              leading=13, spaceAfter=7))
    name = f"{tech.get('nombre') or ''} {tech.get('apellido') or ''}".strip()
    meta = [
        Paragraph("Inventario vigente de herramientas por técnico", styles["InventoryTitle"]),
        Paragraph(
            f"<b>Técnico:</b> {escape(name)} · <b>Código:</b> {escape(str(tech.get('codigo') or '-'))} "
            f"· <b>Ciudad:</b> {escape(str(tech.get('ciudad') or '-'))}", styles["InventorySmall"]
        ),
        Paragraph(
            f"<b>Fecha de emisión:</b> {datetime.now().strftime('%Y-%m-%d %H:%M')} "
            f"· <b>Generado por:</b> {escape(str(generated_by or 'Sistema'))}", styles["InventorySmall"]
        ),
        Spacer(1, 10),
    ]
    total = 0.0
    rows = [["ID", "Marca", "Modelo", "Serie", "F. asignación", "Valor", "Estado"]]
    for item in items:
        amount = float(item.get("tool_valor") or 0)
        total += amount
        rows.append([
            str(item.get("tool_code") or "-"),
            str(item.get("tool_marca") or "-")[:18],
            str(item.get("tool_modelo") or "-")[:18],
            str(item.get("tool_serie") or "-")[:18],
            str(item.get("fecha_asignacion") or "-")[:10],
            f"${amount:,.2f}",
            "Vigente",
        ])
    rows.append(["", "", "", "", "TOTAL", f"${total:,.2f}", ""])
    grid = Table(rows, repeatRows=1, colWidths=[0.8*inch, 1.0*inch, 1.0*inch,
                                               1.1*inch, 1.1*inch, 0.9*inch, 0.9*inch])
    grid.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (-3, -1), (-2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E5E7EB")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#F9FAFB")]),
        ("ALIGN", (-2, 1), (-2, -1), "RIGHT"),
    ]))
    meta.append(grid)
    meta.extend([Spacer(1, 12), Paragraph(
        f"<b>Total de herramientas vigentes:</b> {len(items)} "
        f"· <b>Valor total:</b> ${total:,.2f}", styles["InventorySmall"]
    )])
    doc.build(meta)
    pdf_bytes = buf.getvalue()
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("No se generó un PDF válido")
    return pdf_bytes


@api.get("/tools/reports/current/technician/{technician_id}/pdf")
async def current_technician_inventory_pdf(technician_id: str, user: dict = Depends(get_current_user)):
    tech = await db.tool_technicians.find_one({"id": technician_id}, {"_id": 0})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    # Fuente única: mismas asignaciones vigentes que el Reporte Actual.
    items = await report_current(technician_id=technician_id, user=user)
    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    creator_name = (creator.get("name") if creator else None) or user.get("username") or "Sistema"
    try:
        pdf_bytes = _build_current_technician_inventory_pdf(tech, items, creator_name)
    except Exception:
        logging.exception("No fue posible generar el inventario vigente del técnico %s", technician_id)
        raise HTTPException(status_code=503, detail="No se pudo generar el inventario PDF del técnico")
    from io import BytesIO
    code = re.sub(r"[^a-zA-Z0-9_-]", "_", str(tech.get("codigo") or technician_id))
    filename = f"inventario_vigente_{code}_{datetime.now().strftime('%Y%m%d')}.pdf"
    return StreamingResponse(BytesIO(pdf_bytes), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _build_city_current_inventory_pdf(ciudad: str, technicians: list, items: list, generated_by: str) -> bytes:
    """Un PDF único con inventarios vigentes agrupados por técnico de la ciudad."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether
    from io import BytesIO
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=.55*inch,
                            bottomMargin=.55*inch, leftMargin=.5*inch, rightMargin=.5*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="CityInventoryHeading", parent=styles["Heading1"], spaceAfter=12))
    styles.add(ParagraphStyle(name="CityInventoryTech", parent=styles["Heading2"], spaceBefore=12, spaceAfter=7))
    story = [
        Paragraph("Inventario vigente de herramientas por ciudad", styles["CityInventoryHeading"]),
        Paragraph(f"<b>Ciudad:</b> {escape(str(ciudad))} · <b>Emisión:</b> "
                  f"{datetime.now().strftime('%Y-%m-%d %H:%M')} · "
                  f"<b>Generado por:</b> {escape(str(generated_by or 'Sistema'))}", styles["Normal"]),
        Spacer(1, 12),
    ]
    by_tech = {}
    for item in items:
        by_tech.setdefault(item.get("technician_id"), []).append(item)
    grand_total = 0.0
    for tech in sorted(technicians, key=lambda t: (str(t.get("apellido") or ""), str(t.get("nombre") or ""))):
        person_items = by_tech.get(tech.get("id"), [])
        person_total = sum(float(i.get("tool_valor") or 0) for i in person_items)
        grand_total += person_total
        name = f"{tech.get('nombre') or ''} {tech.get('apellido') or ''}".strip()
        rows = [["ID", "Marca", "Modelo", "Serie", "Asignación", "Valor"]]
        for item in person_items:
            rows.append([
                str(item.get("tool_code") or "-")[:15],
                str(item.get("tool_marca") or "-")[:17],
                str(item.get("tool_modelo") or "-")[:18],
                str(item.get("tool_serie") or "-")[:18],
                str(item.get("fecha_asignacion") or "-")[:10],
                f"${float(item.get('tool_valor') or 0):,.2f}",
            ])
        if not person_items:
            rows.append(["Sin herramientas vigentes", "", "", "", "", ""])
        rows.append(["TOTAL TÉCNICO", "", "", "", str(len(person_items)), f"${person_total:,.2f}"])
        table = Table(rows, repeatRows=1, colWidths=[1*inch, 1.05*inch, 1.15*inch, 1.15*inch, 1.15*inch, .85*inch])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#E5E7EB")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (-1, 1), (-1, -1), "RIGHT"),
            ("SPAN", (0, -1), (3, -1)),
        ]))
        heading = Paragraph(f"{escape(name)} · {escape(str(tech.get('codigo') or '-'))}",
                            styles["CityInventoryTech"])
        story.append(heading)
        story.append(table)
    story.append(Spacer(1, 16))
    story.append(Paragraph(
        f"<b>RESUMEN CIUDAD:</b> {len(technicians)} técnicos · {len(items)} herramientas vigentes · "
        f"<b>Valor total: ${grand_total:,.2f}</b>", styles["Normal"]))
    doc.build(story)
    pdf_bytes = buf.getvalue()
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("No se generó un PDF válido")
    return pdf_bytes


@api.get("/tools/reports/current/city/pdf")
async def current_city_inventory_pdf(ciudad: str, user: dict = Depends(get_current_user)):
    city = ciudad.strip()
    if not city or len(city) > 100:
        raise HTTPException(status_code=400, detail="Seleccione una ciudad válida")
    all_technicians = await db.tool_technicians.find({}, {"_id": 0}).to_list(5000)
    city_technicians = [t for t in all_technicians if _norm(t.get("ciudad")) == _norm(city)]
    if not city_technicians:
        raise HTTPException(status_code=404, detail="No hay técnicos asociados a esta ciudad")
    assigned = await report_current(ciudad=city, user=user)
    allowed_ids = {t.get("id") for t in city_technicians}
    assigned = [a for a in assigned if a.get("technician_id") in allowed_ids]
    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    name = (creator.get("name") if creator else None) or user.get("username") or "Sistema"
    try:
        pdf_bytes = _build_city_current_inventory_pdf(city, city_technicians, assigned, name)
    except Exception:
        logging.exception("Error generando inventario por ciudad %s", city)
        raise HTTPException(status_code=503, detail="No se pudo generar el PDF de inventario por ciudad")
    from io import BytesIO
    code = re.sub(r"[^A-Za-z0-9_-]", "_", city.upper())
    filename = f"inventario_tecnicos_{code}_{datetime.now().strftime('%Y%m%d')}.pdf"
    return StreamingResponse(BytesIO(pdf_bytes), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@api.get("/tools/reports/history")
async def report_history(ciudad: Optional[str] = None, user: dict = Depends(get_current_user)):
    docs = await db.tool_assignments.find({"destination_type": {"$ne": "warehouse"}}, {"_id": 0}).sort("fecha_asignacion", -1).to_list(20000)
    enriched = await _enrich_assignments(docs)
    if ciudad:
        enriched = [e for e in enriched if _norm(e.get("ciudad")) == _norm(ciudad)]
    return enriched

@api.get("/tools/dashboard")
async def tools_dashboard(user: dict = Depends(get_current_user)):
    tools = await db.tools.find({}, {"_id": 0}).to_list(5000)
    techs = {t["id"]: t for t in await db.tool_technicians.find({}, {"_id": 0}).to_list(5000)}
    warehouses = {w["id"]: w for w in await db.tool_warehouses.find({}, {"_id": 0}).to_list(500)}
    assignments = await db.tool_assignments.find({}, {"_id": 0}).sort("fecha_asignacion", -1).to_list(20000)

    # For every tool, look up its most recent Vigente assignment (that determines its city).
    # If none Vigente, fall back to most recent of any state.
    tool_active: Dict[str, dict] = {}
    tool_last: Dict[str, dict] = {}
    for a in assignments:
        tid = a.get("tool_id")
        if not tid: continue
        if a.get("estado") == "Vigente" and tid not in tool_active:
            tool_active[tid] = a
        if tid not in tool_last:
            tool_last[tid] = a

    def _tool_city(t):
        a = tool_active.get(t.get("id")) or tool_last.get(t.get("id")) or {}
        if a.get("technician_id"):
            tech = techs.get(a["technician_id"])
            return (tech.get("ciudad") if tech else None) or "Sin ciudad"
        if a.get("warehouse_id"):
            wh = warehouses.get(a["warehouse_id"])
            return (wh.get("ciudad") if wh else None) or "Sin ciudad"
        return "Sin ciudad"

    per_city: Dict[str, Dict[str, float]] = {}
    total_activa = 0.0
    total_inactiva = 0.0
    for t in tools:
        val = float(t.get("valor") or 0)
        ciudad = _tool_city(t)
        estado = t.get("estado") or "Activa"
        if ciudad not in per_city:
            per_city[ciudad] = {"activa": 0.0, "inactiva": 0.0, "activa_count": 0, "inactiva_count": 0}
        if estado == "Activa":
            per_city[ciudad]["activa"] += val
            per_city[ciudad]["activa_count"] += 1
            total_activa += val
        else:
            per_city[ciudad]["inactiva"] += val
            per_city[ciudad]["inactiva_count"] += 1
            total_inactiva += val

    ciudades = [
        {
            "ciudad": c,
            "activa": round(v["activa"], 2),
            "inactiva": round(v["inactiva"], 2),
            "total": round(v["activa"] + v["inactiva"], 2),
            "activa_count": v["activa_count"],
            "inactiva_count": v["inactiva_count"],
        }
        for c, v in sorted(per_city.items(), key=lambda x: -(x[1]["activa"] + x[1]["inactiva"]))
    ]
    return {
        "kpis": {
            "total_activa": round(total_activa, 2),
            "total_inactiva": round(total_inactiva, 2),
            "total_valor": round(total_activa + total_inactiva, 2),
            "count_tools": len(tools),
            "count_activas": sum(1 for t in tools if t.get("estado") != "Inactiva"),
            "count_inactivas": sum(1 for t in tools if t.get("estado") == "Inactiva"),
        },
        "ciudades": ciudades,
    }



# ============================================================================
# Warehouses (bodegas internas por ciudad)
# ============================================================================
async def _seed_warehouses():
    """Ensure one warehouse per city present in flota + tool_technicians."""
    cities_flota = await db.flota.distinct("Ubicacion")
    cities_tech = await db.tool_technicians.distinct("ciudad")
    all_cities = set()
    for c in list(cities_flota) + list(cities_tech):
        if not c: continue
        s = str(c).strip()
        if s: all_cities.add(s)
    default_email = os.environ.get("WAREHOUSE_EMAIL") or None
    for ciudad in all_cities:
        exists = await db.tool_warehouses.find_one({"ciudad": ciudad})
        if exists: continue
        await db.tool_warehouses.insert_one({
            "id": str(uuid.uuid4()),
            "nombre": f"Bodega {ciudad.title()}",
            "ciudad": ciudad,
            "email": default_email,
            "_created_at": datetime.now(timezone.utc).isoformat(),
        })

CENTRAL_WAREHOUSE_NAME = "Bodega Central"
CENTRAL_WAREHOUSE_CITY = "CENTRAL"


async def _central_warehouse() -> dict:
    """Bodega Central: recibe toda herramienta nueva (individual o carga masiva). Se crea una sola vez."""
    wh = await db.tool_warehouses.find_one({"es_central": True}, {"_id": 0})
    if wh:
        return wh
    doc = {
        "id": str(uuid.uuid4()),
        "nombre": CENTRAL_WAREHOUSE_NAME,
        "ciudad": CENTRAL_WAREHOUSE_CITY,
        "email": os.environ.get("WAREHOUSE_EMAIL") or None,
        "es_central": True,
        "_created_at": datetime.now(timezone.utc).isoformat(),
    }
    res = await db.tool_warehouses.update_one({"es_central": True}, {"$setOnInsert": doc}, upsert=True)
    if res.upserted_id is None:
        return await db.tool_warehouses.find_one({"es_central": True}, {"_id": 0})
    return doc


async def _place_in_central(tool_ids: List[str], user: dict, source: str = "ingreso") -> dict:
    """Registra el ingreso de herramientas nuevas en la Bodega Central (asignación Vigente a bodega)."""
    central = await _central_warehouse()
    if not tool_ids:
        return central
    today = datetime.now(timezone.utc).date().isoformat()
    batch_id = str(uuid.uuid4())
    await db.tool_assignments.insert_many([{
        "id": str(uuid.uuid4()),
        "tool_id": tid,
        "technician_id": None,
        "warehouse_id": central["id"],
        "destination_type": "warehouse",
        "batch_id": batch_id,
        "fecha_asignacion": today,
        "fecha_devolucion": None,
        "estado": "Vigente",
        "_created_by": user.get("username"),
        "source": source,
    } for tid in tool_ids])
    return central


async def _reactivate_to_central(tool_ids: List[str], user: dict) -> int:
    """Herramientas reactivadas (dadas de baja antes) vuelven a la Bodega Central si no tienen ubicación vigente."""
    ubicadas = set(await db.tool_assignments.distinct("tool_id", {"tool_id": {"$in": tool_ids}, "estado": "Vigente"}))
    pendientes = [t for t in tool_ids if t not in ubicadas]
    if pendientes:
        await _place_in_central(pendientes, user, source="reactivacion")
    return len(pendientes)


async def _get_or_create_warehouse_for_city(ciudad: str) -> Optional[dict]:
    if not ciudad: return None
    ciudad = str(ciudad).strip()
    wh = await db.tool_warehouses.find_one({"ciudad": ciudad}, {"_id": 0})
    if wh: return wh
    default_email = os.environ.get("WAREHOUSE_EMAIL") or None
    doc = {
        "id": str(uuid.uuid4()),
        "nombre": f"Bodega {ciudad.title()}",
        "ciudad": ciudad,
        "email": default_email,
        "_created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.tool_warehouses.insert_one(doc)
    return doc

@api.get("/tools/warehouses")
async def list_warehouses(user: dict = Depends(get_current_user)):
    docs = await db.tool_warehouses.find({}, {"_id": 0}).sort("ciudad", 1).to_list(500)
    docs.sort(key=lambda w: 0 if w.get("es_central") else 1)  # Bodega Central primero
    return docs

@api.get("/tools/warehouses/{warehouse_id}/tools")
async def list_tools_at_warehouse(warehouse_id: str, user: dict = Depends(get_current_user)):
    """Return all tools currently sitting at the given warehouse (Vigente warehouse assignments)."""
    assignments = await db.tool_assignments.find({
        "warehouse_id": warehouse_id,
        "destination_type": "warehouse",
        "estado": "Vigente",
    }, {"_id": 0}).to_list(5000)
    if not assignments:
        return []
    tools_map = {t["id"]: t for t in await db.tools.find({}, {"_id": 0}).to_list(5000)}
    out = []
    for a in assignments:
        t = tools_map.get(a.get("tool_id"))
        if not t: continue
        out.append({
            "assignment_id": a["id"],
            "tool_id": t["id"],
            "tool_code": t.get("tool_id"),
            "marca": t.get("marca"),
            "modelo": t.get("modelo"),
            "serie": t.get("serie"),
            "valor": t.get("valor"),
            "estado": t.get("estado"),
            "fecha_ingreso": a.get("fecha_asignacion"),
        })
    return out

# ============================================================================
# Seed test data
# ============================================================================
@api.post("/tools/seed-test-data")
async def seed_test_data(user: dict = Depends(require_admin)):
    """Generate 20 random tools and 5 technicians per known city."""
    import random
    brands = ["DEWALT", "MAKITA", "STANLEY", "BOSCH", "MILWAUKEE", "BLACK & DECKER", "TRUPER", "HILTI", "RIDGID", "METABO"]
    models = ["Taladro percutor", "Esmeril angular", "Sierra circular", "Atornillador eléctrico",
              "Compresor 2HP", "Soldadora MIG", "Pulidora", "Martillo demoledor", "Sierra caladora",
              "Rotomartillo SDS", "Llave de impacto", "Multímetro digital", "Lijadora orbital",
              "Ingletadora", "Sopladora industrial", "Gata hidráulica", "Generador portátil"]
    now = datetime.now(timezone.utc)

    tools_created = []
    for _ in range(20):
        marca = random.choice(brands)
        modelo = random.choice(models)
        serie = f"{marca[:3].upper()}-{random.randint(10000, 999999)}"
        valor = round(random.uniform(45, 850), 2)
        fecha_compra = (now - timedelta(days=random.randint(30, 720))).date().isoformat()
        code = await _next_tool_code()
        doc = {
            "id": str(uuid.uuid4()),
            "tool_id": code,
            "marca": marca,
            "modelo": modelo,
            "serie": serie,
            "descripcion": f"{modelo} {marca} (seed test)",
            "fecha_compra": fecha_compra,
            "valor": valor,
            "estado": "Activa",
            "_created_by": user["username"],
            "_created_at": now.isoformat(),
            "_seed": True,
        }
        await db.tools.insert_one(doc)
        await _place_in_central([doc["id"]], user)
        tools_created.append(code)

    # 5 techs per city
    cities = await db.flota.distinct("Ubicacion")
    cities = sorted({str(c).strip() for c in cities if c and str(c).strip()})
    nombres_m = ["Carlos", "Luis", "Jorge", "Andrés", "Pablo", "Diego", "Fernando", "Javier", "Mauricio", "Alejandro"]
    nombres_f = ["María", "Ana", "Lucía", "Carmen", "Verónica", "Patricia", "Silvia", "Laura", "Gabriela", "Andrea"]
    apellidos = ["García", "Rodríguez", "López", "Martínez", "Pérez", "Sánchez", "Vega", "Torres", "Ramírez", "Castro",
                 "Jiménez", "Morales", "Ortega", "Vargas", "Herrera", "Flores", "Rivera", "Cedeño", "Zambrano", "Espinoza"]

    techs_created = 0
    for ciudad in cities:
        for _ in range(5):
            nombre = random.choice(nombres_m + nombres_f)
            apellido = random.choice(apellidos)
            # Ensure unique code
            for _try in range(30):
                codigo = f"TC-{random.randint(1000, 99999)}"
                if not await db.tool_technicians.find_one({"codigo": codigo}):
                    break
            cedula = "".join(str(random.randint(0, 9)) for _ in range(10))
            email = f"{nombre.lower().replace(' ','')}.{apellido.lower().replace(' ','')}{random.randint(1,99)}@indurama.test"
            await db.tool_technicians.insert_one({
                "id": str(uuid.uuid4()),
                "nombre": nombre,
                "apellido": apellido,
                "codigo": codigo,
                "ciudad": ciudad,
                "email": email,
                "cedula": cedula,
                "_created_at": now.isoformat(),
                "_seed": True,
            })
            techs_created += 1

    # Ensure warehouses exist for all cities
    await _seed_warehouses()
    warehouses_total = await db.tool_warehouses.count_documents({})

    return {
        "ok": True,
        "tools_creadas": len(tools_created),
        "tecnicos_creados": techs_created,
        "ciudades_procesadas": len(cities),
        "bodegas_totales": warehouses_total,
        "tools_codes": tools_created,
    }

# ============================================================================
# Returns (devolución: técnico -> bodega de su ciudad)
# ============================================================================
def _build_return_pdf(technician: dict, warehouse: dict, tools_list: list, batch_id: str, creator_name: str) -> bytes:
    return _build_assignment_pdf(
        {**technician, "_wh_nombre": warehouse.get("nombre"), "_wh_ciudad": warehouse.get("ciudad")},
        tools_list, batch_id, creator_name, kind="return",
        title=f"Acta de Devolución a Bodega {warehouse.get('ciudad') or ''}".strip(),
    )

@api.post("/tools/returns")
async def create_return_batch(payload: ReturnBatchIn, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_devoluciones", user)
    if not payload.assignment_ids:
        raise HTTPException(status_code=400, detail="Selecciona al menos una asignación a devolver")
    tech = await db.tool_technicians.find_one({"id": payload.technician_id}, {"_id": 0})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    if not tech.get("ciudad"):
        raise HTTPException(status_code=400, detail="El técnico no tiene ciudad asignada; asigne una ciudad antes de devolver")

    # Validate all assignments belong to the tech and are Vigente technician-type
    assignments = []
    tools_docs = []
    for aid in payload.assignment_ids:
        a = await db.tool_assignments.find_one({"id": aid}, {"_id": 0})
        if not a or a.get("estado") != "Vigente":
            raise HTTPException(status_code=400, detail=f"Asignación {aid[:8]} no está vigente")
        if a.get("technician_id") != tech["id"]:
            raise HTTPException(status_code=400, detail="Una asignación no corresponde al técnico seleccionado")
        assignments.append(a)
        tool = await db.tools.find_one({"id": a["tool_id"]}, {"_id": 0})
        if tool:
            tools_docs.append(tool)

    # Get/create warehouse for tech city
    wh = await _get_or_create_warehouse_for_city(tech["ciudad"])
    if not wh:
        raise HTTPException(status_code=400, detail="No se pudo determinar/crear bodega para la ciudad")

    today = datetime.now(timezone.utc).date().isoformat()
    batch_id = str(uuid.uuid4())
    # Close each tech assignment and open a warehouse assignment
    for a, tool in zip(assignments, tools_docs):
        await db.tool_assignments.update_one(
            {"id": a["id"]},
            {"$set": {"estado": "Devuelta", "fecha_devolucion": today, "_returned_by": user["username"], "return_batch_id": batch_id}},
        )
        await db.tool_assignments.insert_one({
            "id": str(uuid.uuid4()),
            "tool_id": tool["id"],
            "technician_id": None,
            "warehouse_id": wh["id"],
            "destination_type": "warehouse",
            "batch_id": batch_id,
            "fecha_asignacion": today,
            "fecha_devolucion": None,
            "estado": "Vigente",
            "_created_by": user["username"],
            "source": "return",
        })

    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    creator_name = (creator.get("name") if creator else None) or user.get("username")
    pdf_bytes = _build_return_pdf(tech, wh, tools_docs, batch_id, creator_name)
    await db.tool_return_batches.insert_one({
        "id": batch_id,
        "technician_id": tech["id"],
        "warehouse_id": wh["id"],
        "tool_ids": [t["id"] for t in tools_docs],
        "fecha": today,
        "pdf_hex": pdf_bytes.hex(),
        "created_by": user["username"],
    })

    # Emails
    total = sum(float(t.get("valor") or 0) for t in tools_docs)
    tool_rows_html = "".join([
        f'<tr><td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("tool_id") or ""))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB">{escape(str(t.get("marca") or ""))} {escape(str(t.get("modelo") or ""))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("serie") or "-"))}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace;text-align:right">${float(t.get("valor") or 0):,.2f}</td></tr>'
        for t in tools_docs
    ])
    subject = f"Acta de devolución — {tech.get('nombre')} {tech.get('apellido')} → Bodega {wh.get('ciudad')}"
    html = (
        '<table role="presentation" width="100%" style="max-width:640px;margin:0 auto;font-family:Arial,sans-serif;background:#ffffff">'
        f'<tr><td style="padding:22px 24px;border-bottom:3px solid #16A34A">'
        f'<h2 style="margin:0;color:#111827">Acta de devolución a bodega</h2>'
        f'<p style="margin:4px 0 0;color:#6B7280;font-size:12px">Enviado por {escape(EMAIL_FROM_NAME)}</p></td></tr>'
        '<tr><td style="padding:18px 24px;color:#111827;font-size:14px">'
        f'<p><strong>Técnico:</strong> {escape(str(tech.get("nombre") or ""))} {escape(str(tech.get("apellido") or ""))} — Código {escape(str(tech.get("codigo") or ""))}</p>'
        f'<p><strong>Cédula:</strong> {escape(str(tech.get("cedula") or "—"))} · <strong>Ciudad:</strong> {escape(str(tech.get("ciudad") or "—"))}</p>'
        f'<p><strong>Bodega destino:</strong> {escape(str(wh.get("nombre") or ""))} — {escape(str(wh.get("ciudad") or ""))}</p>'
        f'<p><strong>Fecha:</strong> {today} · <strong>Recibido por:</strong> {escape(creator_name)}</p>'
        '<table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:12px">'
        '<thead><tr style="background:#111827;color:white">'
        '<th style="padding:6px 8px;text-align:left">ID</th><th style="padding:6px 8px;text-align:left">Herramienta</th>'
        '<th style="padding:6px 8px;text-align:left">Serie</th><th style="padding:6px 8px;text-align:right">Valor</th></tr></thead>'
        f'<tbody>{tool_rows_html}'
        f'<tr><td colspan="3" style="padding:8px;text-align:right;background:#16A34A;color:white;font-weight:bold">TOTAL</td>'
        f'<td style="padding:8px;text-align:right;background:#16A34A;color:white;font-weight:bold;font-family:monospace">${total:,.2f}</td></tr>'
        '</tbody></table>'
        '</td></tr>'
        '<tr><td style="padding:14px 24px;background:#F9FAFB;color:#6B7280;font-size:11px;border-top:1px solid #E5E7EB">'
        f'Este correo fue generado automáticamente por {escape(EMAIL_FROM_NAME)}. Nunca solicitamos contraseñas ni datos de tarjeta por correo.'
        '</td></tr></table>'
    )
    recipients = []
    if tech.get("email"): recipients.append(("Técnico", tech["email"]))
    if wh.get("email"): recipients.append(("Bodega", wh["email"]))
    if creator and creator.get("email"): recipients.append(("Responsable", creator["email"]))
    emails_sent, emails_skipped = [], []
    for who, addr in recipients:
        try:
            eid = await _send_email(to=addr, subject=subject, html=html)
            emails_sent.append({"tipo": who, "email": addr, "email_id": eid})
        except Exception as e:
            emails_skipped.append({"tipo": who, "email": addr, "error": str(e)})

    return {
        "batch_id": batch_id,
        "total_herramientas": len(tools_docs),
        "valor_total": round(total, 2),
        "warehouse_id": wh["id"],
        "warehouse_nombre": wh["nombre"],
        "emails_enviados": emails_sent,
        "emails_omitidos": emails_skipped,
    }

@api.get("/tools/returns/{batch_id}/pdf")
async def get_return_pdf(batch_id: str, user: dict = Depends(get_current_user)):
    b = await db.tool_return_batches.find_one({"id": batch_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Acta no encontrada")
    pdf_bytes = bytes.fromhex(b["pdf_hex"])
    from io import BytesIO
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="devolucion_{batch_id[:8]}.pdf"'},
    )

# ============================================================================
# Transfers (bodega origen -> bodega destino)
# ============================================================================
@api.post("/tools/transfers")
async def create_transfer(payload: TransferIn, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_traspasos", user)
    if not payload.tool_ids:
        raise HTTPException(status_code=400, detail="Selecciona al menos una herramienta")
    if payload.from_warehouse_id == payload.to_warehouse_id:
        raise HTTPException(status_code=400, detail="La bodega origen y destino no pueden ser la misma")
    src = await db.tool_warehouses.find_one({"id": payload.from_warehouse_id}, {"_id": 0})
    dst = await db.tool_warehouses.find_one({"id": payload.to_warehouse_id}, {"_id": 0})
    if not src or not dst:
        raise HTTPException(status_code=404, detail="Bodega no encontrada")

    if len(payload.tool_ids) != len(set(payload.tool_ids)):
        raise HTTPException(status_code=400, detail="No repitas una herramienta en el mismo traspaso")

    tools_docs = []
    active_assignments = []
    for tid in payload.tool_ids:
        tool = await db.tools.find_one({"id": tid}, {"_id": 0})
        if not tool:
            raise HTTPException(status_code=404, detail=f"Herramienta no encontrada: {tid}")
        a = await db.tool_assignments.find_one({
            "tool_id": tid, "estado": "Vigente", "warehouse_id": src["id"], "destination_type": "warehouse",
        }, {"_id": 0})
        if not a:
            raise HTTPException(status_code=400, detail=f"{tool.get('tool_id')} no está en la bodega origen")
        tools_docs.append(tool)
        active_assignments.append(a)

    today = datetime.now(timezone.utc).date().isoformat()
    batch_id = str(uuid.uuid4())
    moved = []
    try:
        # Compare-and-swap: si otro usuario ya trasladó una herramienta no avanzar
        # con un origen desactualizado. Revertir los cambios efectuados en este lote.
        for a, tool in zip(active_assignments, tools_docs):
            changed = await db.tool_assignments.update_one(
                {"id": a["id"], "tool_id": tool["id"], "estado": "Vigente",
                 "warehouse_id": src["id"], "destination_type": "warehouse"},
                {"$set": {"estado": "Devuelta", "fecha_devolucion": today,
                          "_returned_by": user["username"], "transfer_batch_id": batch_id}},
            )
            if changed.modified_count != 1:
                raise HTTPException(status_code=409, detail="El inventario cambió. Actualiza el listado antes de trasladar")
            moved.append(a)
            await db.tool_assignments.insert_one({
                "id": str(uuid.uuid4()),
                "tool_id": tool["id"],
                "technician_id": None,
                "warehouse_id": dst["id"],
                "destination_type": "warehouse",
                "batch_id": batch_id,
                "fecha_asignacion": today,
                "fecha_devolucion": None,
                "estado": "Vigente",
                "_created_by": user["username"],
                "source": "transfer",
            })

        creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
        creator_name = (creator.get("name") if creator else None) or user.get("username")
        # Registrar el lote antes de intentar generar PDF o enviar correos.
        await db.tool_transfers.insert_one({
            "id": batch_id,
            "from_warehouse_id": src["id"], "to_warehouse_id": dst["id"],
            "from_ciudad": src.get("ciudad"), "to_ciudad": dst.get("ciudad"),
            "from_warehouse_nombre": src.get("nombre"), "to_warehouse_nombre": dst.get("nombre"),
            "tool_ids": [t["id"] for t in tools_docs],
            "notas": (payload.notas or None), "fecha": today, "pdf_hex": None,
            "created_by": user["username"], "creator_name": creator_name,
            "estado": "Completado",
        })
    except Exception as exc:
        # Compensación para errores de BD antes de registrar el traspaso.
        # No borra asignaciones previas ajenas a este lote.
        try:
            await db.tool_assignments.delete_many({"batch_id": batch_id, "source": "transfer"})
            for a in moved:
                await db.tool_assignments.update_one(
                    {"id": a["id"], "transfer_batch_id": batch_id},
                    {"$set": {"estado": a["estado"], "fecha_devolucion": a.get("fecha_devolucion")},
                     "$unset": {"_returned_by": "", "transfer_batch_id": ""}},
                )
        except Exception:
            logging.exception("Fallo al revertir el lote de traspaso %s; requiere revisión manual", batch_id)
        if isinstance(exc, HTTPException):
            raise
        logging.exception("No fue posible guardar el traspaso %s", batch_id)
        raise HTTPException(503, "No se pudo confirmar el traspaso; consulta el historial antes de reintentar")

    # Fallar aquí NO debe marcar como fallido un movimiento de inventario ya confirmado.
    pdf_ready = False
    try:
        pdf_bytes = _build_assignment_pdf(
            {"from": src, "to": dst}, tools_docs, batch_id, creator_name, kind="transfer",
            title=f"Acta de Traspaso — {src.get('ciudad')} → {dst.get('ciudad')}",
        )
        await db.tool_transfers.update_one({"id": batch_id},
                                           {"$set": {"pdf_hex": pdf_bytes.hex()}})
        pdf_ready = True
    except Exception:
        logging.exception("Traspaso %s completado, pero no se pudo guardar el acta PDF", batch_id)

    # Correos y formato informativo son efectos secundarios. No pueden invalidar
    # un movimiento cuyo inventario e historial ya se guardaron.
    total = sum(_num(t.get("valor")) for t in tools_docs)
    emails_sent, emails_skipped = [], []
    try:
        # Emails: admin + bodega genérica (WAREHOUSE_EMAIL) and both warehouses' emails if present
        tool_rows_html = "".join([
            f'<tr><td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("tool_id") or ""))}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB">{escape(str(t.get("marca") or ""))} {escape(str(t.get("modelo") or ""))}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace">{escape(str(t.get("serie") or "-"))}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #E5E7EB;font-family:monospace;text-align:right">${float(t.get("valor") or 0):,.2f}</td></tr>'
            for t in tools_docs
        ])
        subject = f"Acta de traspaso Bodega {src.get('ciudad')} → Bodega {dst.get('ciudad')} · {len(tools_docs)} herramientas"
        html = (
            '<table role="presentation" width="100%" style="max-width:640px;margin:0 auto;font-family:Arial,sans-serif;background:#ffffff">'
            f'<tr><td style="padding:22px 24px;border-bottom:3px solid #2563EB">'
            f'<h2 style="margin:0;color:#111827">Acta de traspaso entre bodegas</h2>'
            f'<p style="margin:4px 0 0;color:#6B7280;font-size:12px">Enviado por {escape(EMAIL_FROM_NAME)}</p></td></tr>'
            '<tr><td style="padding:18px 24px;color:#111827;font-size:14px">'
            f'<p><strong>Origen:</strong> {escape(str(src.get("nombre") or ""))} — {escape(str(src.get("ciudad") or ""))}</p>'
            f'<p><strong>Destino:</strong> {escape(str(dst.get("nombre") or ""))} — {escape(str(dst.get("ciudad") or ""))}</p>'
            f'<p><strong>Fecha:</strong> {today} · <strong>Autorizado por:</strong> {escape(creator_name)}</p>'
            + (f'<p><strong>Notas:</strong> {escape(str(payload.notas or ""))}</p>' if payload.notas else "")
            + '<table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:12px">'
            '<thead><tr style="background:#111827;color:white">'
            '<th style="padding:6px 8px;text-align:left">ID</th><th style="padding:6px 8px;text-align:left">Herramienta</th>'
            '<th style="padding:6px 8px;text-align:left">Serie</th><th style="padding:6px 8px;text-align:right">Valor</th></tr></thead>'
            f'<tbody>{tool_rows_html}'
            f'<tr><td colspan="3" style="padding:8px;text-align:right;background:#2563EB;color:white;font-weight:bold">TOTAL</td>'
            f'<td style="padding:8px;text-align:right;background:#2563EB;color:white;font-weight:bold;font-family:monospace">${total:,.2f}</td></tr>'
            '</tbody></table>'
            '</td></tr>'
            '<tr><td style="padding:14px 24px;background:#F9FAFB;color:#6B7280;font-size:11px;border-top:1px solid #E5E7EB">'
            f'Este correo fue generado automáticamente por {escape(EMAIL_FROM_NAME)}. Nunca solicitamos contraseñas ni datos de tarjeta por correo.'
            '</td></tr></table>'
        )
        recipients = []
        if src.get("email"): recipients.append(("Bodega Origen", src["email"]))
        if dst.get("email"): recipients.append(("Bodega Destino", dst["email"]))
        if creator and creator.get("email"): recipients.append(("Responsable", creator["email"]))
        generic = os.environ.get("WAREHOUSE_EMAIL")
        if generic and not any(r[1].lower() == generic.lower() for r in recipients):
            recipients.append(("Bodega General", generic))

        # Dedupe by email
        seen = set()
        dedup_recipients = []
        for who, addr in recipients:
            low = (addr or "").lower()
            if not low or low in seen: continue
            seen.add(low)
            dedup_recipients.append((who, addr))

        emails_sent, emails_skipped = [], []
        for who, addr in dedup_recipients:
            try:
                eid = await _send_email(to=addr, subject=subject, html=html)
                emails_sent.append({"tipo": who, "email": addr, "email_id": eid})
            except Exception as e:
                emails_skipped.append({"tipo": who, "email": addr, "error": str(e)})


    except Exception as exc:
        logging.exception("Traspaso %s confirmado; error preparando notificaciones", batch_id)
        emails_skipped.append({"tipo": "Notificaciones", "error": str(exc)})

    return {
        "batch_id": batch_id,
        "traspaso_confirmado": True,
        "pdf_disponible": pdf_ready,
        "total_herramientas": len(tools_docs),
        "valor_total": round(total, 2),
        "from_warehouse": {"id": src["id"], "ciudad": src.get("ciudad")},
        "to_warehouse": {"id": dst["id"], "ciudad": dst.get("ciudad")},
        "emails_enviados": emails_sent,
        "emails_omitidos": emails_skipped,
    }

@api.get("/tools/transfers")
async def list_transfers(user: dict = Depends(get_current_user)):
    docs = await db.tool_transfers.find({}, {"_id": 0, "pdf_hex": 0}).sort("fecha", -1).to_list(2000)
    return docs

@api.get("/tools/transfers/{batch_id}/pdf")
async def get_transfer_pdf(batch_id: str, user: dict = Depends(get_current_user)):
    b = await db.tool_transfers.find_one({"id": batch_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Acta no encontrada")
    pdf_hex = b.get("pdf_hex")
    try:
        pdf_bytes = bytes.fromhex(pdf_hex) if pdf_hex else b""
    except (ValueError, TypeError):
        pdf_bytes = b""
    if not pdf_bytes.startswith(b"%PDF-"):
        # Regenerar actas de lotes registrados aun cuando falló su PDF inicial.
        src = await db.tool_warehouses.find_one({"id": b.get("from_warehouse_id")}, {"_id": 0})
        dst = await db.tool_warehouses.find_one({"id": b.get("to_warehouse_id")}, {"_id": 0})
        if not src or not dst:
            raise HTTPException(503, "No se puede regenerar el acta: faltan bodegas")
        tools_docs = []
        for tid in b.get("tool_ids") or []:
            item = await db.tools.find_one({"id": tid}, {"_id": 0})
            if not item:
                raise HTTPException(503, "No se puede regenerar el acta: falta una herramienta")
            tools_docs.append(item)
        try:
            pdf_hex = _build_assignment_pdf(
                {"from": src, "to": dst}, tools_docs, batch_id,
                b.get("creator_name") or b.get("created_by") or "Sistema",
                kind="transfer",
                title=f"Acta de Traspaso — {b.get('from_ciudad')} → {b.get('to_ciudad')}",
            ).hex()
            pdf_bytes = bytes.fromhex(pdf_hex)
            if not pdf_bytes.startswith(b"%PDF-"):
                raise ValueError("El acta regenerada no es un PDF válido")
            await db.tool_transfers.update_one({"id": batch_id}, {"$set": {"pdf_hex": pdf_hex}})
        except Exception:
            logging.exception("No fue posible regenerar el acta de traspaso %s", batch_id)
            raise HTTPException(503, "El traspaso se realizó; no fue posible generar el PDF. Intenta descargarlo desde el historial")
    from io import BytesIO
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="traspaso_{batch_id[:8]}.pdf"'},
    )

# ============================================================================
# Bulk operations & Warehouse inventory PDF & Technician history
# ============================================================================
@api.post("/tools/tools/bulk-deactivate")
async def bulk_deactivate_tools(payload: BulkDeactivateIn, user: dict = Depends(get_current_user)):
    await _require_resource_edit("her_bajas", user)
    if not payload.tool_ids:
        raise HTTPException(status_code=400, detail="Selecciona al menos una herramienta")
    action = (payload.action or "deactivate").lower()
    if action not in ("deactivate", "reactivate"):
        raise HTTPException(status_code=400, detail="Acción inválida")
    new_estado = "Inactiva" if action == "deactivate" else "Activa"
    reactivar = []
    if new_estado == "Activa":
        reactivar = [t["id"] for t in await db.tools.find({"id": {"$in": payload.tool_ids}, "estado": "Inactiva"}, {"_id": 0, "id": 1}).to_list(5000)]
    res = await db.tools.update_many({"id": {"$in": payload.tool_ids}}, {"$set": {"estado": new_estado}})
    closed = 0
    en_central = await _reactivate_to_central(reactivar, user) if reactivar else 0
    if new_estado == "Inactiva":
        today = datetime.now(timezone.utc).date().isoformat()
        r2 = await db.tool_assignments.update_many(
            {"tool_id": {"$in": payload.tool_ids}, "estado": "Vigente"},
            {"$set": {"estado": "Devuelta", "fecha_devolucion": today, "_returned_by": user["username"]}},
        )
        closed = r2.modified_count
    return {
        "ok": True,
        "matched": res.matched_count,
        "modified": res.modified_count,
        "estado_final": new_estado,
        "assignments_cerradas": closed,
        "enviadas_a_central": en_central,
    }

def _build_inventory_pdf(warehouse: dict, tools_at_wh: list, generated_by: str) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from io import BytesIO

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.5*inch, bottomMargin=0.5*inch, leftMargin=0.6*inch, rightMargin=0.6*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Hred", parent=styles["Heading1"], textColor=colors.HexColor("#0033A0"), spaceAfter=4))
    styles.add(ParagraphStyle(name="Small", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#6B7280")))
    styles.add(ParagraphStyle(name="H2s", parent=styles["Heading2"], textColor=colors.HexColor("#111827"), spaceBefore=14, spaceAfter=4, fontSize=12))

    story = []
    story.append(Paragraph(f"Inventario de Bodega — {escape(str(warehouse.get('ciudad') or '-'))}", styles["Hred"]))
    story.append(Paragraph(
        f"Bodega: <b>{escape(str(warehouse.get('nombre','')))}</b> · Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M')} · Generado por: {escape(str(generated_by or 'Sistema'))}",
        styles["Small"],
    ))
    story.append(Spacer(1, 12))

    total = 0.0
    rows = [["ID", "Marca", "Modelo", "Serie", "F. Compra", "F. Ingreso Bodega", "Valor"]]
    for t in tools_at_wh:
        val = float(t.get("valor") or 0)
        total += val
        rows.append([
            str(t.get("tool_code") or "-"),
            str(t.get("marca") or "-")[:22],
            str(t.get("modelo") or "-")[:22],
            str(t.get("serie") or "-")[:18],
            str(t.get("fecha_compra") or "-")[:10],
            str(t.get("fecha_ingreso") or "-")[:10],
            f"${val:,.2f}",
        ])
    rows.append(["", "", "", "", "", "TOTAL", f"${total:,.2f}"])
    tt = Table(rows, repeatRows=1, colWidths=[0.7*inch, 1.2*inch, 1.2*inch, 1.2*inch, 0.9*inch, 1.1*inch, 0.9*inch])
    tt.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("BACKGROUND", (-2,-1), (-1,-1), colors.HexColor("#0033A0")),
        ("TEXTCOLOR", (-2,-1), (-1,-1), colors.white),
        ("FONTNAME", (-2,-1), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 8.5),
        ("ALIGN", (-1,1), (-1,-1), "RIGHT"),
        ("GRID", (0,0), (-1,-1), 0.4, colors.HexColor("#E5E7EB")),
        ("ROWBACKGROUNDS", (0,1), (-1,-2), [colors.white, colors.HexColor("#F9FAFB")]),
    ]))
    story.append(tt)
    story.append(Spacer(1, 12))
    story.append(Paragraph(f"Total de herramientas: <b>{len(tools_at_wh)}</b>", styles["Normal"]))
    doc.build(story)
    pdf_bytes = buf.getvalue()
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("El generador de inventarios no devolvió un PDF válido")
    return pdf_bytes

@api.get("/tools/warehouses/{warehouse_id}/inventory/pdf")
async def get_warehouse_inventory_pdf(warehouse_id: str, user: dict = Depends(get_current_user)):
    wh = await db.tool_warehouses.find_one({"id": warehouse_id}, {"_id": 0})
    if not wh:
        raise HTTPException(status_code=404, detail="Bodega no encontrada")
    tools_at_wh = await list_tools_at_warehouse(warehouse_id, user)
    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    creator_name = (creator.get("name") if creator else None) or user.get("username")
    try:
        pdf_bytes = _build_inventory_pdf(wh, tools_at_wh, creator_name)
    except Exception:
        logging.exception("No fue posible generar el PDF de inventario de bodega %s", warehouse_id)
        raise HTTPException(status_code=503, detail="No se pudo generar el PDF de inventario. Consulta los registros del servidor.")
    from io import BytesIO
    city_slug = (wh.get("ciudad") or "bodega").lower().replace(" ", "_")
    date_slug = datetime.now().strftime("%Y%m%d")
    filename = f"inventario_{city_slug}_{date_slug}.pdf"
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

async def _get_tech_history(technician_id: str) -> Dict[str, Any]:
    tech = await db.tool_technicians.find_one({"id": technician_id}, {"_id": 0})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    assignments = await db.tool_assignments.find(
        {"technician_id": technician_id},
        {"_id": 0},
    ).sort("fecha_asignacion", -1).to_list(20000)
    enriched = await _enrich_assignments(assignments)
    # Stats
    total_valor = 0.0
    activas = 0
    devueltas = 0
    for a in enriched:
        total_valor += float(a.get("tool_valor") or 0)
        if a.get("estado") == "Vigente":
            activas += 1
        else:
            devueltas += 1
    return {
        "technician": tech,
        "assignments": enriched,
        "stats": {
            "total": len(enriched),
            "activas": activas,
            "devueltas": devueltas,
            "valor_total": round(total_valor, 2),
        },
    }

@api.get("/tools/technicians/{technician_id}/history")
async def technician_history(technician_id: str, user: dict = Depends(get_current_user)):
    return await _get_tech_history(technician_id)

@api.get("/tools/technicians/{technician_id}/history/pdf")
async def technician_history_pdf(technician_id: str, user: dict = Depends(get_current_user)):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from io import BytesIO

    hist = await _get_tech_history(technician_id)
    tech = hist["technician"]
    stats = hist["stats"]

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.5*inch, bottomMargin=0.5*inch, leftMargin=0.6*inch, rightMargin=0.6*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Hred", parent=styles["Heading1"], textColor=colors.HexColor("#0033A0"), spaceAfter=4))
    styles.add(ParagraphStyle(name="Small", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#6B7280")))
    styles.add(ParagraphStyle(name="H2s", parent=styles["Heading2"], textColor=colors.HexColor("#111827"), spaceBefore=12, spaceAfter=4, fontSize=12))

    creator = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    creator_name = (creator.get("name") if creator else None) or user.get("username")

    story = []
    story.extend(_pdf_brand_header("Historial de Herramientas por Técnico", content_width_in=7.3))
    story.append(Paragraph(
        f"Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M')} · Generado por: {escape(creator_name)}",
        styles["Small"],
    ))
    story.append(Spacer(1, 10))

    tech_data = [
        ["Nombre", f"{tech.get('nombre','')} {tech.get('apellido','')}", "Código", tech.get("codigo","-")],
        ["Cédula", tech.get("cedula") or "-", "Ciudad", tech.get("ciudad") or "-"],
        ["Correo", tech.get("email") or "-", "", ""],
    ]
    t = Table(tech_data, colWidths=[1.3*inch, 2.3*inch, 1.1*inch, 2.0*inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (0,-1), colors.HexColor("#F3F4F6")),
        ("BACKGROUND", (2,0), (2,-1), colors.HexColor("#F3F4F6")),
        ("FONTNAME", (0,0), (0,-1), "Helvetica-Bold"),
        ("FONTNAME", (2,0), (2,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#E5E7EB")),
        ("LEFTPADDING", (0,0), (-1,-1), 6), ("RIGHTPADDING", (0,0), (-1,-1), 6),
        ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4),
    ]))
    story.append(t)

    story.append(Paragraph("Resumen", styles["H2s"]))
    kpis = [
        ["Total asignaciones", str(stats["total"])],
        ["Vigentes", str(stats["activas"])],
        ["Devueltas", str(stats["devueltas"])],
        ["Valor total ($)", f"${stats['valor_total']:,.2f}"],
    ]
    tk = Table(kpis, colWidths=[2.5*inch, 2.0*inch])
    tk.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (0,-1), colors.HexColor("#F3F4F6")),
        ("FONTNAME", (0,0), (0,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#E5E7EB")),
        ("ALIGN", (1,0), (1,-1), "RIGHT"),
    ]))
    story.append(tk)

    story.append(Paragraph(f"Detalle de asignaciones ({stats['total']})", styles["H2s"]))
    if not hist["assignments"]:
        story.append(Paragraph("<i>Sin asignaciones registradas.</i>", styles["Normal"]))
    else:
        rows = [["F. Asig.", "F. Dev.", "ID", "Marca / Modelo", "Serie", "Valor", "Estado"]]
        for a in hist["assignments"]:
            rows.append([
                str(a.get("fecha_asignacion") or "-")[:10],
                str(a.get("fecha_devolucion") or "—")[:10],
                a.get("tool_code") or "-",
                (str(a.get("tool_marca") or "-") + " " + str(a.get("tool_modelo") or ""))[:26],
                str(a.get("tool_serie") or "-")[:14],
                f"${float(a.get('tool_valor') or 0):,.2f}",
                str(a.get("estado") or "-")[:12],
            ])
        tab = Table(rows, repeatRows=1, colWidths=[0.85*inch, 0.85*inch, 0.7*inch, 1.9*inch, 1.1*inch, 0.9*inch, 0.9*inch])
        tab.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#111827")),
            ("TEXTCOLOR", (0,0), (-1,0), colors.white),
            ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("GRID", (0,0), (-1,-1), 0.4, colors.HexColor("#E5E7EB")),
            ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#F9FAFB")]),
            ("ALIGN", (5,1), (5,-1), "RIGHT"),
        ]))
        story.append(tab)

    doc.build(story)
    buf.seek(0)
    tech_code = tech.get("codigo") or "tecnico"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="historial_{tech_code}.pdf"'},
    )

# ============================================================================
# MÓDULO GASTOS — Aprobación de Gastos (workflow multi-etapa)
# ============================================================================
import random as _random

REGION_CITIES = {
    "R1": ["QUITO", "AMBATO", "CUENCA", "LOJA", "SANTO DOMINGO", "LA MANA"],
    "R2": ["GUAYAQUIL", "MANTA", "MACHALA", "QUEVEDO", "MILAGRO", "BABAHOYO", "DURAN", "LA LIBERTAD"],
}
ALL_EXPENSE_CITIES = REGION_CITIES["R1"] + REGION_CITIES["R2"]

EXPENSE_ACCOUNTS = [
    ("Agua", "61035001"), ("Alquiler de Vehículo", "61020004"), ("Arriendo Inmuebles", "61020000"),
    ("Combustible y lub", "61040000"), ("Correspondencia", "61085000"), ("Energía Eléctrica", "61035000"),
    ("Fletes", "61025000"), ("Formularios imp", "61045001"), ("Garantías", "61030000"),
    ("Gastos de Viaje Loc", "61015000"), ("Gastos No deducibles", "61175001"), ("Honorarios Not y Reg", "61010002"),
    ("Implem de Seguridad", "61045004"), ("Impuesto vehicular", "61115007"), ("Impuestos y Contrib", "61115002"),
    ("Int Vehic Der Uso", "61160002"), ("Inter Act Der Uso", "61160001"), ("Mat y Sum Directos", "61045007"),
    ("Mat y Sum Indirectos", "61045008"), ("Mat y Sum Repuestos", "61045006"), ("Materiales de Limp", "61045002"),
    ("Programas y Software", "61090002"), ("Rep Mercaderia", "61030001"), ("Rep y mant de Veh", "61080004"),
    ("Rep y mant Edificios", "61080000"), ("Reproceso", "61045005"), ("Seguridad y Vigil", "61085001"),
    ("Servicio de limpieza", "61085002"), ("Servicios bancarios", "61135000"), ("Sum Div y Herram Men", "61045003"),
    ("Suministros de Of", "61045000"), ("Telefonía celular", "61035002"), ("Telefonía fija", "61035005"),
]

# username, name, email, role, region
EXPENSE_SEED_USERS = [
    ("jullaguari", "ULLAGUARI VALAREZO JIMMY FABIAN", "jullaguari@servihogar.com.ec", "coordinador", "R1"),
    ("ambato", "ACOSTA PAZMIÑO MARCELA ALEXANDRA", "ambato@servihogar.com.ec", "lider", "R2"),
    ("tarias", "ARIAS BRAVO TANIA MERCEDES", "tarias@servihogar.com.ec", "coordinador", "R2"),
    ("jelaje", "ELAJE MAYEA JENNIFER DENISSE", "jelaje@indurama.com", "lider", "R1"),
    ("tgranda", "GRANDA TORRES TATIANA ANABELL", "tgranda@servihogar.com.ec", "lider", "R1"),
    ("pmarin", "MARIN TORRES PIEDAD ESTHELA", "pmarin@servihogar.com.ec", "lider", "R2"),
    ("memejia", "MEJIA DAVILA MARIUXI ESTEFANIA", "memejia@indurama.com", "tesorero", None),
    ("gerente", "GERENTE GENERAL", "gerencia@indurama.com", "gerente", None),
]
GENERIC_PASSWORD = "indurama123"

# Estados del flujo
E_PEND_COORD = "pend_coordinador"
E_PEND_PRESUP = "pend_presupuesto"
E_PEND_FACTURA = "pend_factura"
E_PEND_COORD_FINAL = "pend_aprob_coordinador"
E_PEND_GERENCIA = "pend_aprob_gerencia"
E_APROBADO = "aprobado"
E_RECHAZADO = "rechazado"

ESTADO_LABELS = {
    E_PEND_COORD: "Pendiente aprobación coordinador",
    E_PEND_PRESUP: "Pendiente asignación presupuesto",
    E_PEND_FACTURA: "Pendiente carga de factura",
    E_PEND_COORD_FINAL: "Pendiente aprobación final coordinador",
    E_PEND_GERENCIA: "Pendiente aprobación gerencia",
    E_APROBADO: "Aprobado",
    E_RECHAZADO: "Rechazado",
}

# Etiqueta de la etapa (tiempo) que corresponde a cada transición de salida
STAGE_LABELS = {
    E_PEND_COORD: "Aprobación coordinador",
    E_PEND_PRESUP: "Asignación presupuesto",
    E_PEND_FACTURA: "Carga de factura",
    E_PEND_COORD_FINAL: "Aprobación final coordinador",
    E_PEND_GERENCIA: "Aprobación gerencia",
}


async def _migrate_unify_tecnicos():
    """Unifica técnicos: (1) documento=username en usuarios sin documento,
    (2) migra tool_technicians a usuarios rol 'tecnico' (mismo id),
    (3) migra conductores a usuarios rol 'tecnico'. Idempotente."""
    try:
        # (1) documento por defecto = username
        await db.users.update_many(
            {"$or": [{"documento": {"$exists": False}}, {"documento": None}]},
            [{"$set": {"documento": "$username"}}],
        )
    except Exception:
        # Fallback si la versión de Mongo no soporta pipeline update
        async for u in db.users.find({"$or": [{"documento": {"$exists": False}}, {"documento": None}]}, {"username": 1, "id": 1}):
            await db.users.update_one({"id": u["id"]}, {"$set": {"documento": u.get("username")}})

    def _norm_user(s):
        return str(s or "").lower().strip().replace(" ", "")

    # (2) tool_technicians -> usuarios (reutiliza id para no romper asignaciones)
    techs = await db.tool_technicians.find({}, {"_id": 0}).to_list(20000)
    for t in techs:
        if not t.get("id"):
            continue
        if await db.users.find_one({"id": t["id"]}):
            continue
        codigo = t.get("codigo") or t.get("cedula") or t["id"][:8]
        username = _norm_user(codigo)
        # evitar choque de username
        if await db.users.find_one({"username": username}):
            username = f"{username}-{t['id'][:4]}"
        name = f"{(t.get('nombre') or '').strip()} {(t.get('apellido') or '').strip()}".strip() or codigo
        await db.users.insert_one({
            "id": t["id"],
            "username": username,
            "documento": str(codigo),
            "name": name,
            "email": t.get("email"),
            "role": "tecnico",
            "ciudad": t.get("ciudad"),
            "region": None,
            "password_hash": hash_password(GENERIC_PASSWORD),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

    # (3) conductores -> usuarios rol tecnico (+ espejo tool_technicians)
    conductores = await db.conductores.find({}, {"_id": 0}).to_list(20000)
    for c in conductores:
        doc_id = str(c.get("Doc Identidad") or "").strip()
        nombre = str(c.get("Conductor") or "").strip()
        if not nombre and not doc_id:
            continue
        username = _norm_user(doc_id or nombre)
        if not username:
            continue
        if await db.users.find_one({"username": username}):
            continue
        u = {
            "id": str(uuid.uuid4()),
            "username": username,
            "documento": doc_id or username,
            "name": nombre or doc_id,
            "email": (str(c.get("Correo") or "").strip() or None),
            "role": "tecnico",
            "ciudad": None,
            "region": None,
            "password_hash": hash_password(GENERIC_PASSWORD),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.users.insert_one(u)
        await _sync_tecnico_mirror(u)



async def _seed_expenses_module():
    # Cuentas contables
    if await db.expense_accounts.count_documents({}) == 0:
        await db.expense_accounts.insert_many([
            {"id": str(uuid.uuid4()), "nombre": n, "codigo": c} for n, c in EXPENSE_ACCOUNTS
        ])
    # Usuarios del flujo
    rnd = _random.Random(42)
    for username, name, email, role, region in EXPENSE_SEED_USERS:
        if await db.users.find_one({"username": username}):
            continue
        if region in REGION_CITIES:
            ciudad = rnd.choice(REGION_CITIES[region])
        else:
            ciudad = rnd.choice(ALL_EXPENSE_CITIES)
        await db.users.insert_one({
            "id": str(uuid.uuid4()),
            "username": username,
            "name": name,
            "email": email,
            "role": role,
            "region": region,
            "ciudad": ciudad,
            "password_hash": hash_password(GENERIC_PASSWORD),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    await db.expenses.create_index("id", unique=True)




APP_BASE_URL = os.environ.get("APP_BASE_URL", "").rstrip("/")


def _expense_pdf_link(exp_id: str) -> Optional[str]:
    if not APP_BASE_URL:
        return None
    tok = jwt.encode(
        {"exp_id": exp_id, "type": "expense_pdf", "exp": datetime.now(timezone.utc) + timedelta(days=14)},
        JWT_SECRET, algorithm=JWT_ALG,
    )
    return f"{APP_BASE_URL}/api/expenses/pdf/download?token={tok}"


def _fmt_money(v):
    try:
        return f"${float(v):,.2f}"
    except Exception:
        return "—"


def _expense_email_html(exp: dict, titulo: str, mensaje: str, pdf_link: Optional[str]) -> str:
    rows = [
        ("N° Solicitud", exp.get("numero")),
        ("Estado", ESTADO_LABELS.get(exp.get("estado"), exp.get("estado"))),
        ("Solicitante", exp.get("solicitante_nombre")),
        ("Ciudad / Región", f"{exp.get('ciudad') or '—'} / {exp.get('region') or '—'}"),
        ("Cuenta / Categoría", f"{exp.get('cuenta_nombre')} ({exp.get('cuenta_codigo')})"),
        ("Proveedor", exp.get("proveedor")),
        ("Fecha solicitud", exp.get("fecha")),
        ("Monto cotización", _fmt_money(exp.get("monto"))),
        ("¿Requiere presupuesto?", "Sí" if exp.get("necesita_presupuesto") else "No"),
    ]
    if exp.get("presupuesto_asignado"):
        rows.append(("Presupuesto asignado", _fmt_money(exp.get("presupuesto_monto"))))
    if exp.get("monto_factura") is not None:
        rows.append(("Monto factura", _fmt_money(exp.get("monto_factura"))))
        rows.append(("N° SOLPED", exp.get("numero_solped")))
    if exp.get("estado") == E_RECHAZADO and exp.get("rechazo_motivo"):
        rows.append(("Motivo de rechazo", exp.get("rechazo_motivo")))

    tr = "".join(
        f'<tr><td style="padding:6px 10px;color:#6B7280;font-size:13px;border-bottom:1px solid #EEE">{escape(str(k))}</td>'
        f'<td style="padding:6px 10px;color:#111827;font-size:13px;font-weight:600;border-bottom:1px solid #EEE">{escape(str(v if v is not None else "—"))}</td></tr>'
        for k, v in rows
    )
    boton = ""
    if pdf_link:
        boton = (
            f'<tr><td colspan="2" style="padding:18px 10px 4px"><a href="{escape(pdf_link)}" '
            f'style="display:inline-block;background:#0033A0;color:#fff;text-decoration:none;'
            f'padding:10px 18px;border-radius:6px;font-size:13px;font-weight:600">Descargar PDF de la solicitud</a>'
            f'<div style="color:#9CA3AF;font-size:11px;margin-top:6px">El enlace es válido por 14 días.</div></td></tr>'
        )
    return (
        f'<table role="presentation" width="100%" style="max-width:600px;margin:0 auto;'
        f'font-family:Arial,Helvetica,sans-serif"><tr><td style="padding:24px">'
        f'<div style="background:#111827;color:#fff;padding:16px 20px;border-radius:8px 8px 0 0">'
        f'<div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;opacity:.7">Gastos · {escape(EMAIL_FROM_NAME)}</div>'
        f'<div style="font-size:18px;font-weight:700;margin-top:4px">{escape(titulo)}</div></div>'
        f'<div style="border:1px solid #E5E7EB;border-top:none;border-radius:0 0 8px 8px;padding:20px">'
        f'<p style="color:#374151;font-size:14px;margin:0 0 14px">{escape(mensaje)}</p>'
        f'<table role="presentation" width="100%" style="border-collapse:collapse">{tr}{boton}</table>'
        f'<p style="margin:18px 0 0;color:#9CA3AF;font-size:12px">Este mensaje fue generado automáticamente por '
        f'{escape(EMAIL_FROM_NAME)}. No respondas con contraseñas ni datos sensibles.</p>'
        f'</div></td></tr></table>'
    )


async def _emails_by_role(role: str, region: Optional[str] = None) -> list:
    q = {"role": role}
    if region:
        q["region"] = region
    users = await db.users.find(q, {"email": 1, "_id": 0}).to_list(500)
    return [u.get("email") for u in users if u.get("email")]


async def _email_of_username(username: Optional[str]) -> Optional[str]:
    if not username:
        return None
    u = await db.users.find_one({"username": username}, {"email": 1, "_id": 0})
    return (u or {}).get("email")


async def _send_expense_emails(exp: dict, recipients: list, titulo: str, mensaje: str):
    """Envía un correo (con enlace al PDF) a cada destinatario único. No bloquea el flujo."""
    seen = set()
    pdf_link = _expense_pdf_link(exp.get("id"))
    for to in recipients:
        if not to or to in seen:
            continue
        seen.add(to)
        try:
            html = _expense_email_html(exp, titulo, mensaje, pdf_link)
            await _send_email(to=to, subject=f"{titulo} · {exp.get('numero')}", html=html)
        except Exception as e:
            logging.info(f"[expenses] email skip {to}: {e}")


async def _notify_expense_stage(exp: dict, event: str, actor_username: Optional[str]):
    """Notifica al actor y a quien corresponde según el evento del flujo."""
    try:
        solicitante = await _email_of_username(exp.get("solicitante_username"))
        actor = await _email_of_username(actor_username)
        region = exp.get("region")
        coords = await _emails_by_role("coordinador", region)
        tesoreros = await _emails_by_role("tesorero")
        gerentes = await _emails_by_role("gerente")
        num = exp.get("numero")

        if event == "creada":
            await _send_expense_emails(exp, [actor] + coords,
                f"Nueva solicitud de gasto", f"Se registró la solicitud {num} y está pendiente de aprobación del coordinador.")
        elif event == "coord_aprobada":
            if exp.get("estado") == E_PEND_PRESUP:
                await _send_expense_emails(exp, [actor, solicitante] + tesoreros,
                    "Solicitud aprobada por coordinador", f"La solicitud {num} fue aprobada y pasa a asignación de presupuesto (tesorería).")
            else:
                await _send_expense_emails(exp, [actor, solicitante],
                    "Solicitud aprobada por coordinador", f"La solicitud {num} fue aprobada. El solicitante debe cargar la factura.")
        elif event == "coord_rechazada":
            await _send_expense_emails(exp, [actor, solicitante],
                "Solicitud rechazada", f"La solicitud {num} fue rechazada por el coordinador.")
        elif event == "presupuesto_asignado":
            await _send_expense_emails(exp, [actor, solicitante],
                "Presupuesto asignado", f"Se asignó el presupuesto de la solicitud {num}. El solicitante ya puede cargar la factura.")
        elif event == "factura_cargada":
            await _send_expense_emails(exp, [actor] + coords,
                "Factura cargada", f"El solicitante cargó la factura de {num}. El coordinador debe comparar cotización vs factura.")
        elif event == "coordfinal_aprobada":
            await _send_expense_emails(exp, [actor, solicitante] + gerentes,
                "Enviada a aprobación de gerencia", f"La solicitud {num} fue validada por el coordinador y pasa a aprobación de gerencia.")
        elif event == "coordfinal_rechazada":
            await _send_expense_emails(exp, [actor, solicitante],
                "Solicitud rechazada", f"La solicitud {num} fue rechazada por el coordinador en la comparación cotización/factura.")
        elif event == "gerencia_aprobada":
            await _send_expense_emails(exp, [actor, solicitante] + coords,
                "Solicitud APROBADA por gerencia", f"La solicitud {num} fue aprobada por gerencia. Proceso completo.")
        elif event == "gerencia_rechazada":
            await _send_expense_emails(exp, [actor, solicitante],
                "Solicitud rechazada por gerencia", f"La solicitud {num} fue rechazada por gerencia.")
    except Exception as e:
        logging.info(f"[expenses] notify skip: {e}")


def _expense_scope_query(user: dict) -> Optional[dict]:
    """Devuelve el filtro Mongo según el rol. None = ver todo."""
    role = user.get("role")
    if role in ("admin", "gerente", "tesorero"):
        return {}
    if role == "coordinador":
        return {"region": user.get("region")}
    # lider / user -> solo propios
    return {"solicitante_id": user.get("id")}


def _public_expense(exp: dict) -> dict:
    exp = dict(exp)
    exp.pop("_id", None)
    exp["estado_label"] = ESTADO_LABELS.get(exp.get("estado"), exp.get("estado"))
    return exp


class ExpenseCreate(BaseModel):
    cuenta_codigo: str
    proveedor: str
    fecha: str  # ISO date de la solicitud/gasto estimado
    monto: float
    necesita_presupuesto: bool = False
    url_cotizacion: Optional[str] = None
    descripcion: Optional[str] = None
    ciudad: Optional[str] = None  # solo admin puede fijarla; caso contrario la del usuario


class DecisionIn(BaseModel):
    decision: str  # 'aprobar' | 'rechazar'
    comentario: Optional[str] = None


class BudgetIn(BaseModel):
    monto_presupuesto: Optional[float] = None
    comentario: Optional[str] = None


class InvoiceIn(BaseModel):
    url_factura: str
    numero_solped: str
    fecha_gasto: str
    monto_factura: float


@api.get("/expenses/meta")
async def expenses_meta(user: dict = Depends(get_current_user)):
    accounts = await db.expense_accounts.find({}, {"_id": 0}).sort("nombre", 1).to_list(500)
    regions, cities = await catalog_lists(db)
    region_map = {g["nombre"]: [c["nombre"] for c in cities if c.get("region_id") == g["id"]] for g in regions}
    return {
        "accounts": accounts,
        "regions": region_map,
        "cities": [c["nombre"] for c in cities],
        "estados": ESTADO_LABELS,
    }


class AccountIn(BaseModel):
    nombre: str
    codigo: str


@api.get("/expense-accounts")
async def list_expense_accounts(user: dict = Depends(require_admin)):
    return await db.expense_accounts.find({}, {"_id": 0}).sort("nombre", 1).to_list(1000)


@api.post("/expense-accounts")
async def create_expense_account(payload: AccountIn, user: dict = Depends(require_admin)):
    nombre = (payload.nombre or "").strip()
    codigo = (payload.codigo or "").strip()
    if not nombre or not codigo:
        raise HTTPException(status_code=400, detail="La descripción y el código son obligatorios")
    if await db.expense_accounts.find_one({"codigo": codigo}):
        raise HTTPException(status_code=400, detail=f"Ya existe una cuenta con el código {codigo}")
    doc = {"id": str(uuid.uuid4()), "nombre": nombre, "codigo": codigo}
    await db.expense_accounts.insert_one(dict(doc))
    return doc


@api.patch("/expense-accounts/{account_id}")
async def update_expense_account(account_id: str, payload: AccountIn, user: dict = Depends(require_admin)):
    acc = await db.expense_accounts.find_one({"id": account_id})
    if not acc:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")
    nombre = (payload.nombre or "").strip()
    codigo = (payload.codigo or "").strip()
    if not nombre or not codigo:
        raise HTTPException(status_code=400, detail="La descripción y el código son obligatorios")
    if await db.expense_accounts.find_one({"codigo": codigo, "id": {"$ne": account_id}}):
        raise HTTPException(status_code=400, detail=f"Ya existe otra cuenta con el código {codigo}")
    await db.expense_accounts.update_one({"id": account_id}, {"$set": {"nombre": nombre, "codigo": codigo}})
    return {"id": account_id, "nombre": nombre, "codigo": codigo}


@api.delete("/expense-accounts/{account_id}")
async def delete_expense_account(account_id: str, user: dict = Depends(require_admin)):
    res = await db.expense_accounts.delete_one({"id": account_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")
    return {"ok": True}


@api.post("/expenses")
async def create_expense(payload: ExpenseCreate, user: dict = Depends(get_current_user)):
    await _require_resource_edit("gas_solicitudes", user)
    if user.get("role") not in ("lider", "admin", "user"):
        raise HTTPException(status_code=403, detail="Solo el usuario líder puede crear solicitudes")
    acc = await db.expense_accounts.find_one({"codigo": payload.cuenta_codigo}, {"_id": 0})
    if not acc:
        raise HTTPException(status_code=400, detail="Cuenta contable inválida")
    # Ciudad / región
    if user.get("role") == "admin" and payload.ciudad:
        ciudad = payload.ciudad.strip().upper()
    else:
        ciudad = (user.get("ciudad") or "").strip().upper() or None
    if not ciudad:
        raise HTTPException(status_code=400, detail="El usuario no tiene ciudad asignada")
    region = user.get("region") or await catalog_region_of_city(db, ciudad)

    # Numero secuencial
    last = await db.expenses.find_one({}, sort=[("seq", -1)])
    seq = (last.get("seq", 0) + 1) if last else 1
    now = datetime.now(timezone.utc).isoformat()
    estado = E_PEND_COORD
    doc = {
        "id": str(uuid.uuid4()),
        "seq": seq,
        "numero": f"SG-{seq:04d}",
        "solicitante_id": user.get("id"),
        "solicitante_nombre": user.get("name"),
        "solicitante_username": user.get("username"),
        "ciudad": ciudad,
        "region": region,
        "cuenta_codigo": acc["codigo"],
        "cuenta_nombre": acc["nombre"],
        "proveedor": payload.proveedor.strip(),
        "fecha": payload.fecha,
        "monto": round(float(payload.monto), 2),
        "necesita_presupuesto": bool(payload.necesita_presupuesto),
        "url_cotizacion": (payload.url_cotizacion or "").strip() or None,
        "descripcion": (payload.descripcion or "").strip() or None,
        "estado": estado,
        # etapas
        "presupuesto_asignado": False,
        "presupuesto_monto": None,
        "presupuesto_by": None,
        "presupuesto_fecha": None,
        "presupuesto_comentario": None,
        "url_factura": None,
        "numero_solped": None,
        "fecha_gasto": None,
        "monto_factura": None,
        "coord_final_by": None,
        "coord_final_fecha": None,
        "coord_final_comentario": None,
        "gerente_by": None,
        "gerente_fecha": None,
        "gerente_comentario": None,
        "rechazo_motivo": None,
        "rechazado_por": None,
        "rechazado_etapa": None,
        "created_at": now,
        "updated_at": now,
        "history": [
            {"estado": estado, "accion": "creada", "usuario": user.get("username"), "at": now, "comentario": None},
        ],
    }
    await db.expenses.insert_one(doc)
    await _notify_expense_stage(doc, "creada", user.get("username"))
    return _public_expense(doc)


@api.get("/expenses")
async def list_expenses(
    estado: Optional[str] = None,
    ciudad: Optional[str] = None,
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    q = _expense_scope_query(user)
    if q is None:
        q = {}
    if estado:
        q["estado"] = estado
    if ciudad:
        q["ciudad"] = ciudad.strip().upper()
    docs = await db.expenses.find(q, {"_id": 0}).sort("seq", -1).to_list(5000)
    # Filtro por fecha de solicitud
    def _in_range(d):
        f = d.get("fecha") or d.get("created_at") or ""
        f = str(f)[:10]
        if desde and f < desde:
            return False
        if hasta and f > hasta:
            return False
        return True
    docs = [_public_expense(d) for d in docs if _in_range(d)]
    return docs


# Estados pendientes que requieren acción de cada rol
ROLE_PENDING_ESTADOS = {
    "coordinador": [E_PEND_COORD, E_PEND_COORD_FINAL],
    "tesorero": [E_PEND_PRESUP],
    "gerente": [E_PEND_GERENCIA],
    "lider": [E_PEND_FACTURA],
    "user": [E_PEND_FACTURA],
    "admin": [E_PEND_COORD, E_PEND_PRESUP, E_PEND_FACTURA, E_PEND_COORD_FINAL, E_PEND_GERENCIA],
}


@api.get("/expenses/alerts")
async def expenses_alerts(user: dict = Depends(get_current_user)):
    """Solicitudes pendientes de la autorización/acción del usuario actual, según su rol
    y alcance (región para coordinador, propias para líder). Devuelve conteo + items."""
    estados = ROLE_PENDING_ESTADOS.get(user.get("role"), [])
    if not estados:
        return {"count": 0, "items": []}
    q = dict(_expense_scope_query(user) or {})
    q["estado"] = {"$in": estados}
    docs = await db.expenses.find(q, {"_id": 0}).sort("seq", -1).to_list(2000)
    return {"count": len(docs), "items": [_public_expense(d) for d in docs]}


@api.get("/expenses/dashboard")
async def expenses_dashboard(
    ciudad: Optional[str] = None,
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    q = _expense_scope_query(user) or {}
    if ciudad:
        q["ciudad"] = ciudad.strip().upper()
    docs = await db.expenses.find(q, {"_id": 0}).to_list(10000)

    def _in_range(d):
        f = str(d.get("fecha") or d.get("created_at") or "")[:10]
        if desde and f < desde:
            return False
        if hasta and f > hasta:
            return False
        return True
    docs = [d for d in docs if _in_range(d)]

    monto_total = 0.0
    monto_aprobado = 0.0
    aprobados = rechazados = pendientes = 0
    por_categoria: Dict[str, Dict[str, Any]] = {}
    por_ciudad: Dict[str, Dict[str, Any]] = {}
    por_estado: Dict[str, int] = {}
    # tiempos por etapa
    stage_acc: Dict[str, Dict[str, float]] = {}

    for d in docs:
        m = float(d.get("monto") or 0)
        monto_total += m
        est = d.get("estado")
        por_estado[est] = por_estado.get(est, 0) + 1
        if est == E_APROBADO:
            aprobados += 1
            monto_aprobado += float(d.get("monto_factura") or d.get("monto") or 0)
        elif est == E_RECHAZADO:
            rechazados += 1
        else:
            pendientes += 1

        cat = d.get("cuenta_nombre") or "Sin categoría"
        pc = por_categoria.setdefault(cat, {"categoria": cat, "monto": 0.0, "count": 0})
        pc["monto"] += m
        pc["count"] += 1

        ci = d.get("ciudad") or "Sin ciudad"
        cc = por_ciudad.setdefault(ci, {"ciudad": ci, "monto": 0.0, "count": 0, "aprobados": 0, "rechazados": 0})
        cc["monto"] += m
        cc["count"] += 1
        if est == E_APROBADO:
            cc["aprobados"] += 1
        elif est == E_RECHAZADO:
            cc["rechazados"] += 1

        # tiempos entre transiciones de history
        hist = sorted(d.get("history") or [], key=lambda h: h.get("at") or "")
        for i in range(len(hist) - 1):
            frm = hist[i]
            to = hist[i + 1]
            label = STAGE_LABELS.get(frm.get("estado"))
            if not label:
                continue
            try:
                t0 = datetime.fromisoformat(frm.get("at"))
                t1 = datetime.fromisoformat(to.get("at"))
                hours = (t1 - t0).total_seconds() / 3600.0
            except Exception:
                continue
            if hours < 0:
                continue
            sa = stage_acc.setdefault(label, {"horas": 0.0, "count": 0})
            sa["horas"] += hours
            sa["count"] += 1

    tiempos_etapa = [
        {"etapa": lbl, "promedio_horas": round(v["horas"] / v["count"], 2) if v["count"] else 0, "count": v["count"]}
        for lbl, v in stage_acc.items()
    ]
    # ordenar por el orden lógico del flujo
    order = list(STAGE_LABELS.values())
    tiempos_etapa.sort(key=lambda x: order.index(x["etapa"]) if x["etapa"] in order else 99)

    return {
        "kpis": {
            "total": len(docs),
            "monto_total": round(monto_total, 2),
            "monto_aprobado": round(monto_aprobado, 2),
            "aprobados": aprobados,
            "rechazados": rechazados,
            "pendientes": pendientes,
        },
        "por_categoria": sorted(por_categoria.values(), key=lambda x: -x["monto"]),
        "por_ciudad": sorted(por_ciudad.values(), key=lambda x: -x["monto"]),
        "por_estado": [{"estado": k, "label": ESTADO_LABELS.get(k, k), "count": v} for k, v in por_estado.items()],
        "tiempos_etapa": tiempos_etapa,
    }

@api.get("/expenses/export")
async def export_expenses(
    ciudad: Optional[str] = None,
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    """Exporta a Excel las solicitudes (scope por rol) filtrando por ciudad y fecha de creación."""
    q = _expense_scope_query(user) or {}
    if ciudad:
        q["ciudad"] = ciudad.strip().upper()
    docs = await db.expenses.find(q, {"_id": 0}).sort("seq", 1).to_list(20000)

    def _in_range(d):
        f = str(d.get("created_at") or "")[:10]
        if desde and f < desde:
            return False
        if hasta and f > hasta:
            return False
        return True
    docs = [d for d in docs if _in_range(d)]

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    import io

    wb = Workbook()
    ws = wb.active
    ws.title = "Solicitudes"
    headers = [
        "N°", "Estado", "Solicitante", "Ciudad", "Región", "Cuenta código", "Cuenta / Categoría",
        "Proveedor", "Fecha solicitud", "Monto cotización", "¿Requiere presupuesto?",
        "Presupuesto asignado", "Monto presupuesto", "Asignado por",
        "URL cotización", "URL factura", "N° SOLPED", "Fecha gasto", "Monto factura", "Diferencia (fact-cot)",
        "Aprob. coordinador", "Aprob. gerencia", "Etapa rechazo", "Motivo rechazo", "Fecha creación",
    ]
    ws.append(headers)
    header_fill = PatternFill("solid", fgColor="111827")
    for col, _ in enumerate(headers, 1):
        c = ws.cell(row=1, column=col)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center")

    def _num(v):
        try:
            return round(float(v), 2)
        except Exception:
            return None

    for d in docs:
        dif = None
        if d.get("monto_factura") is not None:
            try:
                dif = round(float(d.get("monto_factura") or 0) - float(d.get("monto") or 0), 2)
            except Exception:
                dif = None
        ws.append([
            d.get("numero"),
            ESTADO_LABELS.get(d.get("estado"), d.get("estado")),
            d.get("solicitante_nombre"),
            d.get("ciudad"),
            d.get("region"),
            d.get("cuenta_codigo"),
            d.get("cuenta_nombre"),
            d.get("proveedor"),
            d.get("fecha"),
            _num(d.get("monto")),
            "Sí" if d.get("necesita_presupuesto") else "No",
            "Sí" if d.get("presupuesto_asignado") else "No",
            _num(d.get("presupuesto_monto")),
            d.get("presupuesto_by"),
            d.get("url_cotizacion"),
            d.get("url_factura"),
            d.get("numero_solped"),
            d.get("fecha_gasto"),
            _num(d.get("monto_factura")),
            dif,
            d.get("coord_final_by"),
            d.get("gerente_by"),
            d.get("rechazado_etapa"),
            d.get("rechazo_motivo"),
            str(d.get("created_at") or "")[:19].replace("T", " "),
        ])

    # ancho de columnas
    widths = [10, 26, 26, 14, 8, 14, 24, 22, 14, 16, 16, 16, 16, 16, 30, 30, 14, 14, 14, 16, 18, 18, 22, 30, 20]
    from openpyxl.utils import get_column_letter
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"gastos_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )




async def _get_expense_or_404(expense_id: str, user: dict) -> dict:
    exp = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    if not exp:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    # scope check
    q = _expense_scope_query(user)
    if q:
        if "region" in q and exp.get("region") != q["region"]:
            raise HTTPException(status_code=403, detail="Fuera de tu región")
        if "solicitante_id" in q and exp.get("solicitante_id") != q["solicitante_id"]:
            raise HTTPException(status_code=403, detail="Sin acceso a esta solicitud")
    return exp


@api.get("/expenses/{expense_id}")
async def get_expense(expense_id: str, user: dict = Depends(get_current_user)):
    exp = await _get_expense_or_404(expense_id, user)
    return _public_expense(exp)


def _push_history(update_set: dict, exp: dict, estado: str, accion: str, username: str, comentario: Optional[str]):
    now = datetime.now(timezone.utc).isoformat()
    update_set["estado"] = estado
    update_set["updated_at"] = now
    hist = exp.get("history") or []
    hist.append({"estado": estado, "accion": accion, "usuario": username, "at": now, "comentario": comentario})
    update_set["history"] = hist
    return now


@api.post("/expenses/{expense_id}/coordinator-decision")
async def coordinator_decision(expense_id: str, payload: DecisionIn, user: dict = Depends(get_current_user)):
    if user.get("role") not in ("coordinador", "admin"):
        raise HTTPException(status_code=403, detail="Requiere rol coordinador")
    exp = await _get_expense_or_404(expense_id, user)
    if exp.get("estado") != E_PEND_COORD:
        raise HTTPException(status_code=400, detail="La solicitud no está pendiente de aprobación del coordinador")
    upd: Dict[str, Any] = {}
    if payload.decision == "rechazar":
        _push_history(upd, exp, E_RECHAZADO, "rechazada_coordinador", user.get("username"), payload.comentario)
        upd.update({"rechazo_motivo": payload.comentario, "rechazado_por": user.get("username"), "rechazado_etapa": "Aprobación coordinador"})
        await db.expenses.update_one({"id": expense_id}, {"$set": upd})
        updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
        await _notify_expense_stage(updated, "coord_rechazada", user.get("username"))
        return {"ok": True, "estado": E_RECHAZADO}
    elif payload.decision == "aprobar":
        nuevo = E_PEND_PRESUP if exp.get("necesita_presupuesto") else E_PEND_FACTURA
        _push_history(upd, exp, nuevo, "aprobada_coordinador", user.get("username"), payload.comentario)
        await db.expenses.update_one({"id": expense_id}, {"$set": upd})
        updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
        await _notify_expense_stage(updated, "coord_aprobada", user.get("username"))
        return {"ok": True, "estado": nuevo}
    raise HTTPException(status_code=400, detail="Decisión inválida")


@api.post("/expenses/{expense_id}/assign-budget")
async def assign_budget(expense_id: str, payload: BudgetIn, user: dict = Depends(get_current_user)):
    if user.get("role") not in ("tesorero", "admin"):
        raise HTTPException(status_code=403, detail="Requiere rol tesorero")
    exp = await _get_expense_or_404(expense_id, user)
    if exp.get("estado") != E_PEND_PRESUP:
        raise HTTPException(status_code=400, detail="La solicitud no está pendiente de asignación de presupuesto")
    now = datetime.now(timezone.utc).isoformat()
    upd: Dict[str, Any] = {
        "presupuesto_asignado": True,
        "presupuesto_monto": round(float(payload.monto_presupuesto), 2) if payload.monto_presupuesto is not None else exp.get("monto"),
        "presupuesto_by": user.get("username"),
        "presupuesto_fecha": now,
        "presupuesto_comentario": payload.comentario,
    }
    _push_history(upd, exp, E_PEND_FACTURA, "presupuesto_asignado", user.get("username"), payload.comentario)
    await db.expenses.update_one({"id": expense_id}, {"$set": upd})
    updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    await _notify_expense_stage(updated, "presupuesto_asignado", user.get("username"))
    return {"ok": True, "estado": E_PEND_FACTURA}


@api.post("/expenses/{expense_id}/invoice")
async def upload_invoice(expense_id: str, payload: InvoiceIn, user: dict = Depends(get_current_user)):
    exp = await _get_expense_or_404(expense_id, user)
    if user.get("role") not in ("admin",) and exp.get("solicitante_id") != user.get("id"):
        raise HTTPException(status_code=403, detail="Solo el solicitante puede cargar la factura")
    if exp.get("estado") != E_PEND_FACTURA:
        raise HTTPException(status_code=400, detail="La solicitud no está en etapa de carga de factura")
    upd: Dict[str, Any] = {
        "url_factura": payload.url_factura.strip(),
        "numero_solped": payload.numero_solped.strip(),
        "fecha_gasto": payload.fecha_gasto,
        "monto_factura": round(float(payload.monto_factura), 2),
    }
    _push_history(upd, exp, E_PEND_COORD_FINAL, "factura_cargada", user.get("username"), None)
    await db.expenses.update_one({"id": expense_id}, {"$set": upd})
    updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    await _notify_expense_stage(updated, "factura_cargada", user.get("username"))
    return {"ok": True, "estado": E_PEND_COORD_FINAL}


@api.post("/expenses/{expense_id}/coordinator-final")
async def coordinator_final(expense_id: str, payload: DecisionIn, user: dict = Depends(get_current_user)):
    if user.get("role") not in ("coordinador", "admin"):
        raise HTTPException(status_code=403, detail="Requiere rol coordinador")
    exp = await _get_expense_or_404(expense_id, user)
    if exp.get("estado") != E_PEND_COORD_FINAL:
        raise HTTPException(status_code=400, detail="La solicitud no está pendiente de aprobación final del coordinador")
    now = datetime.now(timezone.utc).isoformat()
    upd: Dict[str, Any] = {"coord_final_by": user.get("username"), "coord_final_fecha": now, "coord_final_comentario": payload.comentario}
    if payload.decision == "rechazar":
        _push_history(upd, exp, E_RECHAZADO, "rechazada_coordinador_final", user.get("username"), payload.comentario)
        upd.update({"rechazo_motivo": payload.comentario, "rechazado_por": user.get("username"), "rechazado_etapa": "Aprobación final coordinador"})
        await db.expenses.update_one({"id": expense_id}, {"$set": upd})
        updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
        await _notify_expense_stage(updated, "coordfinal_rechazada", user.get("username"))
        return {"ok": True, "estado": E_RECHAZADO}
    elif payload.decision == "aprobar":
        _push_history(upd, exp, E_PEND_GERENCIA, "aprobada_coordinador_final", user.get("username"), payload.comentario)
        await db.expenses.update_one({"id": expense_id}, {"$set": upd})
        updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
        await _notify_expense_stage(updated, "coordfinal_aprobada", user.get("username"))
        return {"ok": True, "estado": E_PEND_GERENCIA}
    raise HTTPException(status_code=400, detail="Decisión inválida")


@api.post("/expenses/{expense_id}/manager-decision")
async def manager_decision(expense_id: str, payload: DecisionIn, user: dict = Depends(get_current_user)):
    if user.get("role") not in ("gerente", "admin"):
        raise HTTPException(status_code=403, detail="Requiere rol gerente")
    exp = await _get_expense_or_404(expense_id, user)
    if exp.get("estado") != E_PEND_GERENCIA:
        raise HTTPException(status_code=400, detail="La solicitud no está pendiente de aprobación de gerencia")
    now = datetime.now(timezone.utc).isoformat()
    upd: Dict[str, Any] = {"gerente_by": user.get("username"), "gerente_fecha": now, "gerente_comentario": payload.comentario}
    if payload.decision == "rechazar":
        _push_history(upd, exp, E_RECHAZADO, "rechazada_gerencia", user.get("username"), payload.comentario)
        upd.update({"rechazo_motivo": payload.comentario, "rechazado_por": user.get("username"), "rechazado_etapa": "Aprobación gerencia"})
        await db.expenses.update_one({"id": expense_id}, {"$set": upd})
        updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
        await _notify_expense_stage(updated, "gerencia_rechazada", user.get("username"))
        return {"ok": True, "estado": E_RECHAZADO}
    elif payload.decision == "aprobar":
        _push_history(upd, exp, E_APROBADO, "aprobada_gerencia", user.get("username"), payload.comentario)
        await db.expenses.update_one({"id": expense_id}, {"$set": upd})
        updated = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
        await _notify_expense_stage(updated, "gerencia_aprobada", user.get("username"))
        return {"ok": True, "estado": E_APROBADO}
    raise HTTPException(status_code=400, detail="Decisión inválida")


def _build_expense_pdf(exp: dict):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    import io

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.6 * inch, bottomMargin=0.6 * inch, leftMargin=0.6 * inch, rightMargin=0.6 * inch)
    styles = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=styles["Title"], fontSize=16, textColor=colors.HexColor("#111827"))
    sub = ParagraphStyle("sub", parent=styles["Normal"], fontSize=9, textColor=colors.HexColor("#6B7280"))
    sec = ParagraphStyle("sec", parent=styles["Heading2"], fontSize=11, textColor=colors.HexColor("#0033A0"), spaceBefore=12, spaceAfter=4)
    el = []
    el.extend(_pdf_brand_header(f"Solicitud de Gasto {exp.get('numero')}", f"Estado: {ESTADO_LABELS.get(exp.get('estado'), exp.get('estado'))} · Generado {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", 7.3))

    def _money(v):
        try:
            return f"${float(v):,.2f}"
        except Exception:
            return "—"

    def tbl(rows):
        t = Table(rows, colWidths=[2.2 * inch, 4.6 * inch])
        t.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#6B7280")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#E5E7EB")),
        ]))
        return t

    el.append(Paragraph("Datos de la solicitud", sec))
    el.append(tbl([
        ["Solicitante", str(exp.get("solicitante_nombre") or "—")],
        ["Ciudad / Región", f"{exp.get('ciudad') or '—'} / {exp.get('region') or '—'}"],
        ["Cuenta contable", f"{exp.get('cuenta_nombre')} ({exp.get('cuenta_codigo')})"],
        ["Proveedor", str(exp.get("proveedor") or "—")],
        ["Fecha solicitud", str(exp.get("fecha") or "—")],
        ["Monto cotización", _money(exp.get("monto"))],
        ["¿Requiere presupuesto?", "Sí" if exp.get("necesita_presupuesto") else "No"],
        ["URL cotización", str(exp.get("url_cotizacion") or "—")],
        ["Descripción", str(exp.get("descripcion") or "—")],
    ]))

    if exp.get("presupuesto_asignado"):
        el.append(Paragraph("Asignación de presupuesto", sec))
        el.append(tbl([
            ["Monto presupuesto", _money(exp.get("presupuesto_monto"))],
            ["Asignado por", str(exp.get("presupuesto_by") or "—")],
            ["Fecha", str(exp.get("presupuesto_fecha") or "—")[:19].replace("T", " ")],
            ["Comentario", str(exp.get("presupuesto_comentario") or "—")],
        ]))

    if exp.get("url_factura"):
        dif = None
        try:
            dif = float(exp.get("monto_factura") or 0) - float(exp.get("monto") or 0)
        except Exception:
            dif = None
        el.append(Paragraph("Factura", sec))
        el.append(tbl([
            ["URL factura", str(exp.get("url_factura") or "—")],
            ["N° SOLPED", str(exp.get("numero_solped") or "—")],
            ["Fecha del gasto", str(exp.get("fecha_gasto") or "—")],
            ["Monto factura", _money(exp.get("monto_factura"))],
            ["Diferencia (factura - cotización)", _money(dif) if dif is not None else "—"],
        ]))

    if exp.get("coord_final_by"):
        el.append(Paragraph("Aprobación final coordinador", sec))
        el.append(tbl([
            ["Coordinador", str(exp.get("coord_final_by"))],
            ["Fecha", str(exp.get("coord_final_fecha") or "—")[:19].replace("T", " ")],
            ["Comentario", str(exp.get("coord_final_comentario") or "—")],
        ]))
    if exp.get("gerente_by"):
        el.append(Paragraph("Aprobación gerencia", sec))
        el.append(tbl([
            ["Gerente", str(exp.get("gerente_by"))],
            ["Fecha", str(exp.get("gerente_fecha") or "—")[:19].replace("T", " ")],
            ["Comentario", str(exp.get("gerente_comentario") or "—")],
        ]))
    if exp.get("estado") == E_RECHAZADO:
        el.append(Paragraph("Rechazo", sec))
        el.append(tbl([
            ["Etapa", str(exp.get("rechazado_etapa") or "—")],
            ["Rechazado por", str(exp.get("rechazado_por") or "—")],
            ["Motivo", str(exp.get("rechazo_motivo") or "—")],
        ]))

    el.append(Paragraph("Historial", sec))
    hrows = [["Fecha", "Acción", "Usuario"]]
    for hh in (exp.get("history") or []):
        hrows.append([str(hh.get("at") or "")[:19].replace("T", " "), str(hh.get("accion") or ""), str(hh.get("usuario") or "")])
    ht = Table(hrows, colWidths=[1.9 * inch, 3.2 * inch, 1.7 * inch])
    ht.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F9FAFB")]),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#E5E7EB")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    el.append(ht)

    doc.build(el)
    buf.seek(0)
    return buf


@api.get("/expenses/{expense_id}/pdf")
async def expense_pdf(expense_id: str, user: dict = Depends(get_current_user)):
    exp = await _get_expense_or_404(expense_id, user)
    buf = _build_expense_pdf(exp)
    return StreamingResponse(buf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{exp.get("numero")}.pdf"'})


@api.get("/expenses/pdf/download")
async def expense_pdf_public(token: str):
    """Descarga del PDF mediante token temporal firmado (para enlaces de correo)."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        if payload.get("type") != "expense_pdf":
            raise HTTPException(status_code=403, detail="Token inválido")
        expense_id = payload.get("exp_id")
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=403, detail="El enlace ha expirado")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=403, detail="Enlace inválido")
    exp = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    if not exp:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    buf = _build_expense_pdf(exp)
    return StreamingResponse(buf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{exp.get("numero")}.pdf"'})




# ---------------------------------------------------------------------------
# Health checks + envoltorio de respuesta estandar (Directriz B.15.7 / B.17.2 / A.9.1)
# ---------------------------------------------------------------------------
def response_structure(data=None, message="OK", error=None, status_code=200) -> dict:
    """Construye el envoltorio corporativo ResponseStructure<T> (Directriz B.15.7).

    Unifica la forma de las respuestas con body: data, message (texto de negocio),
    error (codigo tecnico estable o None) y statusCode. Se aplica en endpoints nuevos;
    el retrofit de los endpoints existentes queda pendiente para no romper el contrato
    actual del frontend (ver docs/compliance-matrix.md, BK-05).

    @author Equipo de ingenieria
    @since 2026-09-29
    """
    return {"data": data, "message": message, "error": error, "statusCode": status_code}


@api.get("/health/live")
async def health_live():
    """Liveness probe: indica si el proceso sigue vivo (Directriz B.17.2)."""
    return response_structure(data={"status": "alive"}, message="Servicio activo")


@api.get("/health/ready")
async def health_ready():
    """Readiness probe: verifica dependencias (MongoDB) antes de recibir trafico."""
    try:
        await db.command("ping")
        return response_structure(data={"status": "ready", "mongo": "up"}, message="Listo")
    except Exception as e:
        logging.error(f"readiness check failed: {e}")
        return JSONResponse(
            status_code=503,
            content=response_structure(data={"status": "not_ready", "mongo": "down"},
                                       message="Dependencia no disponible",
                                       error="DEPENDENCY_UNAVAILABLE", status_code=503),
        )

WEBHOOK_CRON_SECRET = os.environ.get("WEBHOOK_CRON_SECRET", "")

async def _tax_due_recipients(city: str) -> list:
    """Líderes de la ciudad y coordinadores de esa ciudad o su región."""
    region = await region_of_city(db, city)
    users = await db.users.find({"role": {"$in": ["lider", "coordinador"]}},
                                {"_id": 0, "id": 1, "name": 1, "email": 1,
                                 "role": 1, "ciudad": 1, "region": 1}).to_list(10000)
    selected = {}
    for u in users:
        same_city = _norm(u.get("ciudad")) == city
        same_region = bool(region and _norm(u.get("region")) == _norm(region))
        if u.get("role") == "lider" and not same_city:
            continue
        if u.get("role") == "coordinador" and not (same_city or same_region):
            continue
        email = str(u.get("email") or "").strip().lower()
        if email:
            selected[email] = u
    return list(selected.items())


async def _send_tax_due_notices():
    """Procesamiento cron idempotente: un correo por destinatario, impuesto y caducidad."""
    if not EMAIL_KEY:
        raise HTTPException(503, "Servicio de correo no configurado")
    await db.tax_due_notices.create_index("created_at")
    today = datetime.now(timezone(timedelta(hours=-5))).date()
    from_date = today.isoformat()
    until = (today + timedelta(days=7)).isoformat()
    taxes = await db.impuestos.find(
        {"Fecha caducidad": {"$gte": from_date, "$lte": until}},
        {"_id": 0}).to_list(10000)
    sent, skipped, failed = 0, 0, 0
    for tax in taxes:
        city = _norm(tax.get("Ciudad"))
        due = str(tax.get("Fecha caducidad") or "")
        if not city or not due or not tax.get("id"):
            skipped += 1
            continue
        # El correo se enviará a T-7 (o luego, si el proceso no funcionó a T-7).
        for email, recipient in await _tax_due_recipients(city):
            key = f"{tax['id']}|{due}|{email}"
            existing = await db.tax_due_notices.find_one({"_id": key})
            if existing and existing.get("status") == "sent":
                skipped += 1
                continue
            if not existing:
                try:
                    await db.tax_due_notices.insert_one(
                        {"_id": key, "tax_id": tax["id"], "fecha_caducidad": due,
                         "email": email, "status": "pending",
                         "created_at": datetime.now(timezone.utc).isoformat()})
                except DuplicateKeyError:
                    skipped += 1
                    continue
            # Bloqueo atómico por destinatario/fecha: evita dos correos simultáneos.
            # Si el proceso cae, la reserva expira en una hora y se podrá reintentar.
            lease_cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            claimed = await db.tax_due_notices.find_one_and_update(
                {"_id": key, "$or": [
                    {"status": {"$in": ["pending", "failed"]}},
                    {"status": "sending", "sending_at": {"$lt": lease_cutoff}},
                ]},
                {"$set": {"status": "sending",
                          "sending_at": datetime.now(timezone.utc).isoformat()}},
                return_document=ReturnDocument.AFTER)
            if not claimed:
                skipped += 1
                continue
            placa = escape(str(tax.get("Placa Vehiculo") or "—"))
            tipo = escape(str(tax.get("Tipo Impuesto") or "Impuesto vehicular"))
            ciudad = escape(city)
            fecha = escape(due)
            name = escape(str(recipient.get("name") or "Responsable"))
            subject = f"Alerta de caducidad de impuesto — {tax.get('Placa Vehiculo')}"
            html = (
                '<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto">'
                '<h2 style="color:#0033a0">Impuesto próximo a caducar</h2>'
                f'<p>Hola {name},</p>'
                f'<p>El impuesto <b>{tipo}</b> del vehículo <b>{placa}</b> '
                f'en <b>{ciudad}</b> caduca el <b>{fecha}</b>.</p>'
                '<p>Por favor coordina la renovación antes del vencimiento.</p>'
                '</div>'
            )
            try:
                await _send_email(to=email, subject=subject, html=html)
                await db.tax_due_notices.update_one({"_id": key}, {"$set": {
                    "status": "sent", "sent_at": datetime.now(timezone.utc).isoformat()}})
                sent += 1
            except Exception as exc:
                logging.warning("Error enviando alerta impuesto %s: %s", key, exc)
                await db.tax_due_notices.update_one({"_id": key},
                    {"$set": {"status": "failed", "error": str(exc)[:300]}})
                failed += 1
    return {"enviados": sent, "omitidos": skipped, "fallidos": failed,
            "rango": [from_date, until]}


async def _send_insurance_due_notices():
    """Aviso de seguro a T-7 con destinatarios según ciudad del vehículo."""
    if not EMAIL_KEY:
        raise HTTPException(503, "Servicio de correo no configurado")
    today = datetime.now(timezone(timedelta(hours=-5))).date()
    start, end = today.isoformat(), (today + timedelta(days=7)).isoformat()
    policies = await db.seguros.find(
        {"Fecha de Vencimiento": {"$gte": start, "$lte": end}}, {"_id": 0}
    ).to_list(10000)
    sent = skipped = failed = 0
    for policy in policies:
        policy_id = str(policy.get("id") or "")
        plate = _norm(policy.get("Placa Vehiculo"))
        due = str(policy.get("Fecha de Vencimiento") or "")[:10]
        if not policy_id or not plate:
            skipped += 1
            continue
        vehicle = await db.flota.find_one({"Placa Vehiculo": plate},
                                          {"_id": 0, "Ubicacion": 1})
        city = _norm(vehicle.get("Ubicacion")) if vehicle else ""
        if not city:
            skipped += 1
            logging.warning("Seguro %s (%s): vehículo sin ciudad registrada", policy_id, plate)
            continue
        for email, recipient in await _tax_due_recipients(city):
            # Clave única por póliza / vencimiento / destinatario, independiente del cron.
            key = f"{policy_id}|{due}|{email}"
            if not await db.insurance_due_notices.find_one({"_id": key}):
                try:
                    await db.insurance_due_notices.insert_one({
                        "_id": key, "policy_id": policy_id, "fecha_vencimiento": due,
                        "email": email, "status": "pending",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    })
                except DuplicateKeyError:
                    pass
            lease_cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            claim = await db.insurance_due_notices.find_one_and_update(
                {"_id": key, "$or": [
                    {"status": {"$in": ["pending", "failed"]}},
                    {"status": "sending", "sending_at": {"$lt": lease_cutoff}},
                ]},
                {"$set": {"status": "sending",
                          "sending_at": datetime.now(timezone.utc).isoformat()}},
                return_document=ReturnDocument.AFTER,
            )
            if not claim:
                skipped += 1
                continue
            subject = f"Alerta de vencimiento de seguro — {plate}"
            safe_name = escape(str(recipient.get("name") or "Responsable"))
            safe_plate = escape(plate)
            safe_company = escape(str(policy.get("Aseguradora") or "—"))
            safe_policy = escape(str(policy.get("Poliza seguro") or "—"))
            safe_city = escape(city)
            safe_due = escape(due)
            html = (
                '<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto">'
                '<h2 style="color:#0033a0">Seguro vehicular próximo a vencer</h2>'
                f'<p>Hola {safe_name},</p>'
                f'<p>La póliza <b>{safe_policy}</b> de <b>{safe_company}</b> '
                f'del vehículo <b>{safe_plate}</b>, ciudad <b>{safe_city}</b>, '
                f'vence el <b>{safe_due}</b>.</p>'
                '<p>Por favor coordina su renovación antes del vencimiento.</p>'
                '</div>'
            )
            try:
                await _send_email(to=email, subject=subject, html=html)
                await db.insurance_due_notices.update_one(
                    {"_id": key}, {"$set": {
                        "status": "sent", "sent_at": datetime.now(timezone.utc).isoformat()}})
                sent += 1
            except Exception as exc:
                logging.warning("Aviso seguro %s: %s", key, exc)
                await db.insurance_due_notices.update_one({"_id": key},
                    {"$set": {"status": "failed", "error": str(exc)[:300]}})
                failed += 1
    return {"enviados": sent, "omitidos": skipped, "fallidos": failed,
            "rango": [start, end]}


@api.post("/cron/seguros-vencimiento")
async def cron_insurance_due(background_tasks: BackgroundTasks,
                             authorization: Optional[str] = Header(None)):
    """Tarea programada independiente; el webhook recibe respuesta inmediata."""
    import hmac
    token = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else ""
    if not WEBHOOK_CRON_SECRET or not hmac.compare_digest(token, WEBHOOK_CRON_SECRET):
        raise HTTPException(401, "No autorizado")
    background_tasks.add_task(_send_insurance_due_notices)
    return response_structure(data={"queued": True}, message="Revisión de seguros encolada")


@api.post("/cron/impuestos-vencimiento")
async def cron_tax_due(background_tasks: BackgroundTasks, authorization: Optional[str] = Header(None)):
    """Ejecutar 1 vez al día desde un scheduler externo con WEBHOOK_CRON_SECRET."""
    import hmac
    token = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else ""
    if not WEBHOOK_CRON_SECRET or not hmac.compare_digest(token, WEBHOOK_CRON_SECRET):
        raise HTTPException(401, "No autorizado")
    background_tasks.add_task(_send_tax_due_notices)
    return response_structure(data={"queued": True}, message="Revisión de caducidad de impuestos encolada")





async def _send_route_reminders():
    """Envía a todos los usuarios con correo el recordatorio de subir su ruta del día."""
    users = await db.users.find({}, {"_id": 0, "email": 1, "name": 1}).to_list(10000)
    link = f"{APP_BASE_URL}/vehiculos/viaje-salida" if APP_BASE_URL else None
    boton = ""
    if link:
        boton = (f'<p style="margin:18px 0"><a href="{escape(link)}" style="display:inline-block;'
                 f'background:#0033a0;color:#fff;text-decoration:none;padding:10px 18px;border-radius:6px;'
                 f'font-size:13px;font-weight:600">Registrar mi ruta</a></p>')
    sent = 0
    for u in users:
        to = u.get("email")
        if not to:
            continue
        nombre = escape(str(u.get("name") or ""))
        html = (
            f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto">'
            f'<div style="background:#0033a0;color:#fff;padding:16px 20px;border-radius:8px 8px 0 0;font-size:16px;font-weight:700">'
            f'Recordatorio diario de rutas</div>'
            f'<div style="border:1px solid #E5E7EB;border-top:none;border-radius:0 0 8px 8px;padding:20px;color:#374151;font-size:14px">'
            f'<p>Hola {nombre},</p>'
            f'<p>Te recordamos <b>registrar la ruta que recorriste hoy</b> (kilometraje de salida y regreso, origen, destino y combustible) en el sistema de Control de Flota.</p>'
            f'{boton}'
            f'<p style="color:#9CA3AF;font-size:12px;margin-top:16px">Mensaje automático de Control de Flota · Indurama.</p>'
            f'</div></div>'
        )
        try:
            await _send_email(to=to, subject="Recordatorio: registra tu ruta de hoy", html=html)
            sent += 1
        except Exception as e:
            logging.info(f"[route-reminder] email skip {to}: {e}")
    logging.info(f"[route-reminder] enviados {sent} correos")


@api.post("/cron/route-reminder")
async def cron_route_reminder(background_tasks: BackgroundTasks, authorization: Optional[str] = Header(None)):
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    import hmac
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:]
    if not WEBHOOK_CRON_SECRET or not hmac.compare_digest(token, WEBHOOK_CRON_SECRET):
        raise HTTPException(status_code=401, detail="No autorizado")
    background_tasks.add_task(_send_route_reminders)
    return response_structure(data={"queued": True}, message="Recordatorio de rutas encolado")





app.include_router(api)

from service_tickets import create_ticket_router  # noqa: E402
_catalog_router, _catalog_startup = create_catalog_router(db, get_current_user, require_admin)
app.include_router(_catalog_router)


async def _catalog_startup_handler():
    await _catalog_startup(REGION_CITIES)


app.add_event_handler("startup", _catalog_startup_handler)
_trips_router, _trips_startup = create_trips_router(db, get_current_user, _effective_perms, _require_resource_edit, _resolve_cities, _filter_by_cities)
app.include_router(_trips_router)
app.add_event_handler("startup", _trips_startup)
_ts_router, _ts_startup = create_ticket_router(db, get_current_user, require_admin, _send_email, APP_BASE_URL, EMAIL_FROM_NAME, _effective_perms)
app.include_router(_ts_router)
app.add_event_handler("startup", _ts_startup)
from tallerpay.router import create_tallerpay_router  # noqa: E402
from service_tickets import _put_object as _ts_put_object, _get_object as _ts_get_object  # noqa: E402
_tallerpay_router = create_tallerpay_router(get_current_user, _effective_perms, db, _ts_put_object, _ts_get_object)
app.include_router(_tallerpay_router)
app.add_event_handler("startup", _tallerpay_router.startup)
from geoservicio import create_geoservicio_router  # noqa: E402
app.include_router(create_geoservicio_router(db, get_current_user, require_admin, _effective_perms))
from documents import create_documents_router  # noqa: E402
_docs_router, _docs_startup = create_documents_router(db, get_current_user, _effective_perms, _send_email, APP_BASE_URL, EMAIL_FROM_NAME, _pdf_brand_header)
app.include_router(_docs_router)
app.add_event_handler("startup", _docs_startup)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO)
