import { useEffect, useMemo, useState } from "react";
import api, { formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { FlaskConical, ExternalLink } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/context/AuthContext";

const statusStyle = {
  OK: "bg-emerald-100 text-emerald-800",
  Cercano: "bg-amber-100 text-amber-800",
  Atrasado: "bg-red-100 text-red-800",
  "Sin configurar": "bg-neutral-100 text-neutral-700",
};

export default function MetrologiaPage() {
  const { can } = useAuth();
  const editable = can("her_metrologia", "edit");
  const [items, setItems] = useState([]);
  const [active, setActive] = useState(null);
  const [frequency, setFrequency] = useState("");
  const [nextDate, setNextDate] = useState("");
  const [calibrationDate, setCalibrationDate] = useState("");
  const [certificate, setCertificate] = useState("");
  const [saving, setSaving] = useState(false);

  const load = async () => {
    try {
      const { data } = await api.get("/tools/metrologia");
      setItems(data);
      setActive((previous) => previous ? data.find((tool) => tool.id === previous.id) || null : null);
    } catch (err) {
      toast.error(formatApiError(err));
    }
  };
  useEffect(() => { load(); }, []);

  const openTool = (tool) => {
    setActive(tool);
    setFrequency(tool.metrologia_frecuencia || "");
    setNextDate(tool.metrologia_proxima_calibracion || "");
    setCalibrationDate("");
    setCertificate("");
  };

  const configured = Boolean(active?.metrologia_frecuencia && active?.metrologia_proxima_calibracion);
  const saveConfig = async () => {
    if (!active || !frequency || !nextDate) return toast.error("Indica frecuencia y fecha de próxima calibración.");
    setSaving(true);
    try {
      await api.put(`/tools/metrologia/${active.id}/config`, { frecuencia: frequency, proxima_calibracion: nextDate });
      toast.success("Configuración de metrología guardada");
      await load();
    } catch (err) { toast.error(formatApiError(err)); } finally { setSaving(false); }
  };
  const saveCalibration = async () => {
    if (!active || !calibrationDate || !certificate.trim()) return toast.error("Ingresa fecha y enlace HTTPS del certificado.");
    setSaving(true);
    try {
      await api.post(`/tools/metrologia/${active.id}/calibraciones`, {
        fecha_calibracion: calibrationDate, certificado_url: certificate.trim(),
      });
      toast.success("Calibración registrada; próxima fecha calculada y certificado conservado");
      await load();
      setCalibrationDate("");
      setCertificate("");
    } catch (err) { toast.error(formatApiError(err)); } finally { setSaving(false); }
  };

  const totals = useMemo(() => items.reduce((acc, item) => {
    const state = item.metrologia_estado || "Sin configurar";
    acc[state] = (acc[state] || 0) + 1;
    return acc;
  }, {}), [items]);

  return (
    <div className="p-4 sm:p-8 space-y-5" data-testid="tools-metrologia">
      <div>
        <div className="text-xs uppercase tracking-widest text-neutral-500 mb-1">Control de herramientas</div>
        <h1 className="text-3xl font-bold flex items-center gap-2"><FlaskConical className="h-7 w-7" /> Metrología</h1>
        <p className="text-neutral-500 text-sm mt-1">Próximas calibraciones y certificados de las herramientas marcadas para metrología.</p>
      </div>
      <div className="flex flex-wrap gap-3 text-sm">
        <span>Herramientas: <b>{items.length}</b></span>
        {["OK", "Cercano", "Atrasado", "Sin configurar"].map((k) => (
          <Badge key={k} className={statusStyle[k]}>{k}: {totals[k] || 0}</Badge>
        ))}
      </div>
      <Card className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              {["Herramienta", "Marca / modelo", "Fecha creación", "Frecuencia", "Próxima calibración", "Estatus", "Acción"].map((h) => (
                <TableHead key={h}>{h}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((t) => (
              <TableRow key={t.id}>
                <TableCell className="font-mono">{t.tool_id}</TableCell>
                <TableCell>{t.marca} {t.modelo}</TableCell>
                <TableCell>{String(t._created_at || "").slice(0, 10) || "—"}</TableCell>
                <TableCell>{t.metrologia_frecuencia || "Pendiente"}</TableCell>
                <TableCell>{t.metrologia_proxima_calibracion || "Sin definir"}</TableCell>
                <TableCell><Badge className={statusStyle[t.metrologia_estado]}>{t.metrologia_estado}</Badge></TableCell>
                <TableCell><Button type="button" size="sm" variant="outline" onClick={() => openTool(t)}>Ver / gestionar</Button></TableCell>
              </TableRow>
            ))}
            {!items.length && <TableRow><TableCell colSpan={7} className="text-center py-8 text-neutral-500">No hay herramientas marcadas para metrología.</TableCell></TableRow>}
          </TableBody>
        </Table>
      </Card>

      <Dialog open={!!active} onOpenChange={(open) => !open && setActive(null)}>
        <DialogContent className="max-w-xl max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Metrología · {active?.tool_id}</DialogTitle>
            <DialogDescription>{active?.marca} {active?.modelo} · Estado: {active?.metrologia_estado}</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2 border rounded-md p-3">
              <div className="font-semibold text-sm">Frecuencia y próxima calibración</div>
              <Label>Frecuencia *</Label>
              <Select value={frequency} onValueChange={setFrequency} disabled={!editable || (configured && active?.metrologia_estado === "Atrasado")}>
                <SelectTrigger><SelectValue placeholder="Seleccionar frecuencia" /></SelectTrigger>
                <SelectContent>
                  {["Mensual", "Semestral", "Anual"].map((f) => <SelectItem key={f} value={f}>{f}</SelectItem>)}
                </SelectContent>
              </Select>
              <Label>Próxima calibración *</Label>
              <Input type="date" value={nextDate} onChange={(e) => setNextDate(e.target.value)}
                disabled={!editable || (configured && active?.metrologia_estado === "Atrasado")} />
              {editable && <Button type="button" variant="outline" disabled={saving || (configured && active?.metrologia_estado === "Atrasado")} onClick={saveConfig}>Guardar configuración</Button>}
              {active?.metrologia_estado === "Atrasado" && <p className="text-sm text-red-700">Calibración atrasada: para renovar es obligatorio registrar fecha y certificado.</p>}
            </div>
            {configured && <div className="space-y-2 border rounded-md p-3">
              <div className="font-semibold text-sm">Registrar nueva calibración</div>
              <Label>Fecha efectiva de calibración *</Label>
              <Input type="date" value={calibrationDate} max={new Date().toISOString().slice(0, 10)}
                onChange={(e) => setCalibrationDate(e.target.value)} disabled={!editable} />
              <Label>Enlace HTTPS del certificado *</Label>
              <Input type="url" value={certificate} onChange={(e) => setCertificate(e.target.value)}
                placeholder="https://..." disabled={!editable} />
              <p className="text-xs text-neutral-500">La próxima fecha se calcula desde la calibración según la frecuencia vigente. Se conserva el historial de certificados.</p>
              {editable && <Button type="button" disabled={saving} onClick={saveCalibration}>Registrar calibración</Button>}
            </div>}
            <div className="space-y-2">
              <div className="font-semibold text-sm">Historial de calibraciones</div>
              {(active?.metrologia_historial || []).map((record) => (
                <div key={record.id} className="border rounded-md p-2 text-sm flex flex-wrap items-center justify-between gap-2">
                  <span>{record.fecha_calibracion} · {record.frecuencia} · próximo {record.proxima_calibracion}</span>
                  <a href={record.certificado_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-blue-700 underline">Certificado <ExternalLink className="w-3 h-3" /></a>
                </div>
              ))}
              {!(active?.metrologia_historial || []).length && <p className="text-neutral-500 text-sm">No hay calibraciones registradas.</p>}
            </div>
          </div>
          <DialogFooter><Button type="button" variant="outline" onClick={() => setActive(null)}>Cerrar</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
