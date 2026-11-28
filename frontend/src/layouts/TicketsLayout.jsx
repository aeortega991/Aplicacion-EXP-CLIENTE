import { NavLink, Outlet, Link, useNavigate, useLocation } from "react-router-dom";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { useAuth } from "@/context/AuthContext";
import api, { formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Ticket, ArrowLeft, LogOut, Plus, LayoutDashboard, Columns3, List, MapPinned, Menu, X } from "lucide-react";
import { TicketFilters, EMPTY_FILTERS } from "@/pages/tickets/TicketFilters";
import { NewTicketDialog } from "@/pages/tickets/NewTicketDialog";
import { NotificationsBell } from "@/pages/tickets/NotificationsBell";

const EMPTY_DATA = { items: [], counts: {}, total: 0, sin_asignar: 0, max_mb: 25, options: { tecnicos: [], analistas: [] } };
const FILTER_PATHS = ["/tickets", "/tickets/tablero", "/tickets/listado"];

export default function TicketsLayout() {
  const { user, logout, can } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [data, setData] = useState(EMPTY_DATA);
  const [loading, setLoading] = useState(true);
  const [openNew, setOpenNew] = useState(false);
  const [mobileMenu, setMobileMenu] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => v));
      const { data } = await api.get("/ts/tickets", { params });
      setData(data);
    } catch (e) {
      toast.error(formatApiError(e));
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => { reload(); }, [reload]); 
  useEffect(() => { setMobileMenu(false); }, [pathname]);

  const doLogout = () => { logout(); navigate("/login"); };
  const navClass = ({ isActive }) =>
    `flex items-center gap-3 px-3 py-2 rounded-md text-sm transition-colors ${
      isActive ? "bg-neutral-900 text-white" : "text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
    }`;

  const sidebar = (
    <>
      <div className="p-4 border-b border-neutral-200">
        <Link to="/" className="flex items-center gap-3 group" data-testid="ts-back-to-hub">
          <div className="w-9 h-9 rounded-md bg-[#0033A0] group-hover:bg-[#002a85] flex items-center justify-center text-white transition-colors">
            <Ticket className="w-4 h-4" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight leading-tight">Ticket servicio</div>
            <div className="text-[10px] uppercase tracking-widest text-neutral-500">Asistencia técnica</div>
          </div>
        </Link>
        <Link to="/" className="mt-3 flex items-center gap-1.5 text-xs text-neutral-500 hover:text-red-600 transition-colors">
          <ArrowLeft className="w-3 h-3" /> Volver al hub
        </Link>
      </div>

      <nav className="flex-1 p-3 space-y-1 overflow-y-auto" aria-label="Menú Ticket servicio" data-testid="ts-nav">
        {can("ts_dashboard") && (
          <NavLink to="/tickets" end className={navClass} data-testid="ts-nav-dashboard">
            <LayoutDashboard className="w-4 h-4 shrink-0" /> Dashboard
          </NavLink>
        )}
        {can("ts_tablero") && (
          <NavLink to="/tickets/tablero" className={navClass} data-testid="ts-nav-tablero">
            <Columns3 className="w-4 h-4 shrink-0" /> Tablero
          </NavLink>
        )}
        {can("ts_listado") && (
          <NavLink to="/tickets/listado" className={navClass} data-testid="ts-nav-listado">
            <List className="w-4 h-4 shrink-0" /> Listado
          </NavLink>
        )}
        {user?.role === "admin" && (
          <>
            <div className="px-3 pt-4 pb-1 text-[10px] uppercase tracking-widest text-neutral-400">Administración</div>
            <NavLink to="/tickets/ciudades" className={navClass} data-testid="ts-nav-ciudades">
              <MapPinned className="w-4 h-4 shrink-0" /> Ciudades
            </NavLink>
          </>
        )}
      </nav>

      <div className="p-3 border-t border-neutral-200">
        <div className="px-2 pb-3">
          <div className="text-sm font-medium truncate">{user?.name}</div>
          <div className="text-xs text-neutral-500 mt-1">{user?.role}{user?.ciudad ? ` · ${user.ciudad}` : ""}</div>
        </div>
        <Button variant="outline" size="sm" className="w-full justify-start gap-2" onClick={doLogout} data-testid="ts-logout">
          <LogOut className="w-4 h-4" /> Cerrar sesión
        </Button>
      </div>
    </>
  );

  return (
    <div className="min-h-screen bg-neutral-50 flex" data-testid="tickets-layout">
      {/* Menú lateral alineado con el layout de Gastos. */}
      <aside className="hidden md:flex w-64 shrink-0 min-h-screen bg-white border-r border-neutral-200 flex-col"
        data-testid="tickets-sidebar">
        {sidebar}
      </aside>

      {/* En pantallas pequeñas, mostrar el mismo menú de forma vertical y desplegable. */}
      {mobileMenu && (
        <div className="md:hidden fixed inset-0 z-40 flex">
          <button type="button" className="absolute inset-0 bg-black/40" aria-label="Cerrar menú"
            onClick={() => setMobileMenu(false)} />
          <aside className="relative z-10 w-64 max-w-[85vw] bg-white flex flex-col h-full shadow-xl"
            data-testid="tickets-mobile-sidebar">
            <div className="flex justify-end px-2 pt-2">
              <Button variant="ghost" size="icon" onClick={() => setMobileMenu(false)} aria-label="Cerrar menú">
                <X className="w-5 h-5" />
              </Button>
            </div>
            {sidebar}
          </aside>
        </div>
      )}

      <div className="flex-1 min-w-0 overflow-x-hidden">
        <div className="bg-white border-b border-neutral-200">
          <div className="px-4 sm:px-6 py-3 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Button variant="outline" size="icon" className="md:hidden"
                onClick={() => setMobileMenu(true)} aria-label="Abrir menú" data-testid="ts-open-menu">
                <Menu className="w-5 h-5" />
              </Button>
              <div className="min-w-0">
                <span className="text-sm font-semibold">Ticket servicio</span>
                <p className="text-[11px] text-neutral-500">Asistencia técnica</p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              {["tecnico", "lider"].includes(user?.role) && (
                <Button size="sm" onClick={() => setOpenNew(true)}
                  className="gap-1.5 bg-[#0033A0] hover:bg-[#002a85]" data-testid="ts-new-ticket-btn">
                  <Plus className="w-4 h-4" /><span className="hidden sm:inline">Nuevo ticket</span>
                </Button>
              )}
              <NotificationsBell />
            </div>
          </div>
        </div>
        <main className="p-4 sm:p-6 space-y-5">
          {FILTER_PATHS.includes(pathname) && (
            <TicketFilters filters={filters} setFilters={setFilters} options={data.options} role={user?.role} />
          )}
          <Outlet context={{ data, loading, reload }} />
        </main>
      </div>
      {["tecnico", "lider"].includes(user?.role) && (
        <NewTicketDialog open={openNew} onOpenChange={setOpenNew} maxMb={data.max_mb}
          onCreated={(t) => { reload(); navigate(`/tickets/t/${t.id}`); }} />
      )}
    </div>
  );
}
