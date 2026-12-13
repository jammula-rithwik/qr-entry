/**
 * QR entry scanner on Cloudflare Workers + D1.
 *
 * Free forever, no card, no sleeping container: the Worker answers instantly
 * from the edge and D1 (SQLite) holds the tickets. The atomic UPDATE below is
 * what guarantees one entry per code, even with several phones scanning at
 * the same moment.
 */

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
};

const encoder = new TextEncoder();

async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", encoder.encode(String(text).trim()));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: JSON_HEADERS });
}

async function authorized(request, env) {
  const expected = String(env.STAFF_PIN || "").trim();
  if (!expected) return true;
  const supplied = request.headers.get("X-Staff-Pin") || "";
  const [a, b] = await Promise.all([sha256(supplied), sha256(expected)]);
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function pickEvent(url, payload, env) {
  const fromBody = payload && typeof payload.event === "string" ? payload.event.trim() : "";
  const fromQuery = (url.searchParams.get("event") || "").trim();
  const fallback = String(env.DEFAULT_EVENT || "default").trim();
  return (fromBody || fromQuery || fallback || "default").slice(0, 64);
}

function normalizeToken(raw) {
  if (typeof raw !== "string") return "";
  let token = raw.trim();
  if (!token) return "";
  if (token.includes("/")) {
    token = token.split("?")[0].split("#")[0].replace(/\/+$/, "");
    token = token.split("/").pop();
  }
  return token.slice(0, 128);
}

async function stats(env, event) {
  const { results } = await env.DB.prepare(
    "SELECT status, COUNT(*) AS n FROM tickets WHERE event = ? GROUP BY status"
  )
    .bind(event)
    .all();

  const counts = { used: 0, unused: 0 };
  for (const row of results || []) {
    if (row.status in counts) counts[row.status] = Number(row.n);
  }
  return {
    event,
    used: counts.used,
    unused: counts.unused,
    total: counts.used + counts.unused,
  };
}

async function claim(env, token, event) {
  const hash = await sha256(token);
  const now = new Date().toISOString();

  const update = await env.DB.prepare(
    "UPDATE tickets SET status = 'used', used_at = ? " +
      "WHERE token_hash = ? AND event = ? AND status = 'unused'"
  )
    .bind(now, hash, event)
    .run();

  if ((update.meta && update.meta.changes) > 0) {
    return { result: "GRANTED", used_at: now };
  }

  const row = await env.DB.prepare(
    "SELECT status, used_at FROM tickets WHERE token_hash = ? AND event = ?"
  )
    .bind(hash, event)
    .first();

  if (!row) return { result: "INVALID" };
  return { result: "ALREADY_SCANNED", used_at: row.used_at };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/healthz") {
      try {
        const s = await stats(env, pickEvent(url, null, env));
        return json({ ok: true, database: "d1", total: s.total });
      } catch (err) {
        return json({ ok: false, error: String(err).slice(0, 200) }, 500);
      }
    }

    if (path === "/api/scan" && request.method === "POST") {
      if (!(await authorized(request, env))) return json({ error: "unauthorized" }, 401);
      const payload = await request.json().catch(() => ({}));
      const token = normalizeToken(payload.token);
      const event = pickEvent(url, payload, env);
      if (!token) return json({ result: "INVALID", message: "No code supplied." }, 400);

      const outcome = await claim(env, token, event);
      return json({
        result: outcome.result,
        event,
        used_at: outcome.used_at,
        stats: await stats(env, event),
      });
    }

    if (path === "/api/stats") {
      if (!(await authorized(request, env))) return json({ error: "unauthorized" }, 401);
      return json(await stats(env, pickEvent(url, null, env)));
    }

    if (path === "/api/recent") {
      if (!(await authorized(request, env))) return json({ error: "unauthorized" }, 401);
      const event = pickEvent(url, null, env);
      const { results } = await env.DB.prepare(
        "SELECT ref, used_at FROM tickets " +
          "WHERE event = ? AND status = 'used' AND used_at IS NOT NULL " +
          "ORDER BY used_at DESC LIMIT 15"
      )
        .bind(event)
        .all();
      return json({ items: (results || []).map((r) => ({ code: "..." + r.ref, used_at: r.used_at })) });
    }

    if (path === "/api/export") {
      if (!(await authorized(request, env))) return json({ error: "unauthorized" }, 401);
      const event = pickEvent(url, null, env);
      const { results } = await env.DB.prepare(
        "SELECT token_hash, ref, status, used_at FROM tickets WHERE event = ? ORDER BY token_hash"
      )
        .bind(event)
        .all();
      return json({
        event,
        count: (results || []).length,
        items: results || [],
      });
    }

    if (path === "/api/reset" && request.method === "POST") {
      if (!(await authorized(request, env))) return json({ error: "unauthorized" }, 401);
      const payload = await request.json().catch(() => ({}));
      if (payload.confirm !== "RESET") {
        return json({ error: "confirmation_required" }, 400);
      }
      const event = pickEvent(url, payload, env);
      const result = await env.DB.prepare(
        "UPDATE tickets SET status = 'unused', used_at = NULL WHERE event = ? AND status = 'used'"
      )
        .bind(event)
        .run();
      return json({ reset: result.meta ? result.meta.changes : 0, stats: await stats(env, event) });
    }

    if (path.startsWith("/api/")) return json({ error: "not_found" }, 404);

    return env.ASSETS.fetch(request);
  },
};
