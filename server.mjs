// Local preview. The live site is the Worker in worker.mjs, on alffunding.com.
//
//   PIPELINE_WEB_TOKEN=... node server.mjs
//
// The token stays in the environment. It must never be written into index.html.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { handleRequest as handleLead, buildLead, FieldError } from "./lead.mjs";

export { buildLead, FieldError };

const ROOT = fileURLToPath(new URL(".", import.meta.url));
const PIPELINE_URL = (process.env.PIPELINE_URL || "https://pipeline.smartr8.com").replace(/\/+$/, "");
const PORT = Number(process.env.PORT || 4173);

export async function handleRequest(request, ctx) {
  const url = new URL(request.url);
  const path = url.pathname;
  let html = ctx.html;
  if (!html && request.method === "GET" && (path === "/" || path === "/index.html")) {
    html = await readFile(join(ctx.root || ROOT, "index.html"), "utf8");
  }
  return handleLead(request, { ...ctx, html });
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
    } catch {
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
