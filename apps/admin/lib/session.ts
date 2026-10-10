// Session bootstrap state machine. Telegram proof is exchanged once through the BFF; the
// resulting credential lives only in an HttpOnly cookie that this code never sees.

export interface AdminProfile {
  username: string | null;
  is_owner: boolean;
  permissions: string[];
  scopes?: Record<string, string>;
  session_expires_at: string;
}

export type SessionState =
  | { status: "loading" }
  | { status: "ready"; profile: AdminProfile }
  | { status: "no-telegram" }
  | { status: "denied" }
  | { status: "expired" }
  | { status: "error" };

export type Fetcher = (input: string, init?: RequestInit) => Promise<Response>;

async function readProfile(response: Response): Promise<AdminProfile | null> {
  try {
    const data = (await response.json()) as Partial<AdminProfile>;
    if (
      typeof data.is_owner === "boolean" &&
      Array.isArray(data.permissions) &&
      data.permissions.every((code) => typeof code === "string") &&
      typeof data.session_expires_at === "string"
    ) {
      return data as AdminProfile;
    }
  } catch {
    // Treated as an unavailable service below.
  }
  return null;
}

export async function bootstrapSession(fetcher: Fetcher, initData: string): Promise<SessionState> {
  try {
    let me = await fetcher("/api/me", { cache: "no-store" });
    if (me.status === 401) {
      if (!initData) return { status: "no-telegram" };
      const auth = await fetcher("/api/auth", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ init_data: initData }),
        cache: "no-store",
      });
      if (auth.status === 401 || auth.status === 403) return { status: "denied" };
      if (!auth.ok) return { status: "error" };
      me = await fetcher("/api/me", { cache: "no-store" });
      if (me.status === 401 || me.status === 403) return { status: "denied" };
    }
    if (!me.ok) return { status: "error" };
    const profile = await readProfile(me);
    return profile ? { status: "ready", profile } : { status: "error" };
  } catch {
    return { status: "error" };
  }
}
