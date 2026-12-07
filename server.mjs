// ALF Funding 2099. Serves index.html and forwards one lead to Pipeline Desk.
// The ingest token stays here, in the environment. It must never be written into index.html.
//
//   PIPELINE_WEB_TOKEN=... node server.mjs
//
// PIPELINE_WEB_TOKEN is the bearer token whose SHA-256 is stored in Pipeline Desk
// settings under "ingest_web_token". PIPELINE_URL defaults to https://pipeline.smartr8.com.
// Listens on 127.0.0.1 only. PORT defaults to 4173.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = fileURLToPath(new URL(".", import.meta.url));
const PIPELINE_URL = (process.env.PIPELINE_URL || "https://pipeline.smartr8.com").replace(/\/+$/, "");
const PORT = Number(process.env.PORT || 4173);

// Pipeline Desk only stores these purposes. Renovate has no bucket, so it is filed
// as a cash-out and the summary keeps the words the owner actually chose.
const GOALS = new Map([
  ["Cash out refinance", "Cash-out refi"],
  ["Rate and term refinance", "Rate/term refi"],
  ["Purchase", "Purchase"],
  ["Renovate or expand", "Cash-out refi"],
]);
const BEDS = new Set(["5 to 10 beds", "11 to 20 beds", "21 to 50 beds", "50+ beds", "Not licensed yet"]);
const STATES = new Set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(" "));
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const LIMIT = 8;
const WINDOW_MS = 10 * 60 * 1000;

export class FieldError extends Error {
  constructor(field, message) {
    super(message);
    this.field = field;
  }
}

function usPhone(p) {
  let d = String(p || "").replace(/\D/g, "");
  if (d.length === 11 && d[0] === "1") d = d.slice(1);
  return /^[2-9]\d{2}[2-9]\d{6}$/.test(d) ? "+1" + d : null;
}

function usEmail(e) {
  const v = String(e || "").trim().toLowerCase();
  return v.length <= 120 && /^[a-z0-9._%+'\-]+@[a-z0-9.\-]+\.[a-z]{2,}$/.test(v) && !v.includes("..") ? v : null;
}

function personName(n) {
  const s = String(n || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^A-Za-z .'\-]/g, " ").replace(/\s+/g, " ").trim().replace(/^[^A-Za-z]+/, "");
  const cut = s.slice(0, 40).trim();
  return /[A-Za-z]/.test(cut) && cut.length >= 2 ? cut : null;
}

function cityName(c) {
  const raw = String(c || "").trim();
  if (!raw) return "";
  const s = raw.replace(/[^A-Za-z .'\-]/g, " ").replace(/\s+/g, " ").trim();
  return s ? s.slice(0, 60) : null;
}

function dollars(v) {
  const raw = String(v ?? "").trim();
  if (!raw) return 0;
  const digits = raw.replace(/[^0-9.]/g, "");
  const n = Number(digits);
  if (!digits || !Number.isFinite(n) || n <= 0 || n >= 1e9) return null;
  return Math.round(n);
}

function moneyLabel(n) {
  return n ? "$" + n.toLocaleString("en-US") : "not given";
}

export function buildLead(input) {
  if (!input || typeof input !== "object") throw new FieldError("name", "Check the form and try again.");
  const extId = String(input.ext_id || "").trim();
  if (!UUID.test(extId)) throw new FieldError("name", "The form expired. Refresh the page and try again.");
  if (input.consent !== true) throw new FieldError("consent", "Check the box to agree to be contacted.");
  const name = personName(input.name);
  if (!name) throw new FieldError("name", "Enter your name.");
  const phone = usPhone(input.phone);
  if (!phone) throw new FieldError("phone", "Enter a 10-digit US phone number.");
  const email = usEmail(input.email);
  if (!email) throw new FieldError("email", "Enter a valid email address.");
  const city = cityName(input.city);
  if (city === null) throw new FieldError("city", "Enter a city name, or leave it blank.");
  const state = String(input.state || "").trim().toUpperCase();
  if (!STATES.has(state)) throw new FieldError("state", "Choose a state.");
  const goal = String(input.goal || "").trim();
  if (!GOALS.has(goal)) throw new FieldError("goal", "Choose what you want to do.");
  const beds = String(input.beds || "").trim();
  if (!BEDS.has(beds)) throw new FieldError("beds", "Choose the number of licensed beds.");
  const value = dollars(input.value);
  if (value === null) throw new FieldError("value", "Enter the property value as a dollar amount, or leave it blank.");
  const amount = dollars(input.amount);
  if (amount === null) throw new FieldError("amount", "Enter the loan amount as a dollar amount, or leave it blank.");
  // Phone and email stay in their own fields. The summary is copied into notes and then scrubbed.
  const summary = `ALF Funding 2099. Assisted Living Facility Financing. Goal: ${goal}. Licensed Beds: ${beds}. Est. value: ${moneyLabel(value)}.`;
  return {
    ext_id: extId,
    source: "smartr8.com",
    name,
    phone,
    email,
    city: city || null,
    state,
    program: "Non-QM",
    purpose: GOALS.get(goal),
    amount,
    created_at: new Date().toISOString(),
    summary,
  };
}

function json(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    },
  });
}

function limited(hits, ip, nowMs) {
  const list = (hits.get(ip) || []).filter((t) => nowMs - t < WINDOW_MS);
  if (list.length >= LIMIT) {
    hits.set(ip, list);
    return true;
  }
  list.push(nowMs);
  hits.set(ip, list);
  return false;
}

export async function handleRequest(request, ctx) {
  const url = new URL(request.url);
  const path = url.pathname;
  if (request.method === "GET" && (path === "/" || path === "/index.html")) {
    const html = await readFile(join(ctx.root || ROOT, "index.html"), "utf8");
    return new Response(html, {
      status: 200,
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "no-cache",
        "x-content-type-options": "nosniff",
      },
    });
  }
  if (path !== "/api/lead") return json(404, { ok: false, error: "Not found." });
  if (request.method !== "POST") return json(405, { ok: false, error: "Use POST." });

  const hits = ctx.hits || (ctx.hits = new Map());
  const ip = String(ctx.ip || "unknown");
  if (limited(hits, ip, (ctx.now || Date.now)())) {
    return json(429, { ok: false, error: "Too many submissions. Call the office or try again later." });
  }

  const raw = await request.text();
  if (raw.length > 8000) return json(413, { ok: false, error: "That form is too large." });
  let input;
  try { input = JSON.parse(raw); } catch { return json(400, { ok: false, error: "Check the form and try again." }); }
  if (input && String(input.website || "").trim()) return json(200, { ok: true, result: "added" });

  let lead;
  try { lead = buildLead(input); }
  catch (err) {
    if (err instanceof FieldError) return json(400, { ok: false, error: err.message, field: err.field });
    throw err;
  }

  const token = String(ctx.token ?? "").trim();
  if (!token) {
    console.error("lead not sent: PIPELINE_WEB_TOKEN is not set");
    return json(503, { ok: false, error: "not_configured" });
  }

  const fetchImpl = ctx.fetchImpl || fetch;
  let upstream;
  let data = null;
  try {
    upstream = await fetchImpl(PIPELINE_URL_OF(ctx) + "/api/ingest/web", {
      method: "POST",
      headers: { "content-type": "application/json", authorization: "Bearer " + token },
      body: JSON.stringify({ leads: [lead] }),
      signal: AbortSignal.timeout(10000),
    });
    data = await upstream.json().catch(() => null);
  } catch (err) {
    console.error("lead not sent: pipeline request failed");
    return json(502, { ok: false, error: "not_saved" });
  }
  if (!upstream.ok || !data || data.ok !== true || data.skipped || (!data.added && !data.updated && !data.unchanged)) {
    console.error("lead not sent: pipeline status " + upstream.status);
    return json(502, { ok: false, error: "not_saved" });
  }
  const result = data.added ? "added" : data.updated ? "updated" : "unchanged";
  console.log("lead forwarded " + result);
  return json(200, { ok: true, result });
}

function PIPELINE_URL_OF(ctx) {
  return String(ctx.pipelineUrl || PIPELINE_URL).replace(/\/+$/, "");
}

function listen() {
  const token = process.env.PIPELINE_WEB_TOKEN || "";
  const hits = new Map();
  const server = createServer(async (req, res) => {
    try {
      const host = req.headers.host || "127.0.0.1:" + PORT;
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const body = Buffer.concat(chunks);
      const request = new Request("http://" + host + req.url, {
        method: req.method,
        headers: req.headers,
        body: req.method === "GET" || req.method === "HEAD" ? undefined : body,
      });
      const response = await handleRequest(request, {
        root: ROOT,
        token,
        pipelineUrl: PIPELINE_URL,
        ip: req.socket.remoteAddress || "unknown",
        hits,
      });
      const headers = Object.fromEntries(response.headers);
      res.writeHead(response.status, headers);
      res.end(Buffer.from(await response.arrayBuffer()));
    } catch (err) {
      console.error("request failed");
      res.writeHead(500, { "content-type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ ok: false, error: "Something went wrong." }));
    }
  });
  server.listen(PORT, "127.0.0.1", () => {
    console.log("ALF Funding 2099 at http://127.0.0.1:" + PORT + " (pipeline token " + (token.trim() ? "set" : "not set") + ")");
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) listen();
