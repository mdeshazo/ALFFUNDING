import assert from "node:assert/strict";
import { test } from "node:test";
import { buildLead, handleRequest } from "./server.mjs";

const EXT = "11111111-2222-4333-8444-555555555555";
const good = {
  ext_id: EXT,
  name: "Dana R.",
  phone: "(480) 555-0123",
  email: "Dana@Example.com",
  city: "Mesa",
  state: "az",
  goal: "Rate and term refinance",
  beds: "11 to 20 beds",
  value: "$1,200,000",
  amount: "950000",
  consent: true,
};

function ctx(extra = {}) {
  return { token: "test-token", pipelineUrl: "https://pipeline.test", ip: "127.0.0.1", hits: new Map(), ...extra };
}

test("renovate is filed as cash-out and the summary keeps the real goal", () => {
  const lead = buildLead({ ...good, goal: "Renovate or expand", phone: "4805550199", email: "owner@carehome.test" });
  assert.equal(lead.purpose, "Cash-out refi");
  assert.equal(lead.program, "Non-QM");
  assert.equal(lead.source, "smartr8.com");
  assert.equal(lead.phone, "+14805550199");
  assert.equal(lead.email, "owner@carehome.test");
  assert.match(lead.summary, /Goal: Renovate or expand/);
  assert.match(lead.summary, /Licensed Beds: 11 to 20 beds/);
  assert.match(lead.summary, /Est\. value: \$1,200,000/);
  assert.equal(lead.amount, 950000);
  assert.doesNotMatch(lead.summary, /480|owner@carehome/);
});

test("bad phone, missing consent, and a junk city are rejected", () => {
  assert.throws(() => buildLead({ ...good, phone: "12345" }), /10-digit/);
  assert.throws(() => buildLead({ ...good, consent: false }), /agree/);
  assert.throws(() => buildLead({ ...good, city: "85201" }), /city/);
  assert.equal(buildLead({ ...good, city: "" }).city, null);
});

test("a missing token never calls Pipeline Desk", async () => {
  let called = false;
  const res = await handleRequest(new Request("http://127.0.0.1/api/lead", {
    method: "POST",
    body: JSON.stringify(good),
  }), ctx({ token: "", fetchImpl: () => { called = true; } }));
  assert.equal(res.status, 503);
  assert.equal(called, false);
  assert.equal((await res.json()).error, "not_configured");
});

test("a valid lead is posted once with the bearer token outside the page", async () => {
  const seen = [];
  const res = await handleRequest(new Request("http://127.0.0.1/api/lead", {
    method: "POST",
    body: JSON.stringify(good),
  }), ctx({
    fetchImpl: async (url, opts) => {
      seen.push({ url, opts });
      return new Response(JSON.stringify({ ok: true, added: 1, updated: 0, unchanged: 0, skipped: 0 }), { status: 200 });
    },
  }));
  assert.equal(res.status, 200);
  assert.equal((await res.json()).result, "added");
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, "https://pipeline.test/api/ingest/web");
  assert.equal(seen[0].opts.headers.authorization, "Bearer test-token");
  const body = JSON.parse(seen[0].opts.body);
  assert.equal(body.leads.length, 1);
  assert.equal(body.leads[0].ext_id, EXT);
  assert.equal(body.leads[0].purpose, "Rate/term refi");
  assert.equal(body.leads[0].state, "AZ");
});

test("a skipped upstream lead is a failure, and a honeypot is not forwarded", async () => {
  let calls = 0;
  const fetchImpl = async () => {
    calls += 1;
    return new Response(JSON.stringify({ ok: true, added: 0, skipped: 1 }), { status: 200 });
  };
  const skipped = await handleRequest(new Request("http://127.0.0.1/api/lead", {
    method: "POST",
    body: JSON.stringify(good),
  }), ctx({ fetchImpl }));
  assert.equal(skipped.status, 502);
  const bot = await handleRequest(new Request("http://127.0.0.1/api/lead", {
    method: "POST",
    body: JSON.stringify({ ...good, website: "http://spam.test" }),
  }), ctx({ fetchImpl }));
  assert.equal(bot.status, 200);
  assert.equal(calls, 1);
});

test("the ninth post from one address is refused", async () => {
  const hits = new Map();
  const fetchImpl = async () => new Response(JSON.stringify({ ok: true, added: 1, skipped: 0 }), { status: 200 });
  for (let i = 0; i < 8; i++) {
    const res = await handleRequest(new Request("http://127.0.0.1/api/lead", {
      method: "POST",
      body: JSON.stringify(good),
    }), ctx({ hits, fetchImpl }));
    assert.equal(res.status, 200);
  }
  const blocked = await handleRequest(new Request("http://127.0.0.1/api/lead", {
    method: "POST",
    body: JSON.stringify(good),
  }), ctx({ hits, fetchImpl }));
  assert.equal(blocked.status, 429);
});

test("the page is served and other paths are not", async () => {
  const page = await handleRequest(new Request("http://127.0.0.1/"), ctx());
  assert.equal(page.status, 200);
  const html = await page.text();
  assert.match(html, /id="lead"/);
  assert.doesNotMatch(html, /PIPELINE_WEB_TOKEN|Bearer /);
  const missing = await handleRequest(new Request("http://127.0.0.1/../server.mjs"), ctx());
  assert.equal(missing.status, 404);
});
