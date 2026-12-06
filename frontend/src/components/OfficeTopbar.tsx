import { useEffect, useId, useRef, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import {
  ArrowUpRight, BookOpen, Building2, ChevronDown, FileCheck2, FileText, Gauge, History,
  LayoutGrid, LogOut, ReceiptText, Search, Truck, UsersRound, X, type LucideIcon,
} from "lucide-react";
import type { Schema } from "../api/client";
import { canReadExpenses, canReadInvoices, canReadLedger } from "../api/office";
import { roles } from "../admin/roles";
import "./office-topbar.css";

type Module = { to: string; label: string; description: string; icon: LucideIcon; allowed?: boolean };
type Group = { label: string; modules: Module[] };

function moduleGroups(role: Schema["Role"]): Group[] {
  const admin = role === "ADMIN";
  return [
    { label: "Operasyon", modules: [
      { to: "/irsaliyeler", label: "İrsaliyeler", description: "Düzenlenen belgeler ve matbu baskı", icon: FileText },
      { to: "/seferler", label: "Seferler", description: "Taslak, sevk ve teslimat takibi", icon: Truck },
      { to: "/giderler", label: "Giderler", description: "Araç ve sefer giderleri", icon: ReceiptText, allowed: canReadExpenses(role) },
    ] },
    { label: "Finans", modules: [
      { to: "/faturalar", label: "Faturalar", description: "Faturalama havuzu ve taslaklar", icon: FileCheck2, allowed: canReadInvoices(role) },
      { to: "/cariler", label: "Cariler", description: "Bakiyeler, ekstre ve tahsilat", icon: BookOpen, allowed: canReadLedger(role) },
    ] },
    { label: "Filo", modules: [
      { to: "/kartlar/araclar", label: "Araçlar", description: "Plaka, dorse ve araç bilgileri", icon: Truck },
      { to: "/kartlar/soforler", label: "Şoförler", description: "Şoför kartları", icon: UsersRound },
    ] },
    { label: "Kayıtlar", modules: [
      { to: "/kartlar/firmalar", label: "Firmalar", description: "Müşteri, gönderen ve alıcı kartları", icon: Building2 },
      { to: "/kartlar/kocanlar", label: "Koçanlar", description: "Matbu seri ve numara aralıkları", icon: FileText },
      { to: "/sirket-profili", label: "Şirket profili", description: "Firma bilgileri ve logo", icon: Building2, allowed: admin },
      { to: "/kullanicilar", label: "Kullanıcılar", description: "Davetler ve kullanıcı rolleri", icon: UsersRound, allowed: admin },
      { to: "/denetim", label: "Denetim kayıtları", description: "İşlem geçmişi", icon: History, allowed: admin },
    ] },
  ].map(group => ({ ...group, modules: group.modules.filter(module => module.allowed !== false) }))
    .filter(group => group.modules.length > 0);
}

const dashboard: Module = {
  to: "/", label: "Pano", description: "Operasyon özeti ve sıradaki işler", icon: Gauge,
};

function activeModule(path: string, to: string) {
  if (to === "/") return path === "/";
  if (to === "/irsaliyeler" && path.startsWith("/print/notes/")) return true;
  if (to === "/kartlar/firmalar" && path === "/kartlar") return true;
  return path === to || path.startsWith(to + "/");
}

export function OfficeTopbar({ user, leaving, onLogout }: {
  user?: Schema["UserOut"];
  leaving: boolean;
  onLogout: () => void;
}) {
  const { pathname } = useLocation();
  const [openedMenu, setOpenedMenu] = useState<string>();
  const [filter, setFilter] = useState("");
  const header = useRef<HTMLElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const focusedTrigger = useRef<HTMLElement | null>(null);
  const groups = user ? moduleGroups(user.role) : [];
  const query = filter.trim().toLocaleLowerCase("tr-TR");
  const finderGroups = [{ label: "", modules: [dashboard] }, ...groups]
    .map(group => ({ ...group, modules: group.modules.filter(module =>
      `${group.label} ${module.label} ${module.description}`.toLocaleLowerCase("tr-TR").includes(query),
    ) }))
    .filter(group => group.modules.length > 0);
  const shortcut = navigator.platform.startsWith("Mac") ? "⌘ K" : "Ctrl K";

  function showFinder() {
    const panel = dialog.current;
    if (!panel || panel.open) return;
    focusedTrigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setOpenedMenu(undefined);
    setFilter("");
    panel.showModal();
    search.current?.focus();
  }

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && dialog.current) {
        event.preventDefault();
        showFinder();
      } else if (event.key === "Escape" && openedMenu && !dialog.current?.open) {
        setOpenedMenu(undefined);
        header.current?.querySelector<HTMLButtonElement>('[aria-expanded="true"]')?.focus();
      }
    }
    function outside(event: PointerEvent) {
      if (!header.current?.contains(event.target as Node)) setOpenedMenu(undefined);
    }
    window.addEventListener("keydown", keydown);
    window.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("keydown", keydown);
      window.removeEventListener("pointerdown", outside);
    };
  }, [openedMenu]);

  return <header className="office-topbar" ref={header}>
    <Link to="/" className="office-wordmark" aria-label="Konvoy panosu" onClick={() => setOpenedMenu(undefined)}>KONVOY</Link>
    {user && <>
      <button className="office-tool office-launcher" aria-label="Modülleri aç" onClick={showFinder}><LayoutGrid size={17} /></button>
      <nav className="office-primary" aria-label="Ana menü">
        <NavLink to="/" end className="office-nav-item" onClick={() => setOpenedMenu(undefined)}><Gauge size={15} /> Pano</NavLink>
        {groups.map((group, index) => {
          const active = group.modules.some(module => activeModule(pathname, module.to));
          const open = openedMenu === group.label;
          return <div className="office-group" key={group.label}>
            <button className={`office-nav-item ${active ? "active" : ""}`} type="button" aria-expanded={open}
              aria-controls={`office-group-${index}`} onClick={() => setOpenedMenu(open ? undefined : group.label)}>
              {group.label}<ChevronDown size={13} />
            </button>
            {open && <div className="office-popup" id={`office-group-${index}`}>
              {group.modules.map(module => <ModuleLink key={module.to} module={module} active={activeModule(pathname, module.to)}
                onClick={() => setOpenedMenu(undefined)} />)}
            </div>}
          </div>;
        })}
      </nav>
      <div className="office-actions">
        <button className="office-tool office-search" type="button" aria-label="Modül bul" onClick={showFinder}>
          <Search size={16} /><span>Modül bul</span><kbd>{shortcut}</kbd>
        </button>
        <div className="office-group">
          <button className="office-profile" type="button" aria-label="Hesap menüsü" aria-expanded={openedMenu === "profile"}
            aria-controls="office-profile-menu" onClick={() => setOpenedMenu(openedMenu === "profile" ? undefined : "profile")}>
            <span className="office-avatar">{user.full_name.trim().slice(0, 1).toLocaleUpperCase("tr-TR")}</span>
            <span className="office-profile-copy"><strong>{user.full_name}</strong><small>{roles[user.role]}</small></span>
            <ChevronDown size={13} />
          </button>
          {openedMenu === "profile" && <div className="office-popup office-profile-popup" id="office-profile-menu">
            <p className="office-email">{user.email}</p>
            <button type="button" className="office-popup-action" disabled={leaving} onClick={onLogout}>
              <LogOut size={16} /> {leaving ? "Çıkış yapılıyor…" : "Tüm cihazlardan çıkış yap"}
            </button>
          </div>}
        </div>
      </div>
      <dialog className="office-finder" ref={dialog} aria-labelledby="office-finder-title"
        onClick={event => { if (event.target === event.currentTarget) event.currentTarget.close(); }}
        onKeyDown={event => {
          if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            event.currentTarget.close();
          }
        }}
        onClose={() => {
          focusedTrigger.current?.focus();
          focusedTrigger.current = null;
        }}>
        <div className="office-finder-body">
          <header><h2 id="office-finder-title">Modüller</h2>
            <button className="icon-button" type="button" aria-label="Modül aramayı kapat" onClick={() => dialog.current?.close()}><X size={17} /></button>
          </header>
          <label className="office-finder-search"><Search size={17} /><span className="sr-only">Modül ara</span>
            <input type="search" ref={search} value={filter} onChange={event => setFilter(event.target.value)} placeholder="Modül ara" />
          </label>
          <div className="office-finder-results">
            {finderGroups.map(group => <section key={group.label} aria-label={group.label || "Pano"}>
              {group.label && <h3>{group.label}</h3>}
              {group.modules.map(module => <ModuleLink key={module.to} module={module} active={activeModule(pathname, module.to)}
                onClick={() => dialog.current?.close()} />)}
            </section>)}
            {!finderGroups.length && <p className="muted">Aramaya uyan modül yok.</p>}
          </div>
        </div>
      </dialog>
    </>}
  </header>;
}

function ModuleLink({ module, active, onClick }: { module: Module; active: boolean; onClick: () => void }) {
  const Icon = module.icon;
  const descriptionId = useId();
  return <Link className="office-module-link" aria-label={module.label} aria-describedby={descriptionId} to={module.to} aria-current={active ? "page" : undefined} onClick={onClick}>
    <span className="office-module-icon"><Icon size={16} aria-hidden="true" /></span>
    <span><strong>{module.label}</strong><small id={descriptionId}>{module.description}</small></span>
    <ArrowUpRight className="office-module-arrow" size={14} aria-hidden="true" />
  </Link>;
}
