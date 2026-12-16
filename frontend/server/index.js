// Express production server and reverse proxy for the Vue frontend and Python API.
import "dotenv/config";
import express from "express";
import cors from "cors";
import path from "node:path";
import { Readable } from "node:stream";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
const port = Number(process.env.NODE_PORT || process.env.PORT || 3000);
const pythonApiBase = process.env.PYTHON_API_BASE || "http://localhost:8787";

app.use(cors());
app.use(express.json({ limit: "2mb" }));

async function checkPythonApi() {
  try {
    const response = await fetch(`${pythonApiBase}/api/health`);
    return response.ok;
  } catch {
    return false;
  }
}

async function proxyToPython(req, res) {
  const target = `${pythonApiBase}${req.originalUrl}`;
  const contentType = req.headers["content-type"] || "application/json";
  const isMultipart = contentType.startsWith("multipart/form-data");
  const headers = {
    "Content-Type": contentType,
    ...(req.headers["idempotency-key"] ? { "Idempotency-Key": req.headers["idempotency-key"] } : {}),
    ...(req.headers.authorization ? { Authorization: req.headers.authorization } : {})
  };

  try {
    const options = {
      method: req.method,
      headers,
      body: ["GET", "HEAD"].includes(req.method)
        ? undefined
        : isMultipart
          ? req
          : JSON.stringify(req.body || {})
    };
    if (isMultipart) options.duplex = "half";
    const response = await fetch(target, options);

    res.status(response.status);
    res.type(response.headers.get("content-type") || "application/json");
    if (!response.body) return res.end();
    Readable.fromWeb(response.body).pipe(res);
  } catch (error) {
    res.status(503).json({
      error: "Python API 未启动或无法访问",
      detail: error.message,
      python_api_base: pythonApiBase,
      fix: "请确认已运行：python -m uvicorn backend.app:app --host 0.0.0.0 --port 8787 --reload。也可以直接在 frontend 目录运行 npm run dev，它会同时启动 Python API、Node 网关和 Vue。"
    });
  }
}

app.all("/api/*", proxyToPython);

if (process.env.NODE_ENV === "production") {
  const distDir = path.resolve(__dirname, "../dist");
  app.use(express.static(distDir));
  app.get("*", (_req, res) => {
    res.sendFile(path.join(distDir, "index.html"));
  });
}

app.listen(port, process.env.NODE_HOST || undefined, () => {
  console.log(`Node BFF running on http://localhost:${port}`);
  console.log(`Proxying /api/* to ${pythonApiBase}`);
  checkPythonApi().then((ok) => {
    if (!ok) {
      console.warn(
        `Python API is not reachable at ${pythonApiBase}. Run: python -m uvicorn backend.app:app --host 0.0.0.0 --port 8787 --reload`
      );
    }
  });
});
