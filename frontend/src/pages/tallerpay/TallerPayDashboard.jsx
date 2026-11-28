import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import api, { formatApiError, money, numberFmt } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
  PieChart, Pie, Cell, Legend, LineChart, Line,
} from "recharts";
import {
  Wallet, BadgeCheck, Clock3, Files, ListChecks, ChartNoAxesCombined,
  MapPin, UserRound, TrendingUp, RotateCcw, ChevronLeft, ChevronRight,
  Download, ExternalLink,
} from "lucide-react";

const ALL = "__TODOS__";
const CHART_COLORS = { approved: "#10B981", waiting: "#F59E0B", primary: "#0033a0" };
const KPI = ({ icon: Icon, label, value, sub, testId }) => (
  <Card className="p-5 border border-neutral-200 shadow-none" data-testid={testId}>
    <div className="flex items-start justify-between">
      <div>
        <div className="text-xs uppercase tracking-widest text-neutral-500">{label}</div>
        <div className="mt-2 text-3xl font-bold font-mono tracking-tight">{value}</div>
        {sub && <div className="text-xs text-neutral-500 mt-1">{sub}</div>}
      </div>
      <div className="w-9 h-9 rounded-md bg-neutral-100 flex items-center justify-center">
        <Icon className="w-4 h-4 text-neutral-700" />
      </div>
    </div>
  </Card>
);

function DashboardSelect({ label, value, onChange, options, allLabel = "Todos", testId }) {
  return <div className="space-y-1 min-w-36">
    <Label className="text-xs">{label}</Label>
    <Select value={value || ALL} onValueChange={v => onChange(v === ALL ? "" : v)}>
      <SelectTrigger className="w-full bg-white" data-testid={testId}>
        <SelectValue placeholder={allLabel} />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{allLabel}</SelectItem>
        {options.map(x => <SelectItem key={x.value} value={x.value}>{x.label}</SelectItem>)}
      </SelectContent>
    </Select>
  </div>;
}
const formatDate = value => value ? String(value).replace("T", " ").slice(0, 16) : "—";

export default function TallerPayDashboard() {
  const [filters, setFilters] = useState({
    periodo: "", tecnico: "", ciudad: "", aprobacion: "", estado: "",
  });
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState("");

  const setFilter = (key, value) => { setFilters(p => ({ ...p, [key]: value })); setPage(1); };
  const refresh = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => !!v));
      params.pagina = page; params.limite = 25;
      const res = await api.get("/tallerpay/dashboard/control", { params });
      setData(res.data);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [filters, page]);
  useEffect(() => { refresh(); }, [refresh]);

  const download = async row => {
    setDownloading(row.id);
    try {
      const res = await api.get(`/tallerpay/historial/liquidaciones/${row.id}/excel`, { responseType: "blob" });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = `TallerPay_${row.tecnico_codigo}_${row.periodo}.xlsx`;
      document.body.appendChild(a); a.click(); a.remove();
      URL.revokeObjectURL(url);
    } catch (err) { setError(formatApiError(err)); }
    finally { setDownloading(""); }
  };

  const k = data?.kpis || {};
  const funding = data?.origen_recursos || [];
  const cities = data?.ciudades || [];
  const technicians = data?.tecnicos || [];
  const months = data?.meses || [];
  const status = (data?.aprobaciones || []).filter(x => x.total > 0);
  const detail = data?.detalle || { items: [], total: 0, limite: 25 };
  const maxPage = Math.max(1, Math.ceil(detail.total / detail.limite));
  return <div className="p-4 sm:p-8 space-y-6" data-testid="tallerpay-dashboard">
    <div className="flex flex-wrap justify-between items-start gap-4">
      <div>
        <p className="text-xs uppercase tracking-widest text-neutral-500 mb-1">Pago a talleres</p>
        <h1 className="text-3xl font-bold tracking-tight">Dashboard de control</h1>
        <p className="text-sm text-neutral-500 mt-1">Indicadores financieros y operativos de liquidaciones de técnicos tercerizados.</p>
      </div>
      <Button variant="outline" onClick={refresh} disabled={loading}><RotateCcw className="w-4 h-4 mr-2" />Actualizar</Button>
    </div>

    <Card className="p-4 border border-neutral-200 shadow-none">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
        <DashboardSelect label="Mes de solución" value={filters.periodo} onChange={v => setFilter("periodo", v)}
          allLabel="Todos los meses" options={(data?.filtros?.periodos || []).map(v => ({ value: v, label: v }))}
          testId="filter-periodo" />
        <DashboardSelect label="Técnico / prestador" value={filters.tecnico} onChange={v => setFilter("tecnico", v)}
          options={(data?.filtros?.tecnicos || []).map(x => ({ value: x.codigo, label: `${x.nombre} · ${x.codigo}` }))}
          testId="filter-tecnico" />
        <DashboardSelect label="Ciudad" value={filters.ciudad} onChange={v => setFilter("ciudad", v)}
          options={(data?.filtros?.ciudades || []).map(v => ({ value: v, label: v }))}
          testId="filter-ciudad" />
        <DashboardSelect label="Aprobación" value={filters.aprobacion} onChange={v => setFilter("aprobacion", v)}
          options={[{ value: "APROBADO", label: "Aprobado" }, { value: "EN_ESPERA", label: "En espera" }]}
          testId="filter-aprobacion" />
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex-1">
            <DashboardSelect label="Liquidación" value={filters.estado} onChange={v => setFilter("estado", v)}
              options={[{ value: "CERRADO", label: "Cerrada" }, { value: "BORRADOR", label: "Borrador" }]}
              testId="filter-estado" />
          </div>
          <Button variant="ghost" size="sm" onClick={() => { setFilters({periodo:"",tecnico:"",ciudad:"",aprobacion:"",estado:""}); setPage(1); }}>
            Limpiar
          </Button>
        </div>
      </div>
    </Card>

    {error && <div role="alert" className="rounded-md border border-red-200 bg-red-50 text-red-800 p-3 text-sm">
      {error} <Button variant="link" onClick={refresh}>Reintentar</Button>
    </div>}
    {loading && <p className="text-sm text-neutral-500" role="status">Actualizando indicadores…</p>}
    {!data && !loading ? <p className="text-sm text-neutral-500">No se pudo cargar el dashboard.</p> : <>
      <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
        <KPI icon={Wallet} label="Total pagable" value={money(k.total_pagable)} sub="Comercial + Expensas" testId="kpi-pagable" />
        <KPI icon={BadgeCheck} label="Total aprobado" value={money(k.total_aprobado)} sub="No confirma pago bancario" testId="kpi-aprobado" />
        <KPI icon={Clock3} label="Total en espera" value={money(k.total_en_espera)} sub="Pendiente de aprobación" testId="kpi-espera" />
        <KPI icon={Files} label="Liquidaciones" value={numberFmt(k.liquidaciones)} sub={`${numberFmt(k.prestadores)} prestadores`} testId="kpi-liquidaciones" />
        <KPI icon={ListChecks} label="Tickets procesados" value={numberFmt(k.tickets)} sub="Incluye no pagables" testId="kpi-tickets" />
        <KPI icon={ChartNoAxesCombined} label="Promedio" value={money(k.promedio)} sub="Pagable por liquidación" testId="kpi-promedio" />
      </div>

      <Card className="p-5 border border-neutral-200 shadow-none" data-testid="chart-responsabilidad">
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="font-semibold">Liquidado por responsable y ahorro estimado</h3>
            <p className="text-xs text-neutral-500">
              Experiencia al Cliente (CS_Exp) y Comercial (CS_Com): valores a liquidar.
              No Pago (CS_NoPago): valor contractual evitado, no pagado.
            </p>
          </div>
          <div className="text-xs text-neutral-600">
            <span className="font-semibold">No pagables:</span> {numberFmt(k.tickets_no_pago || 0)} tickets
          </div>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mb-4">
          <div className="rounded-md bg-neutral-50 border p-3"><p className="text-xs text-neutral-600">Experiencia al Cliente · Exp</p>
            <p className="text-xl font-mono font-bold">{money(k.total_exp)}</p></div>
          <div className="rounded-md bg-neutral-50 border p-3"><p className="text-xs text-neutral-600">Comercial · Com</p>
            <p className="text-xl font-mono font-bold">{money(k.total_com)}</p></div>
          <div className="rounded-md bg-neutral-50 border p-3"><p className="text-xs text-neutral-600">No Pago · Ahorro estimado</p>
            <p className="text-xl font-mono font-bold">{money(k.ahorro_estimado)}</p></div>
        </div>
        {funding.every(x => !x.valor) ? <div className="py-10 text-center text-neutral-500 text-sm">
          Sin valores estimables para los filtros aplicados.
        </div> : <ResponsiveContainer width="100%" height={270}>
          <BarChart data={funding} margin={{ top: 10, right: 15, bottom: 5, left: 10 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#E5E7EB" />
            <XAxis dataKey="codigo" tick={{ fontSize: 12 }} />
            <YAxis tick={{ fontSize: 11 }} tickFormatter={v => `${v}`} />
            <Tooltip formatter={v => money(v)} labelFormatter={(_, payload) => payload?.[0]?.payload?.grupo || ""} />
            <Bar dataKey="valor" name="USD" radius={[4,4,0,0]}>
              {funding.map(item => <Cell key={item.codigo} fill={item.codigo === "CS_Exp" ? "#0033a0" : item.codigo === "CS_Com" ? "#10B981" : "#F59E0B"} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>}
        <p className="mt-3 text-xs text-neutral-500">
          El ahorro NoPago se estima con el tarifario normal (mano de obra, sin kilómetros hipotéticos).
          {k.tickets_sin_estimacion > 0 && <span className="text-amber-700 font-medium">
            {" "}{numberFmt(k.tickets_sin_estimacion)} tickets sin estimación por falta de tarifa o por pertenecer a liquidaciones anteriores.
          </span>}
        </p>
      </Card>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <Card className="p-5 border border-neutral-200 shadow-none lg:col-span-2" data-testid="chart-ciudades">
          <div className="mb-4">
            <h3 className="font-semibold flex items-center gap-2"><MapPin className="w-4 h-4 text-blue-700" /> Liquidado por ciudad</h3>
            <p className="text-xs text-neutral-500">Importe pagable: aprobado vs en espera · {cities.length} ciudades</p>
          </div>
          {!cities.length ? <div className="py-16 text-center text-neutral-500 text-sm">Sin liquidaciones para estos filtros.</div> :
          <ResponsiveContainer width="100%" height={340}>
            <BarChart data={cities.slice(0, 15)} margin={{ left: 4, right: 12, bottom: 30 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#E5E7EB" />
              <XAxis dataKey="ciudad" tick={{ fontSize: 11 }} angle={-30} textAnchor="end" height={65} />
              <YAxis tick={{ fontSize: 11 }} tickFormatter={v => `$${v}`} />
              <Tooltip formatter={v => money(v)} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar dataKey="aprobado" name="Aprobado" stackId="a" fill={CHART_COLORS.approved} />
              <Bar dataKey="en_espera" name="En espera" stackId="a" fill={CHART_COLORS.waiting} radius={[4,4,0,0]} />
            </BarChart>
          </ResponsiveContainer>}
        </Card>
        <Card className="p-5 border border-neutral-200 shadow-none" data-testid="chart-aprobaciones">
          <div className="mb-4">
            <h3 className="font-semibold">Distribución por aprobación</h3>
            <p className="text-xs text-neutral-500">Proporción del importe pagable en USD</p>
          </div>
          {!status.length ? <div className="py-16 text-center text-neutral-500 text-sm">Sin importes pagables.</div> :
          <ResponsiveContainer width="100%" height={260}>
            <PieChart>
              <Pie data={status} dataKey="total" nameKey="estado" innerRadius={58} outerRadius={90} paddingAngle={2}>
                {status.map(x => <Cell key={x.estado} fill={x.estado === "APROBADO" ? CHART_COLORS.approved : CHART_COLORS.waiting} />)}
              </Pie>
              <Tooltip formatter={v => money(v)} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
            </PieChart>
          </ResponsiveContainer>}
        </Card>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-5 border border-neutral-200 shadow-none" data-testid="chart-tecnicos">
          <div className="mb-4">
            <h3 className="font-semibold flex items-center gap-2"><UserRound className="w-4 h-4 text-blue-700" /> Liquidado por técnico</h3>
            <p className="text-xs text-neutral-500">Top 12 prestadores por importe pagable</p>
          </div>
          {!technicians.length ? <div className="py-12 text-center text-neutral-500 text-sm">Sin liquidaciones.</div> :
          <ResponsiveContainer width="100%" height={330}>
            <BarChart data={technicians.slice(0, 12)} layout="vertical" margin={{ left: 10, right: 15 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#E5E7EB" />
              <XAxis type="number" tick={{ fontSize: 10 }} tickFormatter={v => `$${v}`} />
              <YAxis type="category" dataKey="nombre" width={130} tick={{ fontSize: 10 }} />
              <Tooltip formatter={v => money(v)} />
              <Bar dataKey="pagable" name="Total pagable" fill={CHART_COLORS.primary} radius={[0,4,4,0]} />
            </BarChart>
          </ResponsiveContainer>}
        </Card>
        <Card className="p-5 border border-neutral-200 shadow-none" data-testid="chart-meses">
          <div className="mb-4">
            <h3 className="font-semibold flex items-center gap-2"><TrendingUp className="w-4 h-4 text-blue-700" /> Tendencia mensual</h3>
            <p className="text-xs text-neutral-500">Total pagable y aprobado por mes de solución</p>
          </div>
          {!months.length ? <div className="py-12 text-center text-neutral-500 text-sm">Sin liquidaciones.</div> :
          <ResponsiveContainer width="100%" height={330}>
            <LineChart data={months}>
              <CartesianGrid strokeDasharray="3 3" stroke="#E5E7EB" />
              <XAxis dataKey="periodo" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} tickFormatter={v => `$${v}`} />
              <Tooltip formatter={v => money(v)} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Line type="monotone" dataKey="pagable" name="Pagable" stroke={CHART_COLORS.primary} strokeWidth={2.5} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="aprobado" name="Aprobado" stroke={CHART_COLORS.approved} strokeWidth={2} dot={{ r: 3 }} />
            </LineChart>
          </ResponsiveContainer>}
        </Card>
      </div>

      <Card className="border border-neutral-200 shadow-none overflow-hidden" data-testid="table-liquidaciones">
        <div className="px-5 py-4 border-b border-neutral-200 flex flex-wrap justify-between gap-2">
          <div>
            <h3 className="font-semibold">Detalle de liquidaciones</h3>
            <p className="text-xs text-neutral-500">{numberFmt(detail.total)} liquidaciones según filtros · importes pagables, no necesariamente pagados</p>
          </div>
          <Link className="text-sm text-blue-700 hover:underline flex items-center gap-1" to="/pago-talleres/historial">
            Historial completo <ExternalLink className="w-3 h-3" />
          </Link>
        </div>
        <div className="overflow-x-auto">
          <Table>
            <TableHeader><TableRow className="bg-neutral-50">
              {["Período","Código SAP","Técnico / prestador","Ciudad","Aprobación","Liquidación","Tickets","Total pagable","Creación","Cierre","Usuario cierre","Acción"].map(t =>
                <TableHead className={["Tickets","Total pagable"].includes(t) ? "text-right" : ""} key={t}>{t}</TableHead>)}
            </TableRow></TableHeader>
            <TableBody>
              {detail.items.length === 0 ? <TableRow><TableCell colSpan={12} className="py-10 text-center text-neutral-500">No hay liquidaciones que coincidan con los filtros.</TableCell></TableRow> :
              detail.items.map(x => <TableRow key={x.id}>
                <TableCell className="whitespace-nowrap">{x.periodo}</TableCell>
                <TableCell>{x.tecnico_codigo}</TableCell>
                <TableCell className="font-medium">{x.tecnico_nombre}</TableCell>
                <TableCell>{x.ciudad}</TableCell>
                <TableCell><span className={x.estado_aprobacion === "APROBADO" ? "text-emerald-700 font-semibold" : "text-amber-700 font-semibold"}>
                  {x.estado_aprobacion === "APROBADO" ? "Aprobado" : "En espera"}</span></TableCell>
                <TableCell>{x.estado === "CERRADO" ? "Cerrada" : "Borrador"}</TableCell>
                <TableCell className="text-right font-mono">{numberFmt(x.tickets)}</TableCell>
                <TableCell className="text-right font-mono font-semibold">{money(x.importe_pagable)}</TableCell>
                <TableCell className="whitespace-nowrap">{formatDate(x.created_at)}</TableCell>
                <TableCell className="whitespace-nowrap">{formatDate(x.closed_at)}</TableCell>
                <TableCell>{x.closed_by || "—"}</TableCell>
                <TableCell><Button variant="outline" size="sm" onClick={() => download(x)} disabled={downloading === x.id}>
                  <Download className="w-3 h-3 mr-1" />Excel</Button></TableCell>
              </TableRow>)}
            </TableBody>
          </Table>
        </div>
        <div className="px-5 py-3 border-t flex items-center justify-between">
          <span className="text-xs text-neutral-500">Página {page} de {maxPage}</span>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" disabled={loading || page <= 1} onClick={() => setPage(x => x - 1)}>
              <ChevronLeft className="w-4 h-4 mr-1" />Anterior</Button>
            <Button size="sm" variant="outline" disabled={loading || page >= maxPage} onClick={() => setPage(x => x + 1)}>
              Siguiente<ChevronRight className="w-4 h-4 ml-1" /></Button>
          </div>
        </div>
      </Card>
      <p className="text-xs text-neutral-500">
        Los importes corresponden a CS_Exp y CS_Com. CS_NoPago y PENDIENTE se excluyen del valor económico.
        El estado APROBADO no constituye evidencia de pago efectivo.
      </p>
    </>}
  </div>;
}
