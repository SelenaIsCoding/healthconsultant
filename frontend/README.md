# AI 健康咨询师 Vue 前端

架构：

- Vue/Vite：页面与交互，默认 `http://localhost:5173`
- Node.js/Express：前后端连接层，默认 `http://localhost:3000`
- Python/FastAPI：业务 API，复用 `backend/app.py` 的完整 Agent/LangGraph 后端逻辑，默认 `http://localhost:8787`

## 启动

推荐直接启动全部服务：

```bash
cd frontend
npm install
npm run dev
```

这会同时启动：

- Python API: `http://localhost:8787`
- Node 网关: `http://localhost:3000`
- Vue 页面: `http://localhost:5173`

访问：

```bash
http://localhost:5173
```

也可以分开启动。

先启动 Python API：

```bash
python -m uvicorn backend.app:app --host 0.0.0.0 --port 8787 --reload
```

再启动 Node 网关和 Vue：

```bash
cd frontend
npm run node
npm run client
```

## 环境变量

Node 网关：

```bash
NODE_PORT=3000
PYTHON_API_BASE=http://localhost:8787
```

Vue：

```bash
VITE_API_BASE=
```

默认情况下，Vue 开发服务器会把 `/api` 代理到 Node 网关，Node 网关再代理到 Python API。
