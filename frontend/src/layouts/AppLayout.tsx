import { AnimatePresence, motion } from "framer-motion";
import {
  Accessibility, Activity, BarChart3, Bot, Bug, ChevronDown, ChevronLeft, ChevronRight, ClipboardList, Eye, FileText, FlaskConical, FolderKanban, Gauge,
  GitCompareArrows, History, LayoutDashboard, ListChecks, LogOut, Menu, Monitor, Moon, Network, PlayCircle, Plug, Rocket, Settings,
  Sun, SunMoon, Users, Wrench, X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { cx, Select } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";

type NavItem = { to: string; label: string; icon: typeof Activity; perm?: string; tip?: string };

/** Primary journey: create project -> start scan -> watch live -> results -> issues -> report. */
export const NAV: { group: string; advanced?: boolean; items: NavItem[] }[] = [
  { group: "Main", items: [
    { to: "/", label: "Overview", icon: LayoutDashboard },
    { to: "/projects", label: "Projects", icon: FolderKanban },
    { to: "/scan/new", label: "Start Scan", icon: Rocket, perm: "run.create" },
    { to: "/live", label: "Live Scan", icon: PlayCircle },
    { to: "/results", label: "Results", icon: BarChart3 },
    { to: "/issues", label: "Issues", icon: Bug },
    { to: "/reports", label: "Reports", icon: FileText },
    { to: "/settings", label: "Settings", icon: Settings },
  ] },
  { group: "Advanced Tools", advanced: true, items: [
    { to: "/discovery", label: "Site Mapping", icon: Network, tip: "Pages and links found by the crawler" },
    { to: "/plans", label: "Test Plans", icon: ClipboardList },
    { to: "/cases", label: "Test Cases", icon: ListChecks },
    { to: "/functional", label: "Function Checks", icon: FlaskConical, tip: "Functional test executions" },
    { to: "/responsive", label: "Device Testing", icon: Monitor, tip: "Responsive layout checks per viewport" },
    { to: "/visual", label: "Visual Review", icon: Eye, tip: "Screenshots and baseline comparison" },
    { to: "/agents", label: "AI Agents", icon: Bot },
    { to: "/regression", label: "Compare Runs", icon: GitCompareArrows },
    { to: "/history", label: "Past Scans", icon: History },
    { to: "/accessibility", label: "Accessibility", icon: Accessibility },
    { to: "/performance", label: "Performance", icon: Gauge },
    { to: "/integrations", label: "Integrations", icon: Plug },
    { to: "/users", label: "User Management", icon: Users, perm: "users.manage" },
  ] },
];

const LABELS: Record<string, string> = {
  ...Object.fromEntries(NAV.flatMap((g) => g.items.map((i) => [i.to, i.label]))),
  "/scan": "Start Scan", "/defects": "Issues", "/onboarding": "Get started", "/assessments/new": "Start Scan", "/assessments": "Scans",
};

function Breadcrumbs() {
  const { pathname } = useLocation();
  const parts = pathname.split("/").filter(Boolean);
  const crumbs = [{ to: "/", label: "TestPilot" }];
  let acc = "";
  for (const p of parts) {
    acc += "/" + p;
    const label = LABELS[acc];
    if (label && crumbs[crumbs.length - 1].label === label) { crumbs[crumbs.length - 1].to = acc; continue; }
    crumbs.push({ to: acc, label: LABELS[acc] || (p === "assessments" ? "Assessments" : /^\d+$/.test(p) ? `#${p}` : p.charAt(0).toUpperCase() + p.slice(1)) });
  }
  return (
    <nav aria-label="Breadcrumb" className="hidden min-w-0 items-center gap-1 truncate text-xs text-[var(--muted)] md:flex">
      {crumbs.map((c, i) => (
        <span key={c.to} className="flex items-center gap-1">
          {i > 0 && <ChevronRight className="size-3" aria-hidden />}
          {i === crumbs.length - 1 ? <span className="text-[var(--text)]">{c.label}</span> : <Link to={c.to} className="hover:text-[var(--text)]">{c.label}</Link>}
        </span>
      ))}
    </nav>
  );
}

function Sidebar({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  const { can } = useApp();
  const { pathname, search } = useLocation();
  const advancedActive = NAV.some((g) => g.advanced && g.items.some((i) => pathname.startsWith(i.to)));
  const [open, setOpen] = useState<boolean>(() => {
    try { return localStorage.getItem("tp-adv-open") === "1"; } catch { return false; }
  });
  const toggleAdv = () => setOpen((o) => { try { localStorage.setItem("tp-adv-open", o ? "0" : "1"); } catch { /* ignore */ } return !o; });
  // keep the selected run when moving between run-centric pages
  const run = new URLSearchParams(search).get("run");
  const RUN_PAGES = ["/live", "/results", "/issues", "/reports", "/functional", "/responsive", "/visual", "/accessibility", "/performance", "/discovery", "/agents"];
  const href = (to: string) => (run && RUN_PAGES.includes(to) ? `${to}?run=${run}` : to);
  return (
    <nav aria-label="Main" className="scroll-thin flex-1 overflow-y-auto px-2 py-3">
      {NAV.map((g) => {
        const show = !g.advanced || open || advancedActive || collapsed;
        return (
        <div key={g.group} className="mb-3">
          {!collapsed && (g.advanced ? (
            <button onClick={toggleAdv} aria-expanded={show} className="flex w-full items-center justify-between rounded px-2.5 pb-1 text-[11px] font-medium tracking-wide text-[var(--muted)] uppercase hover:text-[var(--text)]">
              <span className="flex items-center gap-1.5"><Wrench className="size-3" aria-hidden />{g.group}</span>
              <ChevronDown className={cx("size-3.5 transition-transform", show && "rotate-180")} aria-hidden />
            </button>
          ) : <div className="sr-only">{g.group}</div>)}
          {collapsed && g.advanced && <div className="mx-auto my-2 h-px w-8 bg-[var(--border)]" aria-hidden />}
          {show && g.items.filter((it) => !it.perm || can(it.perm)).map((it) => (
            <NavLink key={it.to} to={href(it.to)} end={it.to === "/"} onClick={onNavigate} title={collapsed ? it.label : it.tip}
              className={({ isActive }) => cx("flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors",
                isActive ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]" : "text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]",
                collapsed && "justify-center")}>
              <it.icon className="size-4 shrink-0" aria-hidden />
              {!collapsed && <span className="truncate">{it.label}</span>}
            </NavLink>
          ))}
        </div>
        );
      })}
    </nav>
  );
}

export default function AppLayout() {
  const { me, logout, theme, setTheme, projects, projectId, setProjectId } = useApp();
  const [collapsed, setCollapsed] = useState<boolean>(!!me?.preferences?.sidebar_collapsed);
  const [mobileOpen, setMobileOpen] = useState(false);
  const loc = useLocation();
  useEffect(() => setMobileOpen(false), [loc.pathname]);
  const toggle = () => {
    setCollapsed((c) => {
      void api("auth/me", { method: "PATCH", body: { preferences: { sidebar_collapsed: !c } } }).catch(() => undefined);
      return !c;
    });
  };
  const nextTheme = theme === "light" ? "dark" : theme === "dark" ? "system" : "light";
  const ThemeIcon = theme === "light" ? Sun : theme === "dark" ? Moon : SunMoon;
  const brand = (
    <Link to="/" className="flex items-center gap-2 font-semibold">
      <span className="grid size-7 place-items-center rounded-lg bg-[var(--accent)] text-white"><Activity className="size-4" aria-hidden /></span>
      {!collapsed && <span className="text-sm">TestPilot <span className="text-[var(--accent)]">AI</span></span>}
    </Link>
  );
  return (
    <div className="flex h-full">
      <aside className={cx("hidden shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface)] transition-[width] duration-200 md:flex", collapsed ? "w-16" : "w-60")}>
        <div className={cx("flex h-14 items-center border-b border-[var(--border)] px-3", collapsed ? "justify-center" : "justify-between")}>
          {brand}
          {!collapsed && <button aria-label="Collapse sidebar" onClick={toggle} className="rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)]"><ChevronLeft className="size-4" /></button>}
        </div>
        <Sidebar collapsed={collapsed} />
        {collapsed && <button aria-label="Expand sidebar" onClick={toggle} className="mx-auto mb-3 rounded p-1.5 text-[var(--muted)] hover:bg-[var(--surface-2)]"><ChevronRight className="size-4" /></button>}
      </aside>
      <AnimatePresence>
        {mobileOpen && (
          <motion.div className="fixed inset-0 z-40 bg-black/40 md:hidden" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setMobileOpen(false)}>
            <motion.aside initial={{ x: -260 }} animate={{ x: 0 }} exit={{ x: -260 }} transition={{ duration: 0.18 }} onClick={(e) => e.stopPropagation()}
              className="flex h-full w-64 flex-col border-r border-[var(--border)] bg-[var(--surface)]">
              <div className="flex h-14 items-center justify-between border-b border-[var(--border)] px-3">{brand}
                <button aria-label="Close menu" onClick={() => setMobileOpen(false)} className="rounded p-1"><X className="size-4" /></button></div>
              <Sidebar collapsed={false} onNavigate={() => setMobileOpen(false)} />
            </motion.aside>
          </motion.div>
        )}
      </AnimatePresence>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-3 border-b border-[var(--border)] bg-[var(--surface)] px-4">
          <button aria-label="Open menu" className="rounded p-1 md:hidden" onClick={() => setMobileOpen(true)}><Menu className="size-5" /></button>
          <Breadcrumbs />
          <div className="ml-auto flex items-center gap-2">
            <label className="sr-only" htmlFor="project-select">Project</label>
            <Select id="project-select" value={projectId ?? ""} onChange={(e) => setProjectId(Number(e.target.value) || null)} className="h-8 w-44 text-[13px] sm:w-56">
              {!projects.length && <option value="">No projects</option>}
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
            <button aria-label={`Theme: ${theme}. Switch to ${nextTheme}`} title={`Theme: ${theme}`} onClick={() => setTheme(nextTheme)}
              className="rounded-lg p-2 text-[var(--muted)] hover:bg-[var(--surface-2)]"><ThemeIcon className="size-4" /></button>
            <div className="hidden text-right text-xs leading-tight lg:block">
              <div className="font-medium">{me?.name}</div>
              <div className="text-[var(--muted)]">{me?.role} · {me?.organization.name}</div>
            </div>
            <button aria-label="Sign out" title="Sign out" onClick={() => void logout()} className="rounded-lg p-2 text-[var(--muted)] hover:bg-[var(--surface-2)]"><LogOut className="size-4" /></button>
          </div>
        </header>
        <main className="scroll-thin min-w-0 flex-1 overflow-y-auto px-4 py-5 md:px-6">
          <motion.div key={loc.pathname} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.15 }}>
            <Outlet />
          </motion.div>
        </main>
      </div>
    </div>
  );
}
