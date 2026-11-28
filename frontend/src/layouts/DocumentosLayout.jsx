import { NavLink, Outlet, Link, useNavigate, useLocation } from "react-router-dom";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/context/AuthContext";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { FileSignature, ArrowLeft, LogOut, FilePlus2, Inbox, Send, Files, LayoutDashboard, Menu, X } from "lucide-react";

export default function DocumentosLayout() {
  const { user, logout, can } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const isAdmin = user?.role === "admin";
  const [pending, setPending] = useState(0);
  const [mobileMenu, setMobileMenu] = useState(false);

  const refreshPending = useCallback(async () => {
    try {
      const { data } = await api.get("/docs/pendientes");
      setPending(data.count || 0);
    } catch {
      /* silencioso */
    }
  }, []);

  useEffect(() => {
    refreshPending();
    const t = setInterval(refreshPending, 60000);
    return () => clearInterval(t);
  }, [refreshPending]);

  useEffect(() => { setMobileMenu(false); }, [pathname]);

  const doLogout = () => { logout(); navigate("/login"); };
  const navClass = ({ isActive }) =>
    `flex items-center gap-3 px-3 py-2 rounded-md text-sm transition-colors ${
      isActive ? "bg-neutral-900 text-white" : "text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
    }`;

  const sidebar = (
    <>
      <div className="p-4 border-b border-neutral-200">
        <Link to="/" className="flex items-center gap-3 group" data-testid="docs-back-to-hub">
          <div className="w-9 h-9 rounded-md bg-[#0033A0] group-hover:bg-[#002a85] flex items-center justify-center text-white transition-colors">
            <FileSignature className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-bold leading-tight">Entregas de documentos</div>
            <div className="text-[10px] uppercase tracking-widest text-neutral-500">Contratos · actas · capacitaciones</div>
          </div>
        </Link>
        <Link to="/" className="mt-3 flex items-center gap-1.5 text-xs text-neutral-500 hover:text-red-600 transition-colors">
          <ArrowLeft className="w-3 h-3" /> Volver al hub
        </Link>
      </div>

      <nav className="flex-1 p-3 space-y-1 overflow-y-auto" aria-label="Menú Entregas de documentos" data-testid="docs-nav">
        {isAdmin && (
          <NavLink to="/documentos/dashboard" className={navClass} data-testid="docs-nav-dashboard">
            <LayoutDashboard className="w-4 h-4 shrink-0" /> Dashboard
          </NavLink>
        )}
        {can("doc_nueva") && (
          <NavLink to="/documentos/nueva" className={navClass} data-testid="docs-nav-nueva">
            <FilePlus2 className="w-4 h-4 shrink-0" /> Nueva entrega
          </NavLink>
        )}
        {can("doc_recibidas") && (
          <NavLink to="/documentos/recibidas" className={navClass} data-testid="docs-nav-recibidas">
            <Inbox className="w-4 h-4 shrink-0" />
            <span className="flex-1">Recibidas</span>
            {pending > 0 && (
              <span className="ml-auto min-w-[20px] h-5 px-1.5 rounded-full bg-red-600 text-white text-[11px] font-bold flex items-center justify-center" data-testid="docs-pending-badge">
                {pending > 99 ? "99+" : pending}
              </span>
            )}
          </NavLink>
        )}
        {can("doc_enviadas") && (
          <NavLink to="/documentos/enviadas" className={navClass} data-testid="docs-nav-enviadas">
            <Send className="w-4 h-4 shrink-0" /> Enviadas
          </NavLink>
        )}
        {isAdmin && (
          <>
            <div className="px-3 pt-4 pb-1 text-[10px] uppercase tracking-widest text-neutral-400">Administración</div>
            <NavLink to="/documentos/todas" className={navClass} data-testid="docs-nav-todas">
              <Files className="w-4 h-4 shrink-0" /> Todas
            </NavLink>
          </>
        )}
      </nav>

      <div className="p-3 border-t border-neutral-200">
        <div className="px-2 pb-3">
          <div className="text-sm font-medium truncate">{user?.name}</div>
          <div className="text-xs text-neutral-500 mt-1">
            {user?.role}{user?.ciudad ? ` · ${user.ciudad}` : ""}
          </div>
        </div>
        <Button variant="outline" size="sm" className="w-full justify-start gap-2" onClick={doLogout} data-testid="docs-logout">
          <LogOut className="w-4 h-4" /> Cerrar sesión
        </Button>
      </div>
    </>
  );

  return (
    <div className="min-h-screen bg-neutral-50 flex" data-testid="docs-layout">
      <aside className="hidden md:flex w-64 shrink-0 min-h-screen bg-white border-r border-neutral-200 flex-col" data-testid="docs-sidebar">
        {sidebar}
      </aside>

      {mobileMenu && (
        <div className="md:hidden fixed inset-0 z-40 flex">
          <button type="button" className="absolute inset-0 bg-black/40" aria-label="Cerrar menú"
            onClick={() => setMobileMenu(false)} />
          <aside className="relative z-10 w-64 max-w-[85vw] bg-white flex flex-col h-full shadow-xl" data-testid="docs-mobile-sidebar">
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
          <div className="px-4 sm:px-6 py-3 flex items-center gap-3">
            <Button variant="outline" size="icon" className="md:hidden" onClick={() => setMobileMenu(true)}
              aria-label="Abrir menú" data-testid="docs-open-menu">
              <Menu className="w-5 h-5" />
            </Button>
            <div className="min-w-0">
              <span className="text-sm font-semibold">Entregas de documentos</span>
              <p className="text-[11px] text-neutral-500">Contratos · actas · capacitaciones</p>
            </div>
          </div>
        </div>
        <main className="p-4 sm:p-6 space-y-5">
          <Outlet context={{ refreshPending }} />
        </main>
      </div>
    </div>
  );
}
