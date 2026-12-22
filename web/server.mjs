import http from "node:http";
import { fileURLToPath } from "node:url";
import next from "next";
import network from "next/dist/lib/get-network-host.js";

const port = Number(process.env.PORT || 3088);
const host = process.env.HOST || "0.0.0.0";
const origin = new URL(process.env.SCRIPTGEN_API_ORIGIN || "http://127.0.0.1:8000");
const __dirname = fileURLToPath(new URL(".", import.meta.url));
const app = next({ dev: false, dir: __dirname });
await app.prepare();
const handle = app.getRequestHandler();

function proxy(req, res) {
  function fail() {
    if (res.destroyed || res.writableEnded) return;
    if (res.headersSent) {
      res.destroy();
      return;
    }
    res.writeHead(502, { "content-type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({ detail: "Bad Gateway" }));
  }

  try {
    const upstream = http.request(origin, {
      method: req.method,
      path: req.url,
      headers: req.headers,
      timeout: 0,
    }, (response) => {
      res.writeHead(response.statusCode, response.rawHeaders);
      response.on("error", fail);
      response.pipe(res);
    });
    upstream.setTimeout(0);
    upstream.on("error", fail);
    res.on("close", () => upstream.destroy());
    req.on("error", () => upstream.destroy());
    req.pipe(upstream);
  } catch {
    fail();
  }
}

http.createServer((req, res) => {
  // Replace every incoming forwarding identity before either routing path.
  req.headers["x-real-client-ip"] = req.socket.remoteAddress || "";
  req.headers["x-forwarded-for"] = req.socket.remoteAddress || "";
  req.headers["x-forwarded-host"] = req.headers.host || "";
  if (req.url.startsWith("/api/") || req.url === "/mcp" || req.url.startsWith("/mcp/") || req.url.startsWith("/mcp?")) {
    proxy(req, res);
  } else {
    if (!req.url.startsWith("/_next/static/")) {
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
    }
    handle(req, res);
  }
}).listen(port, host, () => {
  const address = host === "0.0.0.0" || host === "::"
    ? network.getNetworkHost("IPv4") || host
    : host;
  console.log(`Local: http://localhost:${port}`);
  console.log(`Network: http://${address.includes(":") ? `[${address}]` : address}:${port}`);
});
