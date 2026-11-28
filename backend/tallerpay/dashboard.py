"""Dashboard financiero/operativo de liquidaciones TallerPay.

Fuente: tp_settlements. El estado APROBADO es administrativo y no prueba
transferencia bancaria. Los importes pagables excluyen CS_NoPago y PENDIENTE.
"""
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException

MAX_DOCS = 50000
MAX_PAGE = 100
PAID_GROUPS = ("CS_Exp", "CS_Com")
ALL_GROUPS = (*PAID_GROUPS, "CS_NoPago", "PENDIENTE")
APPROVALS = {"APROBADO", "EN_ESPERA"}
STATES = {"CERRADO", "BORRADOR"}


def decimal_value(value):
    try:
        number = Decimal(str(value or "0"))
        return number if number.is_finite() else Decimal("0")
    except (ValueError, InvalidOperation, TypeError):
        return Decimal("0")


def settlement_values(doc):
    """Snapshot monetario de la liquidación; jamás sumar tickets con una segunda consulta."""
    totals = doc.get("totales") or {}
    amount = sum((decimal_value((totals.get(k) or {}).get("total")) for k in PAID_GROUPS), Decimal("0"))
    tickets = sum(int((totals.get(k) or {}).get("tickets") or 0) for k in ALL_GROUPS)
    return amount, tickets


def approval_of(doc):
    return "APROBADO" if doc.get("estado_aprobacion") == "APROBADO" else "EN_ESPERA"


def make_dashboard(docs, workshops, periodo="", tecnico="", ciudad="", aprobacion="", estado="",
                   pagina=1, limite=25):
    """Agregación pura, fácilmente verificable y compartida por KPIs y detalle."""
    catalog = {str(x.get("codigo_sap") or "").strip(): x for x in workshops}
    periods = sorted({str(d.get("periodo") or "") for d in docs if d.get("periodo")}, reverse=True)
    technicians = {}
    cities = set()
    for doc in docs:
        code = str(doc.get("tecnico_codigo") or "").strip()
        workshop = catalog.get(code, {})
        name = doc.get("tecnico_nombre") or workshop.get("nombre") or code
        location = str(workshop.get("ciudad") or "Sin ciudad").strip() or "Sin ciudad"
        cities.add(location)
        if code:
            technicians[code] = {"codigo": code, "nombre": name}
    selected = []
    for doc in docs:
        code = str(doc.get("tecnico_codigo") or "").strip()
        workshop = catalog.get(code, {})
        location = str(workshop.get("ciudad") or "Sin ciudad").strip() or "Sin ciudad"
        approval = approval_of(doc)
        if (periodo and doc.get("periodo") != periodo
                or tecnico and code != tecnico
                or ciudad and location != ciudad
                or aprobacion and approval != aprobacion
                or estado and doc.get("estado") != estado):
            continue
        amount, count = settlement_values(doc)
        totals = doc.get("totales") or {}
        exp = decimal_value((totals.get("CS_Exp") or {}).get("total"))
        com = decimal_value((totals.get("CS_Com") or {}).get("total"))
        no_pay = totals.get("CS_NoPago") or {}
        no_pay_count = int(no_pay.get("tickets") or 0)
        savings = decimal_value(no_pay.get("ahorro_estimado"))
        # Los snapshots anteriores no guardaban referencia económica de NoPago.
        # No presentar ese faltante como ahorro cero comprobado.
        unestimated = (max(0, int(no_pay.get("tickets_sin_estimacion") or 0))
                       if "tickets_sin_estimacion" in no_pay else no_pay_count)
        selected.append({
            "id": doc.get("id"), "periodo": doc.get("periodo") or "",
            "tecnico_codigo": code,
            "tecnico_nombre": doc.get("tecnico_nombre") or workshop.get("nombre") or code,
            "ciudad": location, "estado": doc.get("estado") or "",
            "estado_aprobacion": approval, "importe_pagable": amount,
            "importe_exp": exp, "importe_com": com,
            "ahorro_estimado": savings, "tickets_no_pago": no_pay_count,
            "tickets_sin_estimacion": unestimated,
            "tickets": count,
            "created_at": doc.get("created_at"),
            "closed_at": doc.get("closed_at"),
            "closed_by": (doc.get("closed_by") or {}).get("name") if isinstance(doc.get("closed_by"), dict) else None,
        })
    city_data = defaultdict(lambda: {"pagable": Decimal("0"), "aprobado": Decimal("0"),
                                     "en_espera": Decimal("0"), "liquidaciones": 0})
    tech_data = defaultdict(lambda: {"pagable": Decimal("0"), "aprobado": Decimal("0"),
                                     "en_espera": Decimal("0"), "liquidaciones": 0})
    month_data = defaultdict(lambda: {"pagable": Decimal("0"), "aprobado": Decimal("0"),
                                      "en_espera": Decimal("0"), "liquidaciones": 0})
    approved = waiting = Decimal("0")
    total_exp = total_com = total_savings = Decimal("0")
    total_no_pay = total_unestimated = 0
    total_tickets = 0
    for row in selected:
        amount = row["importe_pagable"]
        is_approved = row["estado_aprobacion"] == "APROBADO"
        approved += amount if is_approved else Decimal("0")
        waiting += amount if not is_approved else Decimal("0")
        total_tickets += row["tickets"]
        total_exp += row["importe_exp"]
        total_com += row["importe_com"]
        total_savings += row["ahorro_estimado"]
        total_no_pay += row["tickets_no_pago"]
        total_unestimated += row["tickets_sin_estimacion"]
        for bucket in (city_data[row["ciudad"]], tech_data[row["tecnico_codigo"]],
                       month_data[row["periodo"]]):
            bucket["pagable"] += amount
            bucket["aprobado" if is_approved else "en_espera"] += amount
            bucket["liquidaciones"] += 1

    def chart_entry(name, key, values):
        return {key: name,
                "pagable": float(values["pagable"]),
                "aprobado": float(values["aprobado"]),
                "en_espera": float(values["en_espera"]),
                "liquidaciones": values["liquidaciones"]}

    count = len(selected)
    pagable = approved + waiting
    selected.sort(key=lambda x: (x["periodo"], x["created_at"] or "", x["id"] or ""), reverse=True)
    offset = (pagina - 1) * limite
    detail = [{**r, "importe_pagable": str(r["importe_pagable"]),
               "importe_exp": str(r["importe_exp"]), "importe_com": str(r["importe_com"]),
               "ahorro_estimado": str(r["ahorro_estimado"])}
              for r in selected[offset:offset + limite]]
    return {
        "kpis": {"total_pagable": str(pagable), "total_aprobado": str(approved),
                 "total_en_espera": str(waiting), "liquidaciones": count,
                 "tickets": total_tickets,
                 "promedio": str((pagable / count).quantize(Decimal("0.01"))) if count else "0.00",
                 "prestadores": len({x["tecnico_codigo"] for x in selected if x["tecnico_codigo"]}),
                 "total_exp": str(total_exp), "total_com": str(total_com),
                 "ahorro_estimado": str(total_savings),
                 "tickets_no_pago": total_no_pay,
                 "tickets_sin_estimacion": total_unestimated},
        "origen_recursos": [
            {"grupo": "Experiencia al Cliente", "codigo": "CS_Exp", "valor": float(total_exp)},
            {"grupo": "Comercial", "codigo": "CS_Com", "valor": float(total_com)},
            {"grupo": "No Pago · ahorro estimado", "codigo": "CS_NoPago", "valor": float(total_savings)},
        ],
        "ciudades": sorted((chart_entry(k, "ciudad", v) for k, v in city_data.items()),
                           key=lambda x: x["pagable"], reverse=True),
        "tecnicos": sorted(({**chart_entry(k, "codigo", v),
                            "nombre": technicians.get(k, {}).get("nombre") or k}
                           for k, v in tech_data.items()), key=lambda x: x["pagable"], reverse=True),
        "meses": [chart_entry(k, "periodo", v) for k, v in sorted(month_data.items())],
        "aprobaciones": [
            {"estado": "APROBADO", "total": float(approved)},
            {"estado": "EN_ESPERA", "total": float(waiting)},
        ],
        "filtros": {"periodos": periods,
                    "tecnicos": sorted(technicians.values(), key=lambda x: x["nombre"].casefold()),
                    "ciudades": sorted(cities)},
        "detalle": {"items": detail, "total": count, "pagina": pagina, "limite": limite},
        "nota": "APROBADO no confirma pago bancario. Total pagable = CS_Exp + CS_Com.",
    }


def create_dashboard_router(db, current_user, effective_perms):
    router = APIRouter(tags=["TallerPay: Dashboard"])

    async def guard(user):
        if user.get("role") not in {"admin", "coordinador", "lider"}:
            raise HTTPException(403, "Rol no autorizado")
        if user.get("role") != "admin":
            perms = await effective_perms(user)
            if not perms.get("tallerpay", {}).get("view") or not perms.get("tp_dashboard", {}).get("view"):
                raise HTTPException(403, "Sin acceso al dashboard")

    @router.get("/dashboard/control")
    async def dashboard(
        periodo: str = "", tecnico: str = "", ciudad: str = "",
        aprobacion: str = "", estado: str = "",
        pagina: int = 1, limite: int = 25,
        user: dict = Depends(current_user),
    ):
        await guard(user)
        if periodo and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", periodo):
            raise HTTPException(400, "Período inválido")
        if aprobacion and aprobacion not in APPROVALS:
            raise HTTPException(400, "Estado de aprobación inválido")
        if estado and estado not in STATES:
            raise HTTPException(400, "Estado de liquidación inválido")
        if pagina < 1 or not 1 <= limite <= MAX_PAGE:
            raise HTTPException(400, "Paginación inválida")
        if any(len(x) > 120 for x in (tecnico, ciudad)):
            raise HTTPException(400, "Filtro demasiado largo")

        # Consultar snapshots existentes sin leer los tickets completos ni sus historiales.
        projection = {"_id": 0, "id": 1, "periodo": 1, "tecnico_codigo": 1,
                      "tecnico_nombre": 1, "estado": 1, "estado_aprobacion": 1,
                      "totales": 1, "created_at": 1, "closed_at": 1, "closed_by": 1}
        total = await db.tp_settlements.count_documents({})
        if total > MAX_DOCS:
            raise HTTPException(413, "Demasiadas liquidaciones para procesar; contacte al administrador")
        docs = await db.tp_settlements.find({}, projection).to_list(MAX_DOCS)
        workshops = await db.tp_workshops.find({}, {"_id": 0, "codigo_sap": 1, "nombre": 1,
                                                     "ciudad": 1}).to_list(10000)
        return make_dashboard(docs, workshops, periodo, tecnico, ciudad,
                              aprobacion, estado, pagina, limite)

    return router
