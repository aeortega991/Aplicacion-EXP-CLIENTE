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
  ChevronDown, CheckCircle2, FileDown, LogOut, Map, BookOpen,
} from "lucide-react";
import { toast } from "sonner";

const TYPE_LABELS = {
  "Base REFERENCIAS": "Base de referencias",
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
    if (!province || !canton || !catalog?.configured) {
      setResults([]); setTotal(0); setHasSimilar(false); setAmbiguous(false);
      return;
    }
    let valid = true;
    const run = async () => {
      setLoading(true);
      try {
        const { data } = await api.get("/geoservicio/buscar", {
          params: { provincia: province, canton, q: query, categoria: category, similares: similar, limite: 100, offset: 0 }
        });
        if (valid) {
          setResults(data.results || []);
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


  const importHtml = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!/\.html?$/i.test(file.name) || file.size > 13 * 1024 * 1024) {
      toast.error("Selecciona el HTML portátil original (máximo 13 MB).");
      return;
    }
    if (!window.confirm("Importar el catálogo GeoServicio reemplazará la versión activa después de validar todos los registros. ¿Continuar?")) return;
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
    s === "Base REFERENCIAS" || s === "Base territorial");
  const reviewFlag = Boolean(chosenRecord?.healthConflict || chosenRecord?.identityConflict ||
    chosenRecord?.healthNewCanton || (chosenRecord?.review || []).length);
  const statusRoute = selectedRoute?.state === "orientativa";
  const selectedSources = chosenRecord?.sources?.map((s) => TYPE_LABELS[s] || s) || [];
  const qualityAudit = catalog?.meta?.qualityReview?.audit || [];
  const pendingAudit = catalog?.meta?.audit || [];

  return (
    <div className="min-h-screen bg-slate-50" data-testid="geoservicio-page">
      <header className="bg-[#102c44] text-white border-b-[3px] border-teal-500">
        <div className="max-w-7xl mx-auto px-4 sm:px-8 py-4 flex flex-wrap justify-between gap-4 items-center">
          <div className="flex gap-3 items-center">
            <div className="w-10 h-10 flex items-center justify-center bg-teal-700 rounded-lg">
              <MapPinned className="w-6 h-6"/>
            </div>
            <div>
              <div className="text-xl font-bold">GeoServicio</div>
              <div className="text-xs text-slate-300">Experiencia al cliente · Localizador de parroquias</div>
            </div>
          </div>
          <div className="flex gap-2 items-center flex-wrap">
            <span className="text-sm text-slate-200">Ecuador</span>
            <Button variant="outline" className="text-slate-900" onClick={() => setSourcesOpen(true)}>
              <BookOpen className="w-4 h-4 mr-2" /> Fuentes y cobertura
            </Button>
            <Button variant="ghost" className="text-white hover:text-slate-900"
              onClick={() => navigate("/")}>
              <ArrowLeft className="w-4 h-4 mr-1" /> Módulos
            </Button>
            <Button variant="ghost" className="text-white hover:text-slate-900"
              onClick={logout}><LogOut className="w-4 h-4" /></Button>
          </div>
        </div>
      </header>
      <main className="max-w-7xl mx-auto p-4 sm:p-8 space-y-5">
        <div className="flex flex-wrap gap-4 justify-between items-start">
          <div>
            <div className="text-xs font-semibold tracking-widest text-teal-700">CALL CENTER / SERVICIO TÉCNICO</div>
            <h1 className="text-3xl font-bold mt-2">Encuentra la parroquia</h1>
            <p className="text-sm text-neutral-500 mt-2 max-w-3xl">Busca un lugar que el cliente conozca y verifica el territorio antes de preasignar su ruta.</p>
          </div>
          <Card className="p-4 min-w-[210px]">
            <div className="text-xs text-neutral-500">Catálogo {catalog?.configured ? "disponible" : "pendiente"}</div>
            <div className="text-3xl font-bold mt-1">{catalog?.configured ? number(catalog.meta?.total) : "—"}</div>
            <div className="text-xs text-neutral-500">referencias y territorios consultables</div>
            <div className="text-xs text-neutral-500 mt-1">
              {catalog?.configured ? `${catalog.provinces.length} provincias · ${catalog.provinces.reduce((sum, p) => sum + p.cantons.length, 0)} cantones` : "Importa el HTML original"}
            </div>
          </Card>
        </div>

        {!catalog?.configured && (
          <Card className="p-5 border-amber-300 bg-amber-50">
            <h2 className="font-bold">Catálogo inicial pendiente</h2>
            <p className="text-sm mt-1">Para preservar todas las referencias verificadas, un administrador debe importar una vez el archivo GeoServicio_Consulta_Parroquias_Portable.html.</p>
          </Card>
        )}
        {user?.role === "admin" && (
          <Card className="p-3 flex flex-wrap items-center gap-3">
            <Upload className="w-5 h-5 text-teal-700"/>
            <div className="flex-1 min-w-48">
              <div className="text-sm font-medium">Administrar catálogo territorial</div>
              <p className="text-xs text-neutral-500">Importar o actualizar desde el HTML original, conservando las advertencias y equivalencias auditadas.</p>
            </div>
            <label className={`inline-flex cursor-pointer items-center gap-2 rounded-md bg-[#102c44] text-white px-3 py-2 text-sm ${importing ? "opacity-50 pointer-events-none" : ""}`}>
              <Upload className="w-4 h-4"/>{importing ? "Importando…" : "Importar HTML"}
              <input type="file" accept=".html,text/html" className="sr-only" disabled={importing} onChange={importHtml}/>
            </label>
          </Card>
        )}

        <Card className="p-4 sm:p-6 space-y-4">
          <div className="flex justify-between items-center">
            <h2 className="font-semibold text-lg flex items-center gap-2"><Search className="w-5 h-5 text-teal-700"/> Ubicación y referencia</h2>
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
                <Button type="button" onClick={searchNow} disabled={!canton}><Search className="w-4 h-4"/></Button>
              </div>
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {categories.map((c) => (
              <Button key={c} type="button" size="sm" variant={category === c ? "default" : "outline"}
                className={category === c ? "bg-teal-700 hover:bg-teal-800" : ""}
                onClick={() => { setCategory(c); setSimilar(false); }}>{c}</Button>
            ))}
          </div>
          <div className="text-xs text-neutral-500">Prueba con referencias conocidas de la provincia y el cantón seleccionados.</div>
        </Card>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <Card className="p-4 sm:p-5 space-y-3">
            <div className="flex flex-wrap justify-between gap-2 items-center">
              <h2 className="font-semibold text-lg">Referencias encontradas</h2>
              <Badge variant="secondary">{loading ? "Buscando…" : `${number(total)} resultados`}</Badge>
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
                      <button key={idx} type="button" onClick={() => setChosen(match)}
                        className={`w-full rounded-lg p-3 border text-left hover:border-teal-600 ${chosen === match ? "bg-teal-50 border-teal-600" : "bg-white border-neutral-200"}`}>
                        <div className="flex items-start justify-between gap-2">
                          <div className="font-semibold text-sm">{match.record.name}</div>
                          <Badge variant="secondary" className="shrink-0">{match.kind}</Badge>
                        </div>
                        <p className="text-xs text-neutral-500 mt-1">{match.record.cat}</p>
                        <div className="text-xs mt-1 text-slate-700">
                          Parroquia: <b>{match.record.parish}</b>
                        </div>
                        {match.record.healthConflict || match.record.identityConflict || match.ambiguous ? (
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
                  <a href={mapUrl(query, selectedProvinceName, cantonName)} target="_blank" rel="noreferrer" className="text-sm text-blue-700 underline">Consultar referencia en Google Maps</a>}
              </>
            )}
          </Card>

          <Card className="p-4 sm:p-5 space-y-4">
            <h2 className="font-semibold text-lg flex items-center gap-2"><MapPinned className="w-5 h-5 text-teal-700"/> Parroquia sugerida</h2>
            {!chosenRecord ? (
              <div className="text-center text-neutral-500 text-sm py-12">
                Selecciona una referencia de la lista para consultar territorio y macrozona.
              </div>
            ) : (
              <>
                <div className="space-y-1">
                  <div className="text-xs text-neutral-500">Referencia seleccionada</div>
                  <div className="font-bold text-xl">{chosenRecord.name}</div>
                  <div className="text-xs text-neutral-500">{chosenRecord.cat} · {chosen.kind}</div>
                </div>
                <div className="grid grid-cols-2 gap-3 text-sm">
                  <div><div className="text-xs text-neutral-500">Provincia</div><b>{chosenRecord.province}</b></div>
                  <div><div className="text-xs text-neutral-500">Cantón</div><b>{chosenRecord.canton}</b></div>
                  <div className="col-span-2"><div className="text-xs text-neutral-500">Parroquia</div><b>{chosenRecord.parish}</b></div>
                </div>
                <div className={`p-3 border rounded-lg ${statusRoute ? "bg-teal-50 border-teal-200" : "bg-amber-50 border-amber-300"}`}>
                  <div className="text-xs text-neutral-600 mb-1">Macrozona / Centro de servicio</div>
                  {statusRoute ? (
                    <>
                      <div className="font-bold">{selectedRoute.macro || "Sin definir"}</div>
                      <div className="text-sm mt-1">CS {selectedRoute.cs || "—"} · {selectedRoute.type === "FORANEO" ? "Foráneo" : selectedRoute.type === "URBANO" ? "Urbano" : (selectedRoute.type || "Sin tipo")}</div>
                      {!!selectedRoute.days?.length && <div className="text-xs mt-1">Días de visita: {selectedRoute.days.join(", ")}</div>}
                    </>
                  ) : <div className="font-semibold text-amber-900">Asignación pendiente de validación</div>}
                  <p className="text-xs mt-2 text-neutral-600">{selectedRoute?.message}</p>
                </div>
                {(reviewFlag || chosen.ambiguous || chosen.score < 70 || externalOnly) &&
                  <div className="border border-amber-300 bg-amber-50 p-3 rounded text-sm text-amber-900">
                    <AlertTriangle className="inline w-4 h-4 mr-1"/>
                    La referencia puede corresponder a otra parroquia o necesita confirmación en campo.
                    {(chosenRecord.review || []).map((note, idx) => <p key={idx} className="text-xs mt-1">{note}</p>)}
                  </div>}
                {!!chosenRecord.codes?.length && <div className="text-xs text-neutral-600">Códigos: {chosenRecord.codes.join(" · ")}</div>}
                {!!chosenRecord.aliases?.length && <div className="text-xs text-neutral-600">Otros nombres: {chosenRecord.aliases.join(" · ")}</div>}
                <div className="text-xs text-neutral-500">Fuentes: {selectedSources.join(" · ")}</div>
                <div className="flex flex-wrap gap-3">
                  <a href={mapUrl(chosenRecord.name, chosenRecord.province, chosenRecord.canton)} target="_blank" rel="noreferrer"
                    className="text-sm underline text-blue-700 inline-flex items-center gap-1"><Map className="w-4 h-4"/> Ver en mapas</a>
                  {(chosenRecord.urls || []).map((url, idx) => safeHttp(url) &&
                    <a key={idx} href={safeHttp(url)} target="_blank" rel="noreferrer" className="text-sm underline text-blue-700 inline-flex items-center gap-1">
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
              <div><b>{number(catalog.meta.total)} referencias</b> · {catalog.provinces.length} provincias · 223 cantones</div>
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
          ) : <p className="text-neutral-500 text-sm">Importa el catálogo para consultar sus fuentes.</p>}
        </DialogContent>
      </Dialog>
    </div>
  );
}
