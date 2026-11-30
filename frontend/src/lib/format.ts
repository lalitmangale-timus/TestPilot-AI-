export const fmtDate = (s?: string | null) => (s ? new Date(s).toLocaleString() : "-");
export const fmtNum = (n?: number | null) => (n === null || n === undefined ? "n/a" : n.toLocaleString());
export const fmtMs = (n?: number | null) => (n === null || n === undefined ? "n/a" : n >= 1000 ? `${(n / 1000).toFixed(2)} s` : `${Math.round(n)} ms`);
export const fmtBytes = (n?: number | null) => {
  if (n === null || n === undefined) return "n/a";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
};
export const shortUrl = (u?: string | null) => {
  if (!u) return "";
  try { const x = new URL(u); return x.pathname + x.search || "/"; } catch { return u; }
};
export function duration(a?: string | null, b?: string | null) {
  if (!a) return "-";
  const ms = (b ? new Date(b).getTime() : Date.now()) - new Date(a).getTime();
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}
export function download(url: string) {
  const a = document.createElement("a");
  a.href = url;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
}
