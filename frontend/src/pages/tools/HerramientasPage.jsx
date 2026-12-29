import { useEffect, useState, useMemo } from "react";
import api, { formatApiError, money } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from "@/components/ui/dialog";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Plus, Pencil, Search, FlaskConical, Ban, CheckCircle2 } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/context/AuthContext";
import BulkUploadDialog from "@/components/BulkUploadDialog";

// Catálogo de sugerencias derivado del inventario, sin mantener una tabla duplicada.
const normalizeCatalogValue = (value) => String(value || "").trim().normalize("NFD")
  .replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase("es");

const uniqueCatalogValues = (values) => {
  const distinct = new Map();
  for (const value of values) {
    const text = String(value || "").trim();
    const key = normalizeCatalogValue(text);
    if (key && !distinct.has(key)) distinct.set(key, text);
  }
  return [...distinct.values()].sort((a, b) => a.localeCompare(b, "es", { sensitivity: "base" }));
};

const empty = { marca: "", modelo: "", serie: "", descripcion: "", fecha_compra: "", valor: "", imagen_data: "", tiene_vencimiento: false, fecha_vencimiento: "", metrologia: false };

export default function HerramientasPage() {
  const { user, can } = useAuth();
  const [rows, setRows] = useState([]);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(empty);
  const [q, setQ] = useState("");
  const [seeding, setSeeding] = useState(false);
  const [selected, setSelected] = useState([]);
  const [bulkConfirm, setBulkConfirm] = useState(null); // {action: 'deactivate'|'reactivate'}

  const load = () => api.get("/tools/tools").then((r) => setRows(r.data)).catch((e) => toast.error(formatApiError(e)));
  useEffect(() => { load(); }, []);

  const filtered = useMemo(() => {
    if (!q) return rows;
    const s = q.toLowerCase();
    return rows.filter((r) => Object.values(r).some((v) => String(v || "").toLowerCase().includes(s)));
  }, [rows, q]);

  // Sugerencias vivas de herramientas registradas, incluso inactivas.
  const marcasDisponibles = useMemo(() => uniqueCatalogValues(rows.map((r) => r.marca)), [rows]);
  const modelosDisponibles = useMemo(() => {
    const marca = normalizeCatalogValue(form.marca);
    const rowsDeMarca = marca
      ? rows.filter((r) => normalizeCatalogValue(r.marca) === marca)
      : rows;
    return uniqueCatalogValues(rowsDeMarca.map((r) => r.modelo));
  }, [rows, form.marca]);

  const canonicalValue = (value, options) =>
    options.find((option) => normalizeCatalogValue(option) === normalizeCatalogValue(value))
    || String(value || "").trim();

  const openCreate = () => { setEditing(null); setForm(empty); setOpen(true); };
  const openEdit = (r) => {
    setEditing(r);
    setForm({
      marca: r.marca || "", modelo: r.modelo || "", serie: r.serie || "",
      descripcion: r.descripcion || "", fecha_compra: r.fecha_compra || "", valor: r.valor || "",
      imagen_data: r.imagen_data || "",
      tiene_vencimiento: Boolean(r.tiene_vencimiento), fecha_vencimiento: r.fecha_vencimiento || "", metrologia: Boolean(r.metrologia),
    });
    setOpen(true);
  };

  const selectImage = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 8 * 1024 * 1024) {
      toast.error("Selecciona una imagen JPG, PNG o WEBP de hasta 8 MB.");
      event.target.value = "";
      return;
    }
    try {
      const bitmap = await createImageBitmap(file);
      const scale = Math.min(1, 900 / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      let data = canvas.toDataURL("image/jpeg", 0.7);
      if (data.length > 370000) data = canvas.toDataURL("image/jpeg", 0.4);
      if (data.length > 370000) { toast.error("La imagen sigue siendo demasiado grande. Usa una foto más pequeña."); return; }
      setForm((old) => ({ ...old, imagen_data: data }));
    } catch (_) { toast.error("No se pudo procesar la fotografía."); }
    event.target.value = "";
  };

  const submit = async (e) => {
    e.preventDefault();
    if (!editing && !form.imagen_data) { toast.error("Adjunta una imagen de referencia de la herramienta."); return; }
    if (form.tiene_vencimiento && !form.fecha_vencimiento) { toast.error("Ingrese la fecha de vencimiento"); return; }
    const marca = canonicalValue(form.marca, marcasDisponibles);
    const modelosDeMarca = uniqueCatalogValues(rows
      .filter((r) => normalizeCatalogValue(r.marca) === normalizeCatalogValue(marca))
      .map((r) => r.modelo));
    const modelo = canonicalValue(form.modelo, modelosDeMarca);
    const payload = { ...form, marca, modelo, valor: Number(form.valor || 0) };
    // Herramientas antiguas pueden editarse sin imagen; no borrar su referencia.
    if (editing && !payload.imagen_data) delete payload.imagen_data;
    try {
      if (editing) {
        await api.patch(`/tools/tools/${editing.id}`, payload);
        toast.success("Herramienta actualizada");
      } else {
        await api.post("/tools/tools", payload);
        toast.success("Herramienta creada", { description: "Ingresada a la Bodega Central" });
      }
      setOpen(false);
      load();
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const seedTest = async () => {
    if (!window.confirm("Se agregarán 20 herramientas y 5 técnicos por ciudad con valores aleatorios. ¿Continuar?")) return;
    setSeeding(true);
    try {
      const { data } = await api.post("/tools/seed-test-data");
      toast.success(`✓ ${data.tools_creadas} herramientas · ${data.tecnicos_creados} técnicos · ${data.bodegas_totales} bodegas`);
      load();
    } catch (err) { toast.error(formatApiError(err)); }
    finally { setSeeding(false); }
  };

  const toggleRow = (id) => setSelected((s) => s.includes(id) ? s.filter((x) => x !== id) : [...s, id]);
  const toggleAllFiltered = () => {
    const ids = filtered.map((r) => r.id);
    const allChecked = ids.every((id) => selected.includes(id));
    if (allChecked) setSelected((s) => s.filter((x) => !ids.includes(x)));
    else setSelected((s) => Array.from(new Set([...s, ...ids])));
  };

  const selectedRows = useMemo(() => rows.filter((r) => selected.includes(r.id)), [rows, selected]);
  const canBulkDeactivate = can("her_bajas", "edit") && selectedRows.length > 0 && selectedRows.every((r) => r.estado === "Activa");
  const canBulkReactivate = can("her_bajas", "edit") && selectedRows.length > 0 && selectedRows.every((r) => r.estado === "Inactiva");

  const runBulk = async () => {
    if (!bulkConfirm) return;
    try {
      const { data } = await api.post("/tools/tools/bulk-deactivate", { tool_ids: selected, action: bulkConfirm.action });
      const label = bulkConfirm.action === "deactivate" ? "dadas de baja" : "reactivadas";
      const extra = (data.assignments_cerradas > 0 ? ` · ${data.assignments_cerradas} asignaciones cerradas` : "")
        + (data.enviadas_a_central > 0 ? ` · ${data.enviadas_a_central} ingresadas a Bodega Central` : "");
      toast.success(`✓ ${data.modified} herramientas ${label}${extra}`);
      setSelected([]);
      setBulkConfirm(null);
      load();
    } catch (err) { toast.error(formatApiError(err)); }
  };

  return (
    <div className="p-8" data-testid="tools-inventario">
      <div className="flex items-start justify-between gap-4 mb-6">
        <div>
          <div className="text-xs uppercase tracking-widest text-neutral-500 mb-1">Inventario</div>
          <h1 className="text-3xl font-bold tracking-tight">Herramientas</h1>
          <p className="text-sm text-neutral-500 mt-1">{rows.length} {rows.length === 1 ? "herramienta" : "herramientas"} · {rows.filter((r) => r.estado === "Activa").length} activas</p>
        </div>
        <div className="flex items-center gap-3">
          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-neutral-400" />
            <Input placeholder="Buscar…" value={q} onChange={(e) => setQ(e.target.value)} className="pl-10 w-64" />
          </div>
          {user?.role === "admin" && (
            <Button onClick={seedTest} disabled={seeding} variant="outline" className="gap-2" data-testid="seed-test-btn">
              <FlaskConical className="w-4 h-4" /> {seeding ? "Generando…" : "Datos de prueba"}
            </Button>
          )}
          {user?.role === "admin" && (
            <BulkUploadDialog
              templateUrl="/tools/tools/template"
              importUrl="/tools/tools/bulk-import"
              title="Carga masiva de herramientas"
              templateName="plantilla_herramientas.xlsx"
              onDone={load}
            />
          )}
          {can("her_inventario", "edit") && (
            <Button onClick={openCreate} className="bg-red-600 hover:bg-red-700 text-white gap-2" data-testid="add-tool-btn">
              <Plus className="w-4 h-4" /> Agregar
            </Button>
          )}
        </div>
      </div>

      {selected.length > 0 && (
        <div className="mb-4 flex items-center gap-3 bg-neutral-900 text-white rounded-md px-4 py-2.5" data-testid="bulk-bar">
          <span className="text-sm font-medium">{selected.length} seleccionada{selected.length !== 1 ? "s" : ""}</span>
          <span className="text-neutral-400 text-xs">·</span>
          <button onClick={() => setSelected([])} className="text-xs text-neutral-400 hover:text-white transition-colors">Limpiar</button>
          <div className="ml-auto flex items-center gap-2">
            {canBulkDeactivate && (
              <Button size="sm" variant="destructive" onClick={() => setBulkConfirm({ action: "deactivate" })} className="gap-1.5" data-testid="bulk-deactivate-btn">
                <Ban className="w-3.5 h-3.5" /> Dar de baja
              </Button>
            )}
            {canBulkReactivate && (
              <Button size="sm" onClick={() => setBulkConfirm({ action: "reactivate" })} className="gap-1.5 bg-emerald-600 hover:bg-emerald-700 text-white" data-testid="bulk-reactivate-btn">
                <CheckCircle2 className="w-3.5 h-3.5" /> Reactivar
              </Button>
            )}
            {!canBulkDeactivate && !canBulkReactivate && (
              <span className="text-xs text-neutral-300">La selección mezcla estados; homogeniza tu selección para acción en lote</span>
            )}
          </div>
        </div>
      )}

      <Card className="border border-neutral-200 shadow-none overflow-hidden">
        <Table>
          <TableHeader>
            <TableRow className="bg-neutral-50">
              <TableHead className="w-10">
                <Checkbox
                  checked={filtered.length > 0 && filtered.every((r) => selected.includes(r.id))}
                  onCheckedChange={toggleAllFiltered}
                  data-testid="bulk-toggle-all"
                />
              </TableHead>
              <TableHead className="text-xs uppercase tracking-wider">ID</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Imagen</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Marca</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Modelo</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Serie</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Descripción</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">F. Compra</TableHead>
              <TableHead className="text-right text-xs uppercase tracking-wider">Valor</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Estado</TableHead>
              <TableHead className="text-right text-xs uppercase tracking-wider">Acciones</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.map((r) => (
              <TableRow key={r.id} data-testid="tool-row" className={selected.includes(r.id) ? "bg-red-50/50" : ""}>
                <TableCell>
                  <Checkbox checked={selected.includes(r.id)} onCheckedChange={() => toggleRow(r.id)} data-testid={`bulk-row-${r.tool_id}`} />
                </TableCell>
                <TableCell className="font-mono">{r.tool_id}</TableCell>
                <TableCell>{r.imagen_data ? <img src={r.imagen_data} alt={`Herramienta ${r.tool_id}`} className="h-12 w-12 object-cover rounded border" loading="lazy" /> : <span className="text-xs text-neutral-400">Sin imagen</span>}</TableCell>
                <TableCell className="font-medium">{r.marca || "—"}</TableCell>
                <TableCell>{r.modelo || "—"}</TableCell>
                <TableCell className="font-mono text-xs">{r.serie || "—"}</TableCell>
                <TableCell className="text-sm text-neutral-600 max-w-xs truncate">{r.descripcion || "—"}</TableCell>
                <TableCell>{r.fecha_compra || "—"}</TableCell>
                <TableCell className="text-right font-mono">{money(r.valor)}</TableCell>
                <TableCell>
                  <Badge className={r.estado === "Activa" ? "bg-emerald-100 text-emerald-800" : "bg-red-100 text-red-800"}>{r.estado}</Badge>
                </TableCell>
                <TableCell className="text-right">
                  {can("her_inventario", "edit") && <Button variant="ghost" size="sm" onClick={() => openEdit(r)}><Pencil className="w-4 h-4" /></Button>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>

      <AlertDialog open={!!bulkConfirm} onOpenChange={(o) => !o && setBulkConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {bulkConfirm?.action === "deactivate" ? "¿Dar de baja seleccionadas?" : "¿Reactivar seleccionadas?"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {bulkConfirm?.action === "deactivate"
                ? `Se cambiará el estado a Inactiva de ${selected.length} herramienta(s). Si alguna tiene una asignación vigente, será cerrada automáticamente.`
                : `Se reactivarán ${selected.length} herramienta(s) volviendo a estar disponibles para asignación.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction
              onClick={runBulk}
              className={bulkConfirm?.action === "deactivate" ? "bg-red-600 hover:bg-red-700" : "bg-emerald-600 hover:bg-emerald-700"}
              data-testid="bulk-confirm-btn"
            >
              Confirmar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>{editing ? "Editar" : "Nueva"} herramienta</DialogTitle>
            <DialogDescription>El ID se genera automáticamente al crear.</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit} className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="tool-brand">Marca *</Label>
              <Input id="tool-brand" list="tool-brand-options" autoComplete="off"
                data-testid="tool-brand-autocomplete" value={form.marca} required
                placeholder="Escribe para buscar marcas"
                onChange={(e) => setForm((previous) => ({ ...previous, marca: e.target.value }))} />
              <datalist id="tool-brand-options">
                {marcasDisponibles.map((marca) => <option key={marca} value={marca} />)}
              </datalist>
            </div>
            <div className="space-y-2">
              <Label htmlFor="tool-model">Modelo</Label>
              <Input id="tool-model" list="tool-model-options" autoComplete="off"
                data-testid="tool-model-autocomplete" value={form.modelo}
                placeholder="Escribe para buscar modelos"
                onChange={(e) => setForm((previous) => ({ ...previous, modelo: e.target.value }))} />
              <datalist id="tool-model-options">
                {modelosDisponibles.map((modelo) => <option key={modelo} value={modelo} />)}
              </datalist>
            </div>
            <div className="space-y-2"><Label>Serie</Label><Input value={form.serie} onChange={(e) => setForm((s) => ({ ...s, serie: e.target.value }))} /></div>
            <div className="space-y-2"><Label>Fecha de compra</Label><Input type="date" value={form.fecha_compra} onChange={(e) => setForm((s) => ({ ...s, fecha_compra: e.target.value }))} /></div>
            <div className="col-span-2 space-y-2"><Label>Descripción</Label><Input value={form.descripcion} onChange={(e) => setForm((s) => ({ ...s, descripcion: e.target.value }))} /></div>
            <div className="space-y-2"><Label>Valor ($)</Label><Input type="number" step="any" value={form.valor} onChange={(e) => setForm((s) => ({ ...s, valor: e.target.value }))} /></div>
            <div className="col-span-2 flex flex-wrap gap-5 rounded-md border p-3">
              <label className="flex gap-2 items-center text-sm">
                <input type="checkbox" checked={form.tiene_vencimiento}
                  onChange={(e) => setForm((v) => ({ ...v, tiene_vencimiento: e.target.checked, fecha_vencimiento: e.target.checked ? v.fecha_vencimiento : "" }))}
                  data-testid="tool-has-expiry" /> Tiene vencimiento
              </label>
              <label className="flex gap-2 items-center text-sm">
                <input type="checkbox" checked={form.metrologia}
                  onChange={(e) => setForm((v) => ({ ...v, metrologia: e.target.checked }))}
                  data-testid="tool-is-metrology" /> Metrología
              </label>
              {form.tiene_vencimiento && (
                <div className="w-full space-y-1">
                  <Label>Fecha de vencimiento *</Label>
                  <Input type="date" required value={form.fecha_vencimiento || ""}
                    onChange={(e) => setForm((v) => ({ ...v, fecha_vencimiento: e.target.value }))}
                    data-testid="tool-expiry-date" />
                </div>
              )}
            </div>
            <div className="col-span-2 space-y-2">
              <Label>Imagen de referencia *</Label>
              <Input type="file" accept="image/jpeg,image/png,image/webp" onChange={selectImage} data-testid="tool-reference-image" />
              {form.imagen_data ? <img src={form.imagen_data} alt="Vista previa de herramienta" className="max-h-44 rounded border object-contain" /> : <p className="text-xs text-neutral-500">Foto obligatoria para crear herramientas manualmente. JPG, PNG o WEBP.</p>}
            </div>
            <DialogFooter className="col-span-2">
              <Button type="button" variant="outline" onClick={() => setOpen(false)}>Cancelar</Button>
              <Button type="submit" className="bg-red-600 hover:bg-red-700 text-white">{editing ? "Guardar" : "Crear"}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
