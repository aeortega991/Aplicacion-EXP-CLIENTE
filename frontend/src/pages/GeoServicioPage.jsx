import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/context/AuthContext";
import api, { formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  ArrowLeft, Search, MapPinned, ExternalLink, Upload, AlertTriangle,
  ChevronDown, CheckCircle2, FileDown, LogOut, Map as MapIcon, BookOpen,
} from "lucide-react";
import { toast } from "sonner";

const TYPE_LABELS = {
  "Base REFERENCIAS": "Base de referencias",
  "Base Excel": "Base de referencias",
  "Base territorial": "Base territorial",
  "AMIE (copia pública)": "AMIE · fuente externa",
  "Fuente web": "Fuente web",
  "MSP · Salud 2027": "MSP · Salud 2027",
};
const categories = ["Todos", "Barrios y sectores", "Escuelas y colegios", "Universidades",
  "Estadios y deportes", "Centros comerciales", "Iglesias", "Mercados",
  "Hospitales, clínicas y centros de salud", "Otros lugares", "Parroquia"];
const number = (value) => Number(value || 0).toLocaleString("es-EC");
const normalize = (value) => String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  .toUpperCase().replace(/[^A-Z0-9]+/g, " ").trim();
const safeHttp = (url) => {
  try { const u = new URL(url); return ["https:", "http:"].includes(u.protocol) ? u.toString() : null; }
  catch { return null; }
};
const mapUrl = (name, province, canton) =>
  `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([name, canton, province, "Ecuador"].filter(Boolean).join(", "))}`;
const downloadCsv = (rows, filename) => {
  const cell = (value) => {
    const raw = String(value ?? "");
    const safe = /^[=+\-@]/.test(raw) ? `'${raw}` : raw;
    return `"${safe.replace(/"/g, '""')}"`;
  };
  const csv = rows.map((row) => row.map(cell).join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a"); a.href = url; a.download = filename; a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
};

function GeoCatalogManager({ catalog, user, chosenRecord, province, canton, query, category, onChanged }) {
  const canEdit = Boolean(catalog?.can_edit);
  const [territories, setTerritories] = useState(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState({ provincia: "", canton: "", parroquia: "", referencia: "", categoria: "Otros lugares", aliases: "" });
  const [busy, setBusy] = useState(false);
  const [errorText, setErrorText] = useState("");
  const [masterBusy, setMasterBusy] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState(false);

  const loadTerritories = async () => {
    const { data } = await api.get("/geoservicio/territorios");
    setTerritories(data);
    return data;
  };
  useEffect(() => {
    if (canEdit) loadTerritories().catch((error) => toast.error(formatApiError(error)));
  }, [canEdit, catalog?.master_configured]);

  const start = async (record = null) => {
    setErrorText("");
    try {
      const master = await loadTerritories();
      if (!master.configured) {
        toast.error("Un administrador debe cargar el catálogo Excel antes de registrar referencias.");
        return;
      }
      const rows = master.rows || [];
      const p = record?.p || province || "";
      const c = record?.c || canton || "";
      const h = record?.h || "";
      const validP = rows.some((r) => r.p === p);
      const validC = validP && rows.some((r) => r.p === p && r.c === c);
      const validH = validC && rows.some((r) => r.p === p && r.c === c && r.h === h);
      setEditing(record?.id || null);
      setForm({
        provincia: validP ? p : "", canton: validC ? c : "", parroquia: validH ? h : "",
        referencia: record?.name || query || "",
        categoria: record?.cat || (category !== "Todos" ? category : "Otros lugares"),
        aliases: (record?.aliases || []).join("\n"),
      });
      setOpen(true);
    } catch (error) { toast.error(formatApiError(error)); }
  };
  const options = (rows, key, label) => Array.from(new Map(rows.map((r) => [r[key], r[label]])).entries())
    .sort((a, b) => a[1].localeCompare(b[1], "es"));
  const rows = territories?.rows || [];
  const provinceOptions = options(rows, "p", "province");
  const cantonRows = rows.filter((r) => r.p === form.provincia);
  const cantonOptions = options(cantonRows, "c", "canton");
  const parishRows = cantonRows.filter((r) => r.c === form.canton);
  const selected = parishRows.find((r) => r.h === form.parroquia);
  const route = selected?.state === "ok" ? selected.routes[0] : null;
  const update = (key, value) => {
    setErrorText("");
    setForm((prev) => ({
      ...prev, [key]: value,
      ...(key === "provincia" ? { canton: "", parroquia: "" } : {}),
      ...(key === "canton" ? { parroquia: "" } : {}),
    }));
  };
  const save = async (event) => {
    event.preventDefault();
    if (!route || !form.referencia.trim()) return;
    setBusy(true); setErrorText("");
    try {
      const payload = { ...form, aliases: form.aliases.split("\n").map((a) => a.trim()).filter(Boolean) };
      if (editing) await api.put(`/geoservicio/referencias/${encodeURIComponent(editing)}`, payload);
      else await api.post("/geoservicio/referencias", payload);
      toast.success(editing ? "Referencia actualizada" : "Referencia registrada");
      setOpen(false);
      await onChanged();
    } catch (error) { setErrorText(formatApiError(error)); }
    finally { setBusy(false); }
  };
  const uploadMaster = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!/\.xlsx$/i.test(file.name) || file.size > 15 * 1024 * 1024) {
      toast.error("Selecciona el Excel original .xlsx (máximo 15 MB)."); return;
    }
    if (!window.confirm("Actualizar el maestro BASE_GENERAL complementará el catálogo Excel con datos territoriales confirmados. No se eliminará ninguna referencia. ¿Continuar?")) return;
    setMasterBusy(true);
    try {
      const body = new FormData(); body.append("file", file);
      const { data } = await api.post("/geoservicio/territorios/importar", body, {
        headers: { "Content-Type": "multipart/form-data" }, timeout: 120000,
      });
      toast.success(`BASE_GENERAL cargada: ${number(data.total)} parroquias`);
      if (data.conflicts || data.skipped?.length) {
        toast.warning(`${data.conflicts} asignaciones pendientes y ${data.skipped?.length || 0} filas incompletas. Revisa el maestro.`);
      }
      await loadTerritories();
      await onChanged();
    } catch (error) { toast.error(formatApiError(error)); }
    finally { setMasterBusy(false); }
  };
  const download = async () => {
    setDownloadBusy(true);
    try {
      const { data } = await api.get("/geoservicio/catalogo/descargar", { responseType: "blob", timeout: 120000 });
      if (!(data instanceof Blob) || !(await data.slice(0, 2).text()).startsWith("PK")) throw new Error("El servidor no devolvió un Excel válido");
      const url = URL.createObjectURL(data);
      const a = document.createElement("a");
      a.href = url; a.download = "GeoServicio_Catalogo_Vigente.xlsx";
      document.body.appendChild(a); a.click(); a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { toast.error(formatApiError(error)); }
    finally { setDownloadBusy(false); }
  };
  const selectClass = "w-full border border-neutral-300 bg-white rounded-md p-2 text-sm";
  return (
    <>
      <Card className="p-4 space-y-3 border-neutral-200 shadow-none">
        <div className="flex flex-wrap justify-between gap-3 items-start">
          <div>
            <h2 className="font-semibold">Catálogo de referencias</h2>
            <p className="text-xs text-neutral-500 mt-1">
              {number(catalog?.total)} referencias vigentes · {number(catalog?.manual_count)} nuevas o editadas
            </p>
          </div>
          <div className="flex gap-2 flex-wrap">
            <Button variant="outline" onClick={download} disabled={!catalog?.total || downloadBusy}>
              <FileDown className="w-4 h-4 mr-2"/>{downloadBusy ? "Preparando Excel…" : "Descargar catálogo"}
            </Button>
            {canEdit && (
              <>
                <Button onClick={() => start()} disabled={!catalog?.master_configured} className="bg-red-600 hover:bg-red-700 text-white">
                  Nueva referencia
                </Button>
                <Button variant="outline" onClick={() => start(chosenRecord)} disabled={!chosenRecord?.id || !catalog?.master_configured}>
                  Editar seleccionada
                </Button>
              </>
            )}
          </div>
        </div>
        {canEdit && (
          <div className="flex flex-wrap gap-3 items-center border-t pt-3">
            <div className="flex-1 min-w-48">
              <p className="text-sm font-medium">Maestro territorial</p>
              <p className="text-xs text-neutral-500">
                {catalog?.master_configured ? `${number(territories?.rows?.length)} parroquias · ${number(territories?.conflicts)} pendientes de validación` : "Se genera automáticamente al importar el Excel de búsqueda."}
              </p>
              {!!territories?.skipped?.length && (
                <p className="text-xs text-amber-800 mt-1">Filas incompletas omitidas: {territories.skipped.join(", ")}.</p>
              )}
              {!!territories?.conflicts && (
                <details className="text-xs mt-1 text-amber-900">
                  <summary className="cursor-pointer">Ver territorios en conflicto</summary>
                  <ul className="list-disc pl-4 mt-1">
                    {rows.filter((r) => r.state !== "ok").map((r) => (
                      <li key={`${r.p}-${r.c}-${r.h}`}>{r.province} / {r.canton} / {r.parish}</li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
            {user?.role === "admin" && (
              <label className={`inline-flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm ${masterBusy ? "opacity-50 pointer-events-none" : ""}`}>
                <Upload className="w-4 h-4"/>{masterBusy ? "Cargando Excel…" : "Maestro BASE_GENERAL (opcional)"}
                <input type="file" accept=".xlsx" className="sr-only" disabled={masterBusy} onChange={uploadMaster}/>
              </label>
            )}
          </div>
        )}
      </Card>
      <Dialog open={open} onOpenChange={(value) => { if (!busy) setOpen(value); }}>
        <DialogContent className="max-w-xl max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editing ? "Editar referencia" : "Nueva referencia"}</DialogTitle>
            <DialogDescription>La macrozona se obtiene automáticamente del catálogo territorial.</DialogDescription>
          </DialogHeader>
          <form onSubmit={save} className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="text-sm font-medium">Provincia
                <select required className={selectClass} value={form.provincia} onChange={(e) => update("provincia", e.target.value)}>
                  <option value="">Selecciona provincia</option>
                  {provinceOptions.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                </select>
              </label>
              <label className="text-sm font-medium">Cantón
                <select required className={selectClass} disabled={!form.provincia} value={form.canton} onChange={(e) => update("canton", e.target.value)}>
                  <option value="">Selecciona cantón</option>
                  {cantonOptions.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                </select>
              </label>
              <label className="text-sm font-medium sm:col-span-2">Referencia
                <Input required maxLength={200} value={form.referencia} onChange={(e) => update("referencia", e.target.value)}
                  placeholder="Ej.: Barrio Los Tilos"/>
              </label>
              <label className="text-sm font-medium">Parroquia
                <select required className={selectClass} disabled={!form.canton} value={form.parroquia} onChange={(e) => update("parroquia", e.target.value)}>
                  <option value="">Selecciona parroquia</option>
                  {parishRows.map((r) => <option key={r.h} value={r.h}>{r.parish}{r.state !== "ok" ? " (validar)" : ""}</option>)}
                </select>
              </label>
              <label className="text-sm font-medium">Tipo de referencia
                <select required className={selectClass} value={form.categoria} onChange={(e) => update("categoria", e.target.value)}>
                  {categories.slice(1).map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </label>
            </div>
            <label className="text-sm font-medium block">Otros nombres (opcional)
              <textarea className={selectClass} rows={2} value={form.aliases}
                onChange={(e) => update("aliases", e.target.value)} placeholder="Un nombre alternativo por línea"/>
            </label>
            {route ? (
              <div className="rounded-lg bg-emerald-50 border border-emerald-200 p-3 text-sm">
                <div className="text-xs text-emerald-800">Asignación desde el catálogo territorial</div>
                <div className="font-semibold mt-1">{route.macro}</div>
                <div>{route.cs ? `CS ${route.cs} · ` : ""}{route.type} {route.sla ? `· ${route.sla}` : ""}</div>
                {!!route.days.length && <p className="text-xs mt-1">Días de visita: {route.days.join(", ")}</p>}
              </div>
            ) : selected ? (
              <div className="rounded-lg bg-amber-50 border border-amber-300 p-3 text-sm text-amber-900">
                Esta parroquia tiene una asignación incompleta o en conflicto en el catálogo territorial. Solicita su revisión antes de guardar.
              </div>
            ) : null}
            {errorText && <div role="alert" className="rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-800">{errorText}</div>}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setOpen(false)} disabled={busy}>Cancelar</Button>
              <Button type="submit" disabled={busy || !route || !form.referencia.trim()}>{busy ? "Guardando…" : "Guardar referencia"}</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}

export default function GeoServicioPage() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [catalog, setCatalog] = useState(null);
  const [province, setProvince] = useState("");
  const [canton, setCanton] = useState("");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("Todos");
  const [similar, setSimilar] = useState(false);
  const [results, setResults] = useState([]);
  const [total, setTotal] = useState(0);
  const [ambiguous, setAmbiguous] = useState(false);
  const [hasSimilar, setHasSimilar] = useState(false);
  const [chosen, setChosen] = useState(null);
  const [loading, setLoading] = useState(false);
  const [importing, setImporting] = useState(false);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [showCount, setShowCount] = useState(22);
  const [loadingMore, setLoadingMore] = useState(false);
  const searchKeyRef = useRef("");
  const [refresh, setRefresh] = useState(0);

  const loadCatalog = async () => {
    try {
      const { data } = await api.get("/geoservicio/catalogo");
      setCatalog(data);
    } catch (error) { toast.error(formatApiError(error)); }
  };
  useEffect(() => { loadCatalog(); }, []);

  const selectedProvince = useMemo(() =>
    (catalog?.provinces || []).find((p) => p.id === province), [catalog, province]);
  const cantonName = selectedProvince?.cantons?.find((c) => c.id === canton)?.name;
  const selectedProvinceName = selectedProvince?.name;

  useEffect(() => {
    searchKeyRef.current = JSON.stringify([province, canton, query, category, similar, refresh]);
    setChosen(null);
    setShowCount(22);
    // Never leave results from the previous canton or query available for selection.
    setResults([]); setTotal(0); setHasSimilar(false); setAmbiguous(false);
    if (!province || !canton || !catalog?.configured) {
      setLoading(false);
      return;
    }
    setLoading(true);
    let valid = true;
    const run = async () => {
      try {
        const { data } = await api.get("/geoservicio/buscar", {
          params: { provincia: province, canton, q: query, categoria: category, similares: similar, limite: 100, offset: 0 }
        });
        if (valid) {
          setResults(data.results || []);
          if (query && data.total === 1 && data.results?.length === 1) setChosen(data.results[0]);
          setTotal(data.total || 0);
          setHasSimilar(Boolean(data.has_similar));
          setAmbiguous(Boolean(data.ambiguous));
        }
      } catch (error) {
        if (valid) { setResults([]); setTotal(0); toast.error(formatApiError(error)); }
      } finally { if (valid) setLoading(false); }
    };
    const timer = window.setTimeout(run, query ? 180 : 0);
    return () => { valid = false; window.clearTimeout(timer); };
  }, [province, canton, query, category, similar, catalog?.configured, refresh]);

  const reset = () => {
    setProvince(""); setCanton(""); setQuery(""); setCategory("Todos");
    setSimilar(false); setChosen(null); setShowCount(22); setResults([]); setTotal(0);
  };
  const searchNow = () => { setChosen(null); setRefresh((v) => v + 1); };
  const loadMore = async () => {
    const next = showCount + 22;
    if (next <= results.length || results.length >= total) {
      setShowCount(next);
      return;
    }
    if (loadingMore) return;
    const signature = searchKeyRef.current;
    setLoadingMore(true);
    try {
      const { data } = await api.get("/geoservicio/buscar", {
        params: { provincia: province, canton, q: query, categoria: category,
          similares: similar, limite: 100, offset: results.length }
      });
      if (signature !== searchKeyRef.current) return;
      setResults((previous) => [...previous, ...(data.results || [])]);
      setShowCount(next);
    } catch (error) { toast.error(formatApiError(error)); }
    finally { setLoadingMore(false); }
  };


  const importExcel = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!/\.xlsx$/i.test(file.name) || file.size > 15 * 1024 * 1024) {
      toast.error("Selecciona el Excel .xlsx con la hoja Buscador (máximo 15 MB).");
      return;
    }
    if (!window.confirm("Actualizar el catálogo Excel reemplazará la versión original activa, conservando las referencias nuevas o editadas. ¿Continuar?")) return;
    setImporting(true);
    try {
      const form = new FormData(); form.append("file", file);
      const { data } = await api.post("/geoservicio/catalogo/importar", form, {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 180000,
      });
      toast.success(data.unchanged ? "El catálogo ya está actualizado" : `Catálogo cargado: ${number(data.total)} referencias`);
      reset();
      await loadCatalog();
    } catch (error) { toast.error(formatApiError(error)); }
    finally { setImporting(false); }
  };

  const chosenRecord = chosen?.record;
  const selectedRoute = chosen?.route;
  const externalOnly = chosenRecord && !(chosenRecord.sources || []).some((s) =>
    s === "Base REFERENCIAS" || s === "Base Excel" || s === "Base territorial" || s === "Registro manual");
  const reviewFlag = Boolean(chosenRecord?.healthConflict || chosenRecord?.identityConflict ||
    chosenRecord?.healthNewCanton || chosenRecord?.catalogReview || (chosenRecord?.review || []).length);
  const statusRoute = selectedRoute?.state === "orientativa";
  const copyValue = async (value) => {
    try {
      await navigator.clipboard.writeText(value);
      toast.success("Copiado al portapapeles");
    } catch { toast.error("No fue posible copiar. Selecciona el texto manualmente."); }
  };
  const copyData = () => copyValue([
    chosenRecord.name, chosenRecord.parish, chosenRecord.canton, chosenRecord.province,
    statusRoute ? selectedRoute.macro : "Macrozona pendiente de validación",
    statusRoute ? [selectedRoute.cs && `CS ${selectedRoute.cs}`, selectedRoute.type, (selectedRoute.days || []).join(", ")].filter(Boolean).join(" · ") : "",
  ].filter(Boolean).join("\n"));

  const selectedSources = chosenRecord?.sources?.map((s) => TYPE_LABELS[s] || s) || [];
  const qualityAudit = catalog?.meta?.qualityReview?.audit || [];
  const pendingAudit = catalog?.meta?.audit || [];

  return (
    <div className="min-h-screen bg-neutral-50" data-testid="geoservicio-page">
      <header className="bg-white text-neutral-900 border-b border-neutral-200">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-2.5 flex flex-wrap justify-between gap-4 items-center">
          <div className="flex gap-3 items-center">
            <div className="w-10 h-10 flex items-center justify-center bg-red-600 text-white rounded-md">
              <MapPinned className="w-6 h-6"/>
            </div>
            <div>
              <div className="text-xl font-bold">GeoServicio</div>
              <div className="text-xs text-neutral-500">Experiencia al cliente · Localizador de parroquias</div>
            </div>
          </div>
          <div className="flex gap-2 items-center flex-wrap">
            <a href="#geo-catalogo" onClick={() => { const panel = document.getElementById("geo-catalogo"); if (panel) panel.open = true; }} className="text-sm text-neutral-600 hover:text-red-600 underline">Catálogo</a>
            <Button variant="outline" className="bg-white text-neutral-900 border-neutral-200 hover:bg-neutral-100 hover:text-neutral-900" onClick={() => setSourcesOpen(true)}>
              <BookOpen className="w-4 h-4 mr-2" /> Fuentes y cobertura
            </Button>
            <Button variant="ghost" className="text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
              onClick={() => navigate("/")}>
              <ArrowLeft className="w-4 h-4 mr-1" /> Módulos
            </Button>
            <Button variant="ghost" className="text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
              onClick={logout}><LogOut className="w-4 h-4" /></Button>
          </div>
        </div>
      </header>
      <main className="max-w-7xl mx-auto p-4 sm:p-5 space-y-3">
        <div className="flex flex-wrap gap-4 justify-between items-start">
          <div>
            <div className="text-xs font-semibold tracking-widest text-neutral-500">CALL CENTER / SERVICIO TÉCNICO</div>
            <h1 className="text-3xl font-bold mt-1 text-neutral-900">Encuentra la parroquia</h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-3xl">Busca un lugar que el cliente conozca y verifica el territorio antes de preasignar su ruta.</p>
          </div>
          <Card className="p-3 min-w-[210px] border-neutral-200 shadow-none">
            <div className="text-xs text-neutral-500">Catálogo {catalog?.configured ? "disponible" : "pendiente"}</div>
            <div className="text-3xl font-bold mt-1">{catalog?.configured ? number(catalog.total) : "—"}</div>
            <div className="text-xs text-neutral-500">referencias y territorios consultables</div>
            <div className="text-xs text-neutral-500 mt-1">
              {catalog?.configured ? `${catalog.provinces.length} provincias · ${catalog.provinces.reduce((sum, p) => sum + p.cantons.length, 0)} cantones` : "Importa el Excel de búsqueda"}
            </div>
          </Card>
        </div>

        {!catalog?.original_configured && (
          <Card className="p-5 border-amber-300 bg-amber-50 shadow-none">
            <h2 className="font-bold">Catálogo inicial pendiente</h2>
            <p className="text-sm mt-1">Un administrador debe importar el Excel con la hoja Buscador para activar la consulta.</p>
          </Card>
        )}
        <Card className="p-4 sm:p-5 space-y-3 border-neutral-200 shadow-none">
          <div className="flex justify-between items-center">
            <h2 className="font-semibold text-lg flex items-center gap-2"><Search className="w-5 h-5 text-red-600"/> Ubicación y referencia</h2>
            <Button variant="ghost" size="sm" onClick={reset}>Limpiar búsqueda</Button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-[1fr_1.2fr_2fr] gap-4">
            <div className="space-y-1">
              <label className="text-sm font-semibold">Provincia</label>
              <Select value={province} onValueChange={(v) => { setProvince(v); setCanton(""); setQuery(""); setSimilar(false); }}>
                <SelectTrigger data-testid="geo-province"><SelectValue placeholder="Elige una provincia" /></SelectTrigger>
                <SelectContent className="max-h-72">
                  {(catalog?.provinces || []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <label className="text-sm font-semibold">Cantón</label>
              <Select value={canton} onValueChange={(v) => { setCanton(v); setQuery(""); setSimilar(false); }} disabled={!province}>
                <SelectTrigger data-testid="geo-canton"><SelectValue placeholder="Elige un cantón" /></SelectTrigger>
                <SelectContent className="max-h-72">
                  {(selectedProvince?.cantons || []).map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <label className="text-sm font-semibold">Referencia del cliente</label>
              <div className="flex gap-2">
                <Input data-testid="geo-query" value={query}
                  onChange={(e) => { setQuery(e.target.value); setSimilar(false); }}
                  onKeyDown={(e) => { if (e.key === "Enter") searchNow(); }}
                  disabled={!canton} placeholder="Ej.: estadio, barrio, hospital, colegio…"/>
                <Button type="button" className="bg-red-600 hover:bg-red-700 text-white" onClick={searchNow} disabled={!canton}><Search className="w-4 h-4 mr-1"/> Buscar</Button>
              </div>
            </div>
          </div>
          <div className="text-xs font-semibold text-neutral-700">Tipo de referencia <span className="font-normal text-neutral-500">Opcional</span></div>
          <div className="flex flex-wrap gap-1.5">
            {categories.map((c) => (
              <Button key={c} type="button" size="sm" variant={category === c ? "default" : "outline"}
                className={category === c ? "bg-red-600 hover:bg-red-700 text-white" : ""}
                onClick={() => { setCategory(c); setSimilar(false); }}>{c}</Button>
            ))}
          </div>
          <div className="text-xs text-neutral-500">Prueba con referencias conocidas de la provincia y el cantón seleccionados.</div>
        </Card>

        <div className="grid grid-cols-1 lg:grid-cols-[1.55fr_1fr] gap-4 items-start">
          <Card className="p-4 sm:p-5 space-y-3 min-h-[290px] border-neutral-200 shadow-none">
            <div className="flex flex-wrap justify-between gap-2 items-center">
              <div><h2 className="font-semibold text-lg text-neutral-900">Referencias encontradas</h2><p className="text-xs text-neutral-500">Selecciona la referencia correcta para ver la parroquia.</p></div>
              <Badge variant="secondary">{loading ? "Buscando…" : `${number(total)} ${total === 1 ? "resultado" : "resultados"}`}</Badge>
            </div>
            {!province || !canton ? <p className="text-neutral-500 text-sm py-10 text-center">Selecciona provincia y cantón para comenzar.</p> : (
              <>
                {ambiguous && <div className="border border-amber-300 bg-amber-50 rounded p-3 text-sm text-amber-900">
                  Hay coincidencias en varias parroquias. Confirma el nombre completo, barrio y calles con el cliente.
                </div>}
                {hasSimilar && !similar && <Button variant="outline" size="sm" onClick={() => setSimilar(true)}>
                  Mostrar coincidencias parecidas
                </Button>}
                {results.length ? (
                  <div className="space-y-2 max-h-[620px] overflow-y-auto">
                    {results.slice(0, showCount).map((match, idx) => (
                      <button key={match.record.id || idx} type="button" onClick={() => setChosen(match)}
                        className={`w-full rounded-lg p-3 border text-left hover:border-red-600 ${chosen === match ? "bg-red-50 border-red-600 border-l-4" : "bg-white border-neutral-200"}`}>
                        <div className="flex items-start justify-between gap-2">
                          <div className="font-semibold text-sm">{match.record.name}</div>
                          <span className="text-xs font-semibold text-neutral-900 shrink-0">{match.record.parish}</span>
                        </div>
                        <p className="text-xs text-neutral-500 mt-1">{match.record.cat} · {match.kind}</p>
                        {match.duplicate && <div className="text-xs text-amber-800 mt-1">Nombre duplicado en la misma parroquia</div>}
                        {match.record.healthConflict || match.record.identityConflict || match.record.catalogReview || match.ambiguous ? (
                          <div className="text-xs text-amber-800 mt-1">Ubicación por confirmar</div>
                        ) : null}
                      </button>
                    ))}
                    {total > showCount && <Button type="button" variant="outline" className="w-full" disabled={loadingMore}
                      onClick={loadMore}>
                      <ChevronDown className="w-4 h-4 mr-2" /> {loadingMore ? "Cargando…" : "Ver más resultados"}
                    </Button>}
                    {total > results.length && <p className="text-xs text-neutral-500">Resultados paginados: puedes mostrar más o escribir un nombre más específico.</p>}
                  </div>
                ) : <p className="text-sm text-neutral-500 py-10 text-center">
                  {loading ? "Buscando referencias…" : "No hay coincidencias. Prueba con otra referencia y no asignes una parroquia por suposición."}
                </p>}
                {!loading && query && !results.length &&
                  <a href={mapUrl(query, selectedProvinceName, cantonName)} target="_blank" rel="noreferrer" className="text-sm text-red-600 underline">Consultar referencia en Google Maps</a>}
              </>
            )}
          </Card>

          <Card className="p-4 sm:p-5 space-y-3 border-neutral-200 shadow-none">
            <h2 className="font-semibold text-lg flex items-center gap-2"><MapPinned className="w-5 h-5 text-red-600"/> Parroquia sugerida</h2>
            {!chosenRecord ? (
              <div className="text-center text-neutral-500 text-sm py-12">
                Selecciona una referencia de la lista para consultar territorio y macrozona.
              </div>
            ) : (
              <>
                <div className="space-y-1 border-b pb-3">
                  {statusRoute && <Badge variant="secondary" className="bg-emerald-100 text-emerald-800">Coincidencia en base interna</Badge>}
                  <div className="text-xs font-semibold text-neutral-500 uppercase">Parroquia sugerida</div>
                  <div className="font-bold text-2xl text-neutral-900">{chosenRecord.parish}</div>
                  <p className="text-xs text-neutral-500">{chosenRecord.canton} · {chosenRecord.province}</p>
                </div>
                <div className="space-y-1">
                  <div className="text-xs font-semibold uppercase text-neutral-500">Referencia seleccionada</div>
                  <div className="font-semibold text-sm">{chosenRecord.name}</div>
                  <p className="text-xs text-neutral-500">{selectedSources.join(" · ")}{chosenRecord.origin === "nueva" ? " · Nueva" : chosenRecord.origin === "editada" ? " · Editada" : ""}</p>
                </div>
                <div className={`p-3 border rounded-lg ${statusRoute ? "bg-emerald-50 border-emerald-200" : "bg-amber-50 border-amber-300"}`}>
                  <div className="text-xs text-neutral-600 mb-1">MACROZONA OPERATIVA</div>
                  {statusRoute ? (
                    <>
                      <div className="font-bold">{selectedRoute.macro || "Sin definir"}</div>
                      <div className="text-sm mt-1">{selectedRoute.cs ? `CS ${selectedRoute.cs} · ` : ""}{selectedRoute.type === "FORANEO" ? "Foráneo" : selectedRoute.type === "URBANO" ? "Urbano" : (selectedRoute.type || "Sin tipo")}</div>
                      {selectedRoute.sla && <div className="text-xs mt-1">SLA: {selectedRoute.sla}</div>}
                      {!!selectedRoute.days?.length && <div className="text-xs mt-1">Días de visita: {selectedRoute.days.join(", ")}</div>}
                    </>
                  ) : <div className="text-amber-900"><div className="font-semibold">Asignación pendiente de validación</div>
                    {(chosenRecord.routes || []).map((r, i) => <p key={i} className="text-xs mt-1">{r.macro} {r.cs ? `· ${r.cs}` : ""} · {r.type}</p>)}
                  </div>}
                  <p className="text-xs mt-2 text-neutral-600">{selectedRoute?.message}</p>
                </div>
                {chosen.duplicate && <div className="text-xs text-amber-800">Hay otra referencia con el mismo nombre en esta parroquia.</div>}
                {(reviewFlag || chosen.ambiguous || (chosen.score < 70 && query) || externalOnly) &&
                  <div className="border border-amber-300 bg-amber-50 p-3 rounded text-sm text-amber-900">
                    <AlertTriangle className="inline w-4 h-4 mr-1"/>
                    La referencia puede corresponder a otra parroquia o necesita confirmación en campo.
                    {(chosenRecord.review || []).map((note, idx) => <p key={idx} className="text-xs mt-1">{note}</p>)}
                  </div>}
                {!!chosenRecord.codes?.length && <div className="text-xs text-neutral-600">Códigos: {chosenRecord.codes.join(" · ")}</div>}
                {!!chosenRecord.aliases?.length && <div className="text-xs text-neutral-600">Otros nombres: {chosenRecord.aliases.join(" · ")}</div>}
                
                <div className="grid grid-cols-2 gap-2">
                  <Button className="bg-red-600 hover:bg-red-700 text-white" onClick={() => copyValue(chosenRecord.parish)}>Copiar parroquia</Button>
                  <Button variant="outline" onClick={copyData}>Copiar datos</Button>
                </div>
                <div className="flex flex-wrap gap-3">
                  <a href={mapUrl(chosenRecord.name, chosenRecord.province, chosenRecord.canton)} target="_blank" rel="noreferrer"
                    className="text-sm w-full justify-center border border-red-600 rounded-md p-2 text-red-600 inline-flex items-center gap-1"><MapIcon className="w-4 h-4"/> Ver ubicación en Google Maps</a>
                  {(chosenRecord.urls || []).map((url, idx) => safeHttp(url) &&
                    <a key={idx} href={safeHttp(url)} target="_blank" rel="noreferrer" className="text-sm underline text-red-600 inline-flex items-center gap-1">
                      Fuente {idx + 1} <ExternalLink className="w-3 h-3"/>
                    </a>)}
                </div>
              </>
            )}
            <div className="p-3 bg-amber-50 border border-amber-200 rounded text-xs text-amber-900">
              <b>Importante:</b> una referencia cercana puede estar en una parroquia distinta a la vivienda. Valida barrio y calles antes de registrar el ticket.
            </div>
          </Card>
        </div>
        <details id="geo-catalogo" className="border border-neutral-200 rounded-lg bg-white" open={!catalog?.original_configured ? true : undefined}>
          <summary className="cursor-pointer p-3 text-sm font-semibold text-red-600">Catálogo · Descargar, crear o actualizar referencias</summary>
          <div className="p-3 pt-0 space-y-3">
        {user?.role === "admin" && (
          <Card className="p-3 flex flex-wrap items-center gap-3 border-neutral-200 shadow-none">
            <Upload className="w-5 h-5 text-red-600"/>
            <div className="flex-1 min-w-48">
              <div className="text-sm font-medium">Actualizar base de búsqueda</div>
              <p className="text-xs text-neutral-500">Excel .xlsx con la hoja Buscador y las ocho columnas del formato. Se conservan altas y correcciones manuales.</p>
            </div>
            <label className={`inline-flex cursor-pointer items-center gap-2 rounded-md bg-red-600 hover:bg-red-700 text-white px-3 py-2 text-sm ${importing ? "opacity-50 pointer-events-none" : ""}`}>
              <Upload className="w-4 h-4"/>{importing ? "Importando…" : "Importar Excel"}
              <input type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" className="sr-only" disabled={importing} onChange={importExcel}/>
            </label>
          </Card>
        )}

        <GeoCatalogManager catalog={catalog} user={user} chosenRecord={chosenRecord}
          province={province} canton={canton} query={query} category={category}
          onChanged={async () => { await loadCatalog(); setRefresh((v) => v + 1); }}/>

          </div>
        </details>
        <div className="text-xs text-neutral-500 text-center pb-5">GeoServicio · Consulta territorial · Fuentes externas y mapas requieren conexión. No asigna rutas automáticamente.</div>
      </main>

      <Dialog open={sourcesOpen} onOpenChange={setSourcesOpen}>
        <DialogContent className="max-w-2xl max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Fuentes y cobertura</DialogTitle>
            <DialogDescription>Metadatos y auditorías conservados del catálogo original.</DialogDescription>
          </DialogHeader>
          {catalog?.meta ? (
            <div className="space-y-4 text-sm">
              <div><b>{number(catalog.meta.total)} referencias</b> · {catalog.provinces.length} provincias · {catalog.provinces.reduce((sum, p) => sum + p.cantons.length, 0)} cantones</div>
              <div className="space-y-2">
                {Object.entries(catalog.meta.sources || {}).map(([name, count]) =>
                  <div key={name} className="flex justify-between gap-3 border-b pb-1">
                    <span>{TYPE_LABELS[name] || name}</span><b>{number(count)}</b>
                  </div>)}
              </div>
              {!!qualityAudit.length && <Button variant="outline" onClick={() => downloadCsv(
                [["Estado", "Provincia", "Cantón", "Referencia", "Parroquias", "Registros originales", "Categorías", "Fuentes", "Códigos", "Observación", "Enlaces"], ...qualityAudit],
                "Auditoria_Duplicados_GeoServicio.csv")}>
                <FileDown className="w-4 h-4 mr-2" /> Descargar auditoría de duplicados
              </Button>}
              {!!pendingAudit.length && <Button variant="outline" onClick={() => downloadCsv(
                [["Provincia", "Cantón", "Parroquia", "Motivo", "Referencias"],
                  ...pendingAudit.map((r) => [r.province, r.canton, r.parish, r.reason, r.references])],
                "Auditoria_Referencias_Pendientes.csv")}>
                <FileDown className="w-4 h-4 mr-2" /> Descargar referencias pendientes
              </Button>}
              <p className="text-xs text-neutral-500">Estas auditorías se conservan como pendientes; el sistema no asigna equivalencias territoriales no verificadas.</p>
            </div>
          ) : <p className="text-neutral-500 text-sm">Importa el Excel para consultar sus fuentes.</p>}
        </DialogContent>
      </Dialog>
    </div>
  );
}



