import crypto from "node:crypto";
import express from "express";

const BENCH_TOKEN = Buffer.from("pump-bench-bearer-token-2026", "utf8");
const REQ_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const PORT = Number.parseInt(process.env.PORT ?? "18083", 10);

let reqSeq = 0;
let nextTaskId = 2;
const MAX_BENCH_TASKS = 1024;
const tasks = new Map([[1, { id: 1, title: "alpha", priority: 2 }]]);

const RATE_PER_SEC = 1_000_000;
const BURST = 1_000_000;
const buckets = new Map();

function allowKey(key) {
  const now = Number(process.hrtime.bigint()) / 1e9;
  const entry = buckets.get(key) ?? { tokens: BURST, last: now };
  const elapsed = Math.max(0, now - entry.last);
  const tokens = Math.min(BURST, entry.tokens + elapsed * RATE_PER_SEC);
  if (tokens < 1) {
    buckets.set(key, { tokens, last: now });
    return false;
  }
  buckets.set(key, { tokens: tokens - 1, last: now });
  return true;
}

function sendProblem(res, status, title, detail, extraHeaders = {}) {
  for (const [k, v] of Object.entries(extraHeaders)) {
    res.setHeader(k, v);
  }
  res.status(status).type("application/problem+json").send(
    JSON.stringify({ type: "about:blank", title, status, detail }),
  );
}

const app = express();
app.disable("x-powered-by");

app.use((req, res, next) => {
  const rawId = req.get("x-request-id");
  const reqId = rawId && REQ_ID_RE.test(rawId) ? rawId : `js-req-${++reqSeq}`;
  res.setHeader("X-Request-Id", reqId);
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("X-Frame-Options", "DENY");
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader("Cross-Origin-Opener-Policy", "same-origin");

  if (req.get("origin") === "https://app.example") {
    res.setHeader("Access-Control-Allow-Origin", "https://app.example");
    res.setHeader("Vary", "Origin");
  }

  if (req.path === "/healthz" || req.path === "/readyz") {
    next();
    return;
  }

  const auth = req.get("authorization") ?? "";
  if (!auth.toLowerCase().startsWith("bearer ")) {
    sendProblem(res, 401, "Unauthorized", "authentication required", {
      "WWW-Authenticate": 'Bearer realm="bench"',
    });
    return;
  }
  const cand = Buffer.from(auth.slice(7).trim(), "utf8");
  if (cand.length !== BENCH_TOKEN.length || !crypto.timingSafeEqual(cand, BENCH_TOKEN)) {
    sendProblem(res, 401, "Unauthorized", "authentication required", {
      "WWW-Authenticate": 'Bearer realm="bench"',
    });
    return;
  }
  if (!allowKey("bench-user")) {
    sendProblem(res, 429, "Too Many Requests", "rate limit exceeded", {
      "Retry-After": "1",
    });
    return;
  }
  next();
});

// 미인증 요청이 JSON 본문 파싱 비용을 소모하지 않도록 인증·레이트리밋 뒤에 배치한다.
app.use(express.json({ limit: "1mb" }));
app.use((err, _req, res, next) => {
  if (err && err.type === "entity.too.large") {
    sendProblem(res, 413, "Payload Too Large", "request body too large");
    return;
  }
  if (err && (err.type === "entity.parse.failed" || err instanceof SyntaxError)) {
    sendProblem(res, 400, "Bad Request", "malformed json body");
    return;
  }
  next(err);
});

app.get("/healthz", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.json({ status: "ok" });
});

app.get("/readyz", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.json({ status: "ready" });
});

app.get("/v1/tasks/:id", (req, res) => {
  // parseInt("1abc", 10)의 접두 파싱을 차단해 pump/FastAPI와 정수 검증을 일치시킨다.
  const id = /^\d+$/.test(req.params.id) ? Number.parseInt(req.params.id, 10) : Number.NaN;
  const item = Number.isInteger(id) ? tasks.get(id) : undefined;
  if (!item) {
    sendProblem(res, 404, "Not Found", "task not found");
    return;
  }
  res.json(item);
});

app.post("/v1/tasks", (req, res) => {
  const body = req.body ?? {};
  const errors = [];
  if (typeof body.title !== "string" || body.title.trim().length === 0) {
    errors.push({ field: "title", code: "required", message: "title must be non-empty" });
  } else if (body.title.length > 120) {
    errors.push({ field: "title", code: "max_len", message: "title must be <= 120 chars" });
  }
  if (!Number.isInteger(body.priority) || body.priority < 1 || body.priority > 5) {
    errors.push({ field: "priority", code: "range", message: "priority must be in 1..5" });
  }
  if (errors.length > 0) {
    res.status(422).type("application/problem+json").send(
      JSON.stringify({
        type: "https://pump.blood/problems/validation-error",
        title: "Validation Failed",
        status: 422,
        detail: "request validation failed",
        errors,
        truncated: false,
      }),
    );
    return;
  }
  const id = nextTaskId++;
  const slot = 2 + ((id - 2) % (MAX_BENCH_TASKS - 1));
  const created = { id, title: body.title, priority: body.priority };
  tasks.set(slot, created);
  res.status(201).json(created);
});

app.use((_req, res) => {
  sendProblem(res, 404, "Not Found", "route not found");
});

app.listen(PORT, "127.0.0.1");
