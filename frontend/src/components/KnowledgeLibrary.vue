<template>
  <button v-if="enabled" class="library-open" @click="show">知识资料</button>
  <dialog ref="dialog" @close="stop">
    <header><h2>知识资料</h2><button @click="dialog.close()">关闭</button></header>
    <p>上传 PDF、TXT 或 DOCX 作为问答参考。个人检查报告请通过聊天附件上传。</p>
    <p>资料会发送给配置的向量模型处理。默认仅本人可见。</p>
    <label v-if="admin"><input type="checkbox" v-model="publish"> 添加为公共资料</label>
    <input ref="picker" hidden type="file" accept=".txt,.pdf,.docx" @change="upload">
    <button :disabled="busy" @click="choose(null)">添加资料</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="!rows.length">暂无资料</p>
    <article v-for="source in rows" :key="source.version_id">
      <strong>{{ source.title }}</strong>
      <small>{{ source.visibility === 'public' ? '公共' : '私有' }} · 第 {{ source.version_no }} 版 · {{ status(source) }}</small>
      <template v-if="admin || source.visibility === 'private'">
        <button v-if="source.state==='failed'" :disabled="busy" @click="change(() => api.retryJob(source.job_id))">重试</button>
        <button :disabled="busy" @click="choose(source)">替换</button>
        <button :disabled="busy" @click="remove(source)">删除</button>
      </template>
      <WikiReview v-if="source.status==='active'" :source="source.source_id" :review="admin || source.visibility==='private'" />
    </article>
    <footer>
      <button :disabled="!offset || busy" @click="page(-20)">上一页</button>
      <button :disabled="rows.length < 20 || busy" @click="page(20)">下一页</button>
    </footer>
  </dialog>
</template>
<script setup>
import WikiReview from "./WikiReview.vue";
import { ref, onMounted, onBeforeUnmount } from "vue";
import { api } from "../api.js";
const dialog = ref(null), picker = ref(null), rows = ref([]), enabled = ref(false);
const error = ref(""), busy = ref(false), offset = ref(0), admin = ref(false), publish = ref(false);
let replacement, timer, generation = 0;
function status(item) {
  if (item.status === "active") return "可检索";
  return ({failed:"处理失败",running:"正在处理",retry_wait:"等待重试"})[item.state] || "等待处理";
}
function stop() { generation++; clearTimeout(timer); }
async function refresh() {
  stop();
  const ticket = generation;
  try {
    const data = await api.knowledgeSources(offset.value);
    if (ticket !== generation) return;
    enabled.value = true;
    admin.value = data.admin;
    rows.value = data.sources;
    if (dialog.value?.open && rows.value.some(s => s.status === "processing" && s.state !== "failed"))
      timer = setTimeout(refresh, 3000);
  } catch (e) { if (ticket === generation && e.status !== 404) error.value = e.message; }
}
function page(delta) { offset.value += delta; refresh(); }
function show() { dialog.value.showModal(); refresh(); }
function choose(item) { replacement = item; picker.value.click(); }
async function change(action) {
  if (busy.value) return;
  stop();
  const ticket = generation;
  busy.value = true; error.value = "";
  try { await action(); if (ticket === generation) await refresh(); }
  catch (e) { error.value = e.message; }
  finally { busy.value = false; }
}
function upload(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  const target = replacement;
  if (target && !window.confirm("替换后，旧版资料将立即退出检索，并清除相关会话从首次引用起的消息。继续吗？")) return;
  change(() => api.uploadKnowledge(file, target?.source_id, publish.value));
}
function remove(item) {
  if (window.confirm("确定删除该资料及历史版本，并清除相关会话从首次引用起的消息吗？")) change(() => api.removeKnowledge(item.source_id));
}
onMounted(refresh);
onBeforeUnmount(stop);
</script>
<style scoped>
dialog { width:min(540px,90vw);margin:auto;padding:24px;border:0;border-radius:18px;color:#163b36;max-height:80vh;overflow:auto }
dialog::backdrop { background:#132c3155 }
header,footer { display:flex;align-items:center;justify-content:space-between }
article { padding:14px 0;border-bottom:1px solid #dce6e4;overflow-wrap:anywhere }
p,small { display:block;color:#51655f;margin:10px 0 }
button { background:#ecf5f1;color:#145b50;border-radius:10px;padding:8px 12px;margin:4px;cursor:pointer }
button:disabled { opacity:.45 }
[role=alert] { color:#a23b29 }
</style>
