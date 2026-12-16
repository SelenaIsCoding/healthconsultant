// HTTP client for authenticated REST requests and SSE conversation streaming.
const API_BASE = import.meta.env.VITE_API_BASE || "";
const TOKEN_KEY = "healthconsultant_token";

function responseError(response, data) {
  const detail = data.detail || data.error || "请求失败";
  const message = typeof detail === "string" ? detail : detail.message || detail.code || "请求失败";
  const error = new Error(message);
  error.code = typeof detail === "object" ? detail.code : "REQUEST_FAILED";
  error.status = response.status;
  error.detail = detail;
  return error;
}

async function request(path, options = {}) {
  const { timeoutMs = 30000, ...fetchOptions } = options;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const isFormData = fetchOptions.body instanceof FormData;
    const response = await fetch(`${API_BASE}${path}`, {
      ...fetchOptions,
      signal: controller.signal,
      headers: {
        ...(!isFormData ? { "Content-Type": "application/json" } : {}),
        ...(localStorage.getItem(TOKEN_KEY)
          ? { Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY)}` }
          : {}),
        ...(fetchOptions.headers || {})
      }
    });
    const data = await response.json().catch((error) => {
      if (controller.signal.aborted) throw error;
      return {};
    });
    if (!response.ok) throw responseError(response, data);
    return data;
  } catch (error) {
    if (controller.signal.aborted) throw new Error("请求超时，请稍后重试");
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

async function streamRequest(path, options = {}, onEvent = () => {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(localStorage.getItem(TOKEN_KEY)
        ? { Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY)}` }
        : {})
    },
    ...options
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw responseError(response, data);
  }
  if (!response.body) throw new Error("当前浏览器不支持流式响应");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  let finished=false;
  const consumeEvent = (frame) => {
    const data = frame
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!data) return;
    const event = JSON.parse(data);
    if (event.type === "error") throw Object.assign(new Error(event.message || "流式请求失败"),{status:event.status,code:event.code});
    if (event.type === "done") finished=true;
    onEvent(event);
  };

  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() || "";
    for (const frame of frames) consumeEvent(frame);
    if (done) break;
  }
  if (buffer.trim()) consumeEvent(buffer);
  if (!finished) throw new Error("连接中断，请核对任务进度");
}

export const api = {
  resource(path,method="GET",body,key) {
    return request("/api/"+path,{method,body:JSON.stringify(body),headers:key?{"Idempotency-Key":key}:{}})
  },
  records: () => request("/api/health-records"),
  cloud: enabled => request(`/api/health-records/cloud?enabled=${enabled}`,{method:"PUT"}),
  correct: ({file_id,metric,revision},value) => request(`/api/health-records/${file_id}`,{method:"POST",body:JSON.stringify({metric,revision,value})}),
  wiki: (id,review) => request(`/api/knowledge/sources/${id}/wiki?review=${review}`),
  publishWiki: (id,p) => request(`/api/knowledge/sources/${id}/wiki/${p.id}?digest=${p.digest}`,{method:"POST"}),
  knowledgeSources: offset => request("/api/knowledge/sources?offset=" + offset),
  retryJob: id => request("/api/knowledge/jobs/" + id + "/retry", {method:"POST"}),
  removeKnowledge: id => request("/api/knowledge/sources/" + id, {method:"DELETE"}),
  uploadKnowledge(file, sourceId, shared) {
    const body = new FormData();
    body.append("file", file);
    if (!sourceId) body.append("public", String(shared));
    return request("/api/knowledge/sources" + (sourceId ? "/" + sourceId + "/versions" : ""), {
      method:"POST", headers:{"Idempotency-Key":globalThis.crypto?.randomUUID?.()}, body
    });
  },
  hasToken() {
    return Boolean(localStorage.getItem(TOKEN_KEY));
  },

  setToken(token) {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  },

  register(payload) {
    return request("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  login(payload) {
    return request("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  logout() {
    return request("/api/auth/logout", { method: "POST" });
  },

  listConversations() {
    return request("/api/conversations");
  },

  createConversation(title = "新对话") {
    return request("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title })
    });
  },

  updateConversation(conversationId, title) {
    return request(`/api/conversations/${conversationId}`, {
      method: "PUT",
      body: JSON.stringify({ title })
    });
  },

  deleteConversation(conversationId) {
    return request(`/api/conversations/${conversationId}`, {
      method: "DELETE"
    });
  },

  listMessages(conversationId) {
    return request(`/api/conversations/${conversationId}/messages`);
  },

  sendMessage(conversationId, content, fileIds = []) {
    return request(`/api/conversations/${conversationId}/messages`, {
      method: "POST",
      body: JSON.stringify({ content, file_ids: fileIds, request_id: globalThis.crypto?.randomUUID?.() })
    });
  },

  streamMessage(conversationId, content, fileIds = [], onEvent, requestId = globalThis.crypto?.randomUUID?.(), options = {}) {
    return streamRequest(`/api/conversations/${conversationId}/messages/stream`, {
      method: "POST",
      body: JSON.stringify({ content, file_ids: fileIds, request_id: requestId, ...options })
    }, onEvent);
  },

  listMemories() {
    return request("/api/memories");
  },

  createMemory(content) {
    return request("/api/memories", {
      method: "POST",
      body: JSON.stringify({ content, category: "context", importance: 5 })
    });
  },

  deleteMemory(memoryId) {
    return request(`/api/memories/${memoryId}`, {
      method: "DELETE"
    });
  },

  listFiles() {
    return request("/api/files");
  },

  uploadFile(file) {
    const form = new FormData();
    form.append("file", file);
    return request("/api/files", { method: "POST", body: form });
  },

  getFile(fileId) {
    return request(`/api/files/${fileId}`);
  },

  confirmFile(fileId, accepted = true, correctedText = null) {
    return request(`/api/files/${fileId}/confirm`, {
      method: "POST",
      body: JSON.stringify({ accepted, corrected_text: correctedText })
    });
  },

  deleteFile(fileId) {
    return request(`/api/files/${fileId}`, { method: "DELETE" });
  }
};
