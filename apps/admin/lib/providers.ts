// PasarGuard connection setup rules shared by the providers page and its tests. The API key never
// reaches the browser: the server binds this single secret reference to the key stored in its
// private settings (`sudo flexvpn config set-pasarguard`), and only for the panel URL saved there.

export const PASARGUARD_SECRET_REF = "secret://pasarguard/e2-test";

export interface ConnectionForm {
  name: string;
  endpoint: string;
  enabled: boolean;
}

// Mirrors the backend ConnectionInput: the panel origin only (HTTPS, host, optional port), no path,
// credentials, query or fragment; the adapter adds the API paths itself.
export function connectionProblem(form: ConnectionForm): string | null {
  if (!form.name.trim()) return "نام اتصال لازم است.";
  if (form.name.trim().length > 200) return "نام اتصال حداکثر ۲۰۰ نویسه است.";
  const value = form.endpoint.trim();
  if (!value) return "نشانی پنل لازم است.";
  if (value.length > 2048 || /\s|@/.test(value)) return "نشانی پنل معتبر نیست.";
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return "نشانی پنل معتبر نیست؛ مثلاً https://panel.example.com:8443";
  }
  if (url.protocol !== "https:" || !url.hostname) return "نشانی پنل باید با https:// شروع شود.";
  if (url.search || url.hash || value.includes("?") || value.includes("#")) return "نشانی پنل نباید پارامتر یا # داشته باشد.";
  // Checked on the typed text: URL() normalizes away segments such as "/." before pathname.
  if (!["", "/"].includes(value.replace(/^https:\/\/[^/\\]*/i, "")))
    return "فقط نشانی اصلی پنل را وارد کنید، بدون مسیرهایی مانند /dashboard/ یا /api؛ مثلاً https://panel.example.com:8443";
  return null;
}

export function connectionPayload(form: ConnectionForm) {
  return { provider_type: "pasarguard", name: form.name.trim(), endpoint: form.endpoint.trim(), secret_ref: PASARGUARD_SECRET_REF, enabled: form.enabled };
}

export interface SetupInput {
  connections: { id: string; enabled: boolean }[];
  groups: { provider_connection_id: string; enabled: boolean; verified_at: string | null }[];
  profiles: { enabled: boolean; provider_group_id: string | null }[];
}

export type SetupStep = { key: "connection" | "groups" | "profile"; done: boolean };

// The path every provisioning needs: an enabled connection, Groups fetched from it, and an
// enabled profile mapped to a Group (plans and test offers then select that profile).
export function setupSteps({ connections, groups, profiles }: SetupInput): SetupStep[] {
  const active = connections.filter((connection) => connection.enabled).map((connection) => connection.id);
  const fetched = groups.some((group) => active.includes(group.provider_connection_id) && group.enabled && group.verified_at);
  return [
    { key: "connection", done: active.length > 0 },
    { key: "groups", done: fetched },
    { key: "profile", done: profiles.some((profile) => profile.enabled && profile.provider_group_id) },
  ];
}
