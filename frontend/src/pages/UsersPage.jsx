import { useEffect, useState } from "react";
import api, { formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Plus, Pencil, Trash2 } from "lucide-react";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { useAuth } from "@/context/AuthContext";
import BulkUploadDialog from "@/components/BulkUploadDialog";

const empty = { documento: "", name: "", email: "", role: "user", ciudad: "", region: "", password: "" };

const ROLE_OPTIONS = [
  { value: "admin", label: "Administrador" },
  { value: "coordinador", label: "Coordinador" },
  { value: "lider", label: "Líder" },
  { value: "bodeguero", label: "Bodeguero" },
  { value: "tesorero", label: "Tesorero" },
  { value: "gerente", label: "Gerente" },
  { value: "tecnico", label: "Técnico" },
  { value: "analista_tecnico", label: "Analista Técnico" },
  { value: "user", label: "Usuario" },
];
const ROLE_LABELS = Object.fromEntries(ROLE_OPTIONS.map((r) => [r.value, r.label]));
const ROLE_BADGE = {
  admin: "bg-red-600 text-white",
  gerente: "bg-purple-600 text-white",
  coordinador: "bg-blue-600 text-white",
  tesorero: "bg-amber-500 text-white",
  lider: "bg-indigo-500 text-white",
  bodeguero: "bg-orange-500 text-white",
  tecnico: "bg-teal-600 text-white",
  analista_tecnico: "bg-sky-700 text-white",
  user: "bg-neutral-200 text-neutral-800",
};

export default function UsersPage() {
  const { isAdmin } = useAuth();
  const [users, setUsers] = useState([]);
  const [catalog, setCatalog] = useState({ regions: [], cities: [] });
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(empty);
  const [confirmDel, setConfirmDel] = useState(null);

  const load = async () => {
    try {
      const { data } = await api.get("/users");
      setUsers(data);
    } catch (e) { toast.error(formatApiError(e)); }
  };
  useEffect(() => {
    load();
    api.get("/catalog").then((r) => setCatalog(r.data)).catch(() => {});
  }, []);
  const regionOfCity = (name) => catalog.cities.find((c) => c.nombre === name)?.region || "";
  const regionRequired = ["coordinador", "lider", "analista_tecnico"].includes(form.role);

  const openCreate = () => { setEditing(null); setForm(empty); setOpen(true); };
  const openEdit = (u) => { setEditing(u); setForm({ ...empty, ...u, password: "" }); setOpen(true); };

  const submit = async (e) => {
    e.preventDefault();
    try {
      if (editing) {
        const payload = { name: form.name, email: form.email, role: form.role, ciudad: form.ciudad || null, region: form.region || null, documento: form.documento };
        if (form.password) payload.password = form.password;
        await api.patch(`/users/${editing.id}`, payload);
        toast.success("Usuario actualizado");
      } else {
        await api.post("/users", { ...form, ciudad: form.ciudad || null, region: form.region || null });
        toast.success("Usuario creado");
      }
      setOpen(false);
      load();
    } catch (e) { toast.error(formatApiError(e)); }
  };

  const doDelete = async () => {
    try {
      await api.delete(`/users/${confirmDel.id}`);
      toast.success("Usuario eliminado");
      setConfirmDel(null);
      load();
    } catch (e) { toast.error(formatApiError(e)); }
  };

  return (
    <div className="p-8" data-testid="users-page">
      <div className="flex items-start justify-between mb-6">
        <div>
          <div className="text-xs uppercase tracking-widest text-neutral-500 mb-1">Administración</div>
          <h1 className="text-3xl font-bold tracking-tight">Usuarios</h1>
          <p className="text-sm text-neutral-500 mt-1">Gestión de usuarios y roles del sistema.</p>
        </div>
        <div className="flex items-center gap-2">
          {isAdmin && (
            <BulkUploadDialog
              templateUrl="/users/template"
              importUrl="/users/bulk-import"
              title="Carga masiva de usuarios"
              templateName="plantilla_usuarios.xlsx"
              onDone={load}
            />
          )}
          <Button onClick={openCreate} className="bg-red-600 hover:bg-red-700 text-white gap-2" data-testid="add-user-button">
            <Plus className="w-4 h-4" /> Nuevo usuario
          </Button>
        </div>
      </div>

      <Card className="border border-neutral-200 shadow-none">
        <Table>
          <TableHeader>
            <TableRow className="bg-neutral-50">
              <TableHead className="text-xs uppercase tracking-wider">Documento</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Nombre</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Email</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Ciudad</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Región</TableHead>
              <TableHead className="text-xs uppercase tracking-wider">Rol</TableHead>
              <TableHead className="text-right text-xs uppercase tracking-wider">Acciones</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {users.map((u) => (
              <TableRow key={u.id} data-testid="user-row">
                <TableCell className="font-mono text-sm">{u.documento || u.username}</TableCell>
                <TableCell className="font-medium">{u.name}</TableCell>
                <TableCell className="text-neutral-600 text-sm">{u.email || "—"}</TableCell>
                <TableCell>{u.ciudad ? <Badge variant="secondary">{u.ciudad}</Badge> : <span className="text-neutral-400 text-sm">Todas</span>}</TableCell>
                <TableCell>{u.region ? <Badge variant="outline">{u.region}</Badge> : <span className="text-neutral-400 text-sm">—</span>}</TableCell>
                <TableCell>
                  <Badge className={ROLE_BADGE[u.role] || "bg-neutral-200 text-neutral-800"}>
                    {ROLE_LABELS[u.role] || u.role}
                  </Badge>
                </TableCell>
                <TableCell className="text-right">
                  <Button variant="ghost" size="sm" onClick={() => openEdit(u)} data-testid="user-edit-btn"><Pencil className="w-4 h-4" /></Button>
                  <Button variant="ghost" size="sm" onClick={() => setConfirmDel(u)} data-testid="user-delete-btn"><Trash2 className="w-4 h-4 text-red-600" /></Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-lg" data-testid="user-form-dialog">
          <DialogHeader>
            <DialogTitle>{editing ? "Editar" : "Nuevo"} usuario</DialogTitle>
            <DialogDescription>Configura los datos, rol y ciudad del usuario.</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit} className="space-y-4">
            <div className="space-y-2">
              <Label>Documento de identidad</Label>
              <Input value={form.documento} onChange={(e) => setForm((s) => ({ ...s, documento: e.target.value }))} required data-testid="user-documento-input" placeholder="Cédula / documento (será el usuario de acceso)" />
            </div>
            <div className="space-y-2">
              <Label>Nombre completo</Label>
              <Input value={form.name} onChange={(e) => setForm((s) => ({ ...s, name: e.target.value }))} required data-testid="user-name-input" />
            </div>
            <div className="space-y-2">
              <Label>Email (opcional)</Label>
              <Input type="email" value={form.email || ""} onChange={(e) => setForm((s) => ({ ...s, email: e.target.value }))} data-testid="user-email-input" />
            </div>
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label>Rol</Label>
                <Select value={form.role} onValueChange={(v) => setForm((s) => ({ ...s, role: v }))}>
                  <SelectTrigger data-testid="user-role-select"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {ROLE_OPTIONS.map((r) => <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label>Región {regionRequired ? <span className="text-xs text-red-500">*</span> : <span className="text-xs text-neutral-400">(opcional)</span>}</Label>
                <Select value={form.region || "__none__"} onValueChange={(v) => setForm((s) => ({ ...s, region: v === "__none__" ? "" : v }))}>
                  <SelectTrigger data-testid="user-region-select"><SelectValue placeholder="Seleccionar…" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">— Sin región —</SelectItem>
                    {catalog.regions.map((g) => <SelectItem key={g.id} value={g.nombre}>{g.nombre}</SelectItem>)}
                  </SelectContent>
                </Select>
                {form.role === "analista_tecnico" && <p className="text-[11px] text-neutral-500">Responsable de los tickets de servicio de esta región.</p>}
              </div>
              <div className="space-y-2 col-span-2">
                <Label>Ciudad <span className="text-xs text-neutral-400">(se administran en el menú Ciudades)</span></Label>
                <Select value={form.ciudad || "__none__"} onValueChange={(v) => setForm((s) => {
                  const ciudad = v === "__none__" ? "" : v;
                  return { ...s, ciudad, region: s.region || regionOfCity(ciudad) };
                })}>
                  <SelectTrigger data-testid="user-ciudad-select"><SelectValue placeholder="Seleccionar…" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">— Sin ciudad —</SelectItem>
                    {catalog.cities.map((c) => <SelectItem key={c.id} value={c.nombre}>{c.nombre}{c.region ? ` · ${c.region}` : ""}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-2">
              <Label>{editing ? "Nueva contraseña (dejar vacío para no cambiar)" : "Contraseña"}</Label>
              <Input type="password" value={form.password} onChange={(e) => setForm((s) => ({ ...s, password: e.target.value }))} required={!editing} data-testid="user-password-input" />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setOpen(false)}>Cancelar</Button>
              <Button type="submit" className="bg-red-600 hover:bg-red-700 text-white" data-testid="user-submit-btn">
                {editing ? "Guardar" : "Crear"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog open={!!confirmDel} onOpenChange={(o) => !o && setConfirmDel(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Eliminar usuario?</AlertDialogTitle>
            <AlertDialogDescription>@{confirmDel?.username} será eliminado del sistema.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction onClick={doDelete} className="bg-red-600 hover:bg-red-700">Eliminar</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
