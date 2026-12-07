import page from "./index.html";
import { handleRequest } from "./lead.mjs";

const hits = new Map();

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname === "www.alffunding.com") {
      url.hostname = "alffunding.com";
      url.protocol = "https:";
      return Response.redirect(url.toString(), 301);
    }
    return handleRequest(request, {
      html: page,
      token: env.PIPELINE_WEB_TOKEN || "",
      pipelineUrl: env.PIPELINE_URL,
      ip: request.headers.get("CF-Connecting-IP") || "unknown",
      hits,
    });
  },
};
