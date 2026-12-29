import { useEffect, useState } from "react";
import api, { formatApiError } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Bell, Check } from "lucide-react";
import { toast } from "sonner";

export default function ToolNotificationsPage() {
  const [notices, setNotices] = useState([]);
  const [loading, setLoading] = useState(false);
  const load = async () => {
    setLoading(true);
    try {
      const r = await api.get("/tools/notificaciones");
      setNotices(r.data);
    } catch (err) { toast.error(formatApiError(err)); } finally { setLoading(false); }
  };
  useEffect(() => { load(); }, []);
  const markRead = async (notice) => {
    try {
      await api.patch(`/tools/notificaciones/${encodeURIComponent(notice._id)}/leer`);
      setNotices((prev) => prev.map((item) => item._id === notice._id ? {...item, leida: true} : item));
    } catch (err) { toast.error(formatApiError(err)); }
  };
  return (
    <div className="p-4 sm:p-8 space-y-5" data-testid="tool-expiry-notifications">
      <div>
        <h1 className="text-3xl font-bold flex items-center gap-2"><Bell className="w-7 h-7"/> Alertas de herramientas</h1>
        <p className="text-neutral-500 text-sm mt-1">Vencimientos próximos de herramientas asignadas a técnicos o bodegas de tu ciudad.</p>
      </div>
      <Button type="button" variant="outline" onClick={load} disabled={loading}>{loading ? "Actualizando…" : "Actualizar"}</Button>
      <Card className="divide-y">
        {notices.map((n) => (
          <div key={n._id} className={`p-4 flex gap-3 items-start ${n.leida ? "" : "bg-amber-50"}`}>
            <Bell className="w-4 h-4 mt-1 text-amber-700 shrink-0" />
            <div className="flex-1 min-w-0">
              <div className="flex gap-2 flex-wrap items-center">
                <b className="text-sm">{n.tool_code}</b>
                {!n.leida && <Badge className="bg-amber-100 text-amber-800">Nueva</Badge>}
                <span className="text-xs text-neutral-500">{n.ciudad}</span>
              </div>
              <p className="text-sm mt-1">{n.mensaje}</p>
              <p className="text-xs text-neutral-500 mt-1">Vence: {n.fecha_vencimiento}</p>
            </div>
            {!n.leida && <Button type="button" variant="outline" size="sm" onClick={() => markRead(n)}>
              <Check className="h-4 w-4 mr-1" /> Leída
            </Button>}
          </div>
        ))}
        {!notices.length && <p className="text-center text-neutral-500 p-8">No hay alertas registradas.</p>}
      </Card>
    </div>
  );
}
