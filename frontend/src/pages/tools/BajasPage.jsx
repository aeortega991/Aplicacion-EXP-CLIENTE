import { useEffect, useMemo, useState } from "react";
import api, { formatApiError, money } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Ban, CheckCircle2, Search } from "lucide-react";
import { toast } from "sonner";

export default function BajasPage() {
  const [rows, setRows] = useState([]);
  const [technicians, setTechnicians] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [technicianId, setTechnicianId] = useState("__all__");
  const [selectedIds, setSelectedIds] = useState([]);
  const [q, setQ] = useState("");
  const [confirm, setConfirm] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const load = async () => {
    const [tools, techs, current] = await Promise.all([
      api.get("/tools/tools"),
      api.get("/tools/technicians"),
      api.get("/tools/reports/current"),
    ]);
    setRows(tools.data);
    setTechnicians(techs.data);
    setAssignments(current.data);
    setSelectedIds([]);
  };

  useEffect(() => {
    load().catch((err) => toast.error(formatApiError(err)));
  }, []);

  const activeByTool = useMemo(() => {
    const map = new Map();
    assignments.forEach((a) => {
      if (a.tool_id && a.technician_id) map.set(a.tool_id, a);
    });
    return map;
  }, [assignments]);

  const filtered = useMemo(() => {
    const search = q.trim().toLowerCase();
    return rows.filter((r) => {
      if (technicianId !== "__all__" && activeByTool.get(r.id)?.technician_id !== technicianId) return false;
      if (!search) return true;
      const a = activeByTool.get(r.id);
      return [r.tool_id, r.marca, r.modelo, r.serie, a?.technician_nombre, a?.technician_apellido]
        .some((v) => String(v || "").toLowerCase().includes(search));
    });
  }, [rows, technicianId, activeByTool, q]);

  // Nunca incluir herramientas inactivas en una baja masiva.
  const eligibleIds = useMemo(() => filtered.filter((r) => r.estado === "Activa").map((r) => r.id), [filtered]);
  const selectedEligible = useMemo(
    () => selectedIds.filter((id) => eligibleIds.includes(id)),
    [selectedIds, eligibleIds]
  );
  const allSelected = eligibleIds.length > 0 && eligibleIds.every((id) => selectedEligible.includes(id));

  const onTechnicianChange = (value) => {
    setTechnicianId(value);
    setSelectedIds([]);
  };
  const onSearchChange = (event) => {
    setQ(event.target.value);
    setSelectedIds([]);
  };
  const toggleOne = (id, checked) => {
    setSelectedIds((previous) => checked ? [...new Set([...previous, id])] : previous.filter((x) => x !== id));
  };
  const toggleAll = (checked) => {
    setSelectedIds(checked ? eligibleIds : []);
  };

  const execute = async () => {
    if (!confirm || submitting) return;
    const bulk = confirm.mode === "bulk";
    const ids = bulk ? selectedEligible : [confirm.tool.id];
    if (!ids.length) { setConfirm(null); return; }
    const action = !bulk && confirm.tool.estado !== "Activa" ? "reactivate" : "deactivate";
    setSubmitting(true);
    try {
      const { data } = await api.post("/tools/tools/bulk-deactivate", { tool_ids: ids, action });
      toast.success(action === "deactivate"
        ? `${data.modified} herramienta(s) dadas de baja`
        : "Herramienta reactivada e ingresada a Bodega Central");
      setConfirm(null);
      await load();
    } catch (err) {
      toast.error(formatApiError(err));
      // Actualizar inventario y asignaciones, ya que el servidor pudo procesar parte del lote.
      try { await load(); } catch (_) { /* Conservar el error principal */ }
      setConfirm(null);
    } finally {
      setSubmitting(false);
    }
  };

  const bulkValue = rows.filter((r) => selectedEligible.includes(r.id))
    .reduce((total, r) => total + Number(r.valor || 0), 0);

  return (
    <div className="p-8 space-y-6" data-testid="tools-bajas">
      <div>
        <div className="text-xs uppercase tracking-widest text-neutral-500 mb-1">Operación</div>
        <h1 className="text-3xl font-bold tracking-tight flex items-center gap-2">
          <Ban className="w-7 h-7 text-red-600" /> Bajas de Herramientas
        </h1>
        <p className="text-sm text-neutral-500 mt-1">
          Filtra las herramientas asignadas a un técnico, selecciona varias y dales de baja en una sola operación.
          Las herramientas inactivas no pueden asignarse.
        </p>
      </div>

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <div className="text-xs font-medium">Técnico</div>
            <Select value={technicianId} onValueChange={onTechnicianChange}>
              <SelectTrigger className="w-72" data-testid="bajas-tecnico-filter">
                <SelectValue placeholder="Todos los técnicos" />
              </SelectTrigger>
              <SelectContent className="max-h-72">
                <SelectItem value="__all__">Todos los técnicos</SelectItem>
                {technicians.map((t) => (
                  <SelectItem key={t.id} value={t.id}>
                    {t.codigo ? `${t.codigo} — ` : ""}{t.nombre} {t.apellido}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <div className="text-xs font-medium">Buscar herramienta</div>
            <div className="relative">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-neutral-400" />
              <Input placeholder="ID, marca, modelo, serie…" value={q} onChange={onSearchChange} className="pl-10 w-64" />
            </div>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <div className="text-right text-sm">
            <div><b>{selectedEligible.length}</b> seleccionadas</div>
            <div className="text-neutral-500">Valor: {money(bulkValue)}</div>
          </div>
          <Button className="bg-red-600 hover:bg-red-700 text-white gap-2"
            disabled={!selectedEligible.length || submitting}
            onClick={() => setConfirm({ mode: "bulk" })}
            data-testid="bajas-mass-button">
            <Ban className="w-4 h-4" /> Dar de baja ({selectedEligible.length})
          </Button>
        </div>
      </div>

      <Card className="border border-neutral-200 shadow-none overflow-hidden">
        <Table>
          <TableHeader>
            <TableRow className="bg-neutral-50">
              <TableHead className="w-10">
                <Checkbox aria-label="Seleccionar todas las herramientas activas filtradas"
                  checked={allSelected ? true : selectedEligible.length > 0 ? "indeterminate" : false}
                  onCheckedChange={(checked) => toggleAll(checked === true)}
                  disabled={!eligibleIds.length} />
              </TableHead>
              <TableHead className="text-xs uppercase tracking-wider">ID</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Marca</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Modelo</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Serie</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Técnico asignado</TableHead>
              <TableHead className="text-right text-xs uppercase tracking-wider">Valor</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Estado actual</TableHead>
              <TableHead className="text-right text-xs uppercase tracking-wider">Acción</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.length === 0 ? (
              <TableRow><TableCell colSpan={9} className="py-8 text-center text-neutral-500">
                No hay herramientas que coincidan con el filtro.
              </TableCell></TableRow>
            ) : filtered.map((r) => {
              const a = activeByTool.get(r.id);
              return (
                <TableRow key={r.id}>
                  <TableCell>
                    <Checkbox aria-label={`Seleccionar ${r.tool_id}`}
                      checked={selectedEligible.includes(r.id)}
                      onCheckedChange={(checked) => toggleOne(r.id, checked === true)}
                      disabled={r.estado !== "Activa"} />
                  </TableCell>
                  <TableCell className="font-mono">{r.tool_id}</TableCell>
                  <TableCell className="font-medium">{r.marca}</TableCell>
                  <TableCell>{r.modelo || "—"}</TableCell>
                  <TableCell className="font-mono text-xs">{r.serie || "—"}</TableCell>
                  <TableCell>{a ? `${a.technician_nombre || ""} ${a.technician_apellido || ""}`.trim() : "—"}</TableCell>
                  <TableCell className="text-right font-mono">{money(r.valor)}</TableCell>
                  <TableCell>
                    <Badge className={r.estado === "Activa" ? "bg-emerald-100 text-emerald-800" : "bg-red-100 text-red-800"}>
                      {r.estado}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right">
                    <Button variant={r.estado === "Activa" ? "outline" : "default"} size="sm"
                      disabled={submitting}
                      className={r.estado === "Activa" ? "" : "bg-emerald-600 hover:bg-emerald-700 text-white"}
                      onClick={() => setConfirm({ mode: "single", tool: r })}
                      data-testid={`toggle-${r.tool_id}`}>
                      {r.estado === "Activa"
                        ? <><Ban className="w-3 h-3 mr-1" /> Dar de baja</>
                        : <><CheckCircle2 className="w-3 h-3 mr-1" /> Reactivar</>}
                    </Button>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Card>

      <AlertDialog open={!!confirm} onOpenChange={(open) => { if (!open && !submitting) setConfirm(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirm?.mode === "bulk" ? `¿Dar de baja ${selectedEligible.length} herramientas?`
                : confirm?.tool?.estado === "Activa" ? "¿Dar de baja?" : "¿Reactivar herramienta?"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirm?.mode === "bulk"
                ? `Se desactivarán ${selectedEligible.length} herramientas (valor ${money(bulkValue)}). Sus asignaciones vigentes se cerrarán automáticamente. Esta acción no elimina el historial.`
                : confirm?.tool?.estado === "Activa"
                ? `La herramienta ${confirm?.tool?.tool_id} pasará a Inactiva. Si tiene una asignación vigente, esta se cerrará automáticamente.`
                : `La herramienta ${confirm?.tool?.tool_id} se reactivará y quedará en Bodega Central.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={submitting}>Cancelar</AlertDialogCancel>
            <AlertDialogAction disabled={submitting || (confirm?.mode === "bulk" && !selectedEligible.length)}
              onClick={(event) => { event.preventDefault(); execute(); }}
              className={confirm?.mode === "bulk" || confirm?.tool?.estado === "Activa"
                ? "bg-red-600 hover:bg-red-700" : "bg-emerald-600 hover:bg-emerald-700"}>
              {submitting ? "Procesando…" : "Confirmar"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
