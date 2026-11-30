import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "./api";
import type { Me, Project } from "./types";

type Theme = "light" | "dark" | "system";

interface AppState {
  me: Me | null;
  loading: boolean;
  refreshMe: () => Promise<void>;
  logout: () => Promise<void>;
  theme: Theme;
  setTheme: (t: Theme) => void;
  projects: Project[];
  refreshProjects: () => Promise<void>;
  projectId: number | null;
  setProjectId: (id: number | null) => void;
  can: (perm: string) => boolean;
}

const Ctx = createContext<AppState | null>(null);

function applyTheme(t: Theme) {
  const dark = t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  try { localStorage.setItem("tp-theme", t); } catch { /* storage unavailable */ }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [projects, setProjects] = useState<Project[]>([]);
  const [theme, setThemeState] = useState<Theme>(() => {
    try { return (localStorage.getItem("tp-theme") as Theme) || "system"; } catch { return "system"; }
  });
  const [projectId, setProjectIdState] = useState<number | null>(() => {
    try { const v = localStorage.getItem("tp-project"); return v ? Number(v) : null; } catch { return null; }
  });

  const refreshProjects = useCallback(async () => {
    const r = await api<{ items: Project[] }>("projects");
    setProjects(r.items.filter((p) => !p.archived));
    setProjectIdState((cur) => {
      if (cur && r.items.some((p) => p.id === cur)) return cur;
      return r.items[0]?.id ?? null;
    });
  }, []);

  const refreshMe = useCallback(async () => {
    try {
      const m = await api<Me>("auth/me");
      setMe(m);
      if (m.preferences?.theme) { setThemeState(m.preferences.theme as Theme); applyTheme(m.preferences.theme as Theme); }
      await refreshProjects();
    } catch {
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, [refreshProjects]);

  useEffect(() => { void refreshMe(); }, [refreshMe]);
  useEffect(() => {
    applyTheme(theme);
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => theme === "system" && applyTheme("system");
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [theme]);

  const setTheme = useCallback((t: Theme) => {
    setThemeState(t);
    applyTheme(t);
    if (me) void api("auth/me", { method: "PATCH", body: { preferences: { theme: t } } }).catch(() => undefined);
  }, [me]);

  const setProjectId = useCallback((id: number | null) => {
    setProjectIdState(id);
    try { if (id) localStorage.setItem("tp-project", String(id)); } catch { /* ignore */ }
  }, []);

  const logout = useCallback(async () => {
    await api("auth/logout", { method: "POST" }).catch(() => undefined);
    setMe(null);
    setProjects([]);
  }, []);

  const can = useCallback((perm: string) => !!me && (me.permissions.includes("*") || me.permissions.includes(perm)), [me]);

  const value = useMemo(() => ({ me, loading, refreshMe, logout, theme, setTheme, projects, refreshProjects, projectId, setProjectId, can }),
    [me, loading, refreshMe, logout, theme, setTheme, projects, refreshProjects, projectId, setProjectId, can]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useApp() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useApp outside provider");
  return c;
}

export function useCurrentProject() {
  const { projects, projectId } = useApp();
  return projects.find((p) => p.id === projectId) || null;
}
