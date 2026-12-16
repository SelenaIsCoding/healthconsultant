<!-- Main health consultation UI, including authentication, chat, and file workflows. -->
<template>
  <main v-if="!user" class="auth-page">
    <section class="auth-panel" aria-labelledby="auth-title">
      <div class="brand-lockup"><span class="brand-mark">脉</span><strong>小脉</strong></div>
      <div>
        <p class="eyebrow">AI Health Consultant</p>
        <h1 id="auth-title">你的 AI 健康助手</h1>
        <p class="muted">登录后继续健康问答、报告解读和历史会话。</p>
      </div>
      <div class="auth-tabs" role="tablist" aria-label="账号操作">
        <button role="tab" :aria-selected="authMode === 'login'" :class="{ active: authMode === 'login' }" @click="authMode = 'login'">登录</button>
        <button role="tab" :aria-selected="authMode === 'register'" :class="{ active: authMode === 'register' }" @click="authMode = 'register'">注册</button>
      </div>
      <form class="auth-form" @submit.prevent="submitAuth">
        <label>用户名<input v-model.trim="authForm.username" required autocomplete="username" /></label>
        <label>密码<input v-model="authForm.password" required minlength="8" type="password" :autocomplete="authMode === 'login' ? 'current-password' : 'new-password'" /></label>
        <label v-if="authMode === 'register'">昵称<input v-model.trim="authForm.display_name" autocomplete="name" /></label>
        <label v-if="authMode === 'register'">邮箱<input v-model.trim="authForm.email" type="email" autocomplete="email" /></label>
        <div v-if="error" class="inline-error" role="alert"><span>!</span><p>{{ error }}</p></div>
        <button class="primary-btn" :disabled="loading">{{ loading ? "处理中…" : authMode === "login" ? "登录" : "创建账号" }}</button>
      </form>
    </section>
  </main>

  <main v-else class="app-shell" @keydown.esc="closeOverlays">
    <button class="mobile-menu" aria-label="打开会话列表" @click="sidebarOpen = true">☰</button>
    <div v-if="sidebarOpen" class="scrim" @click="sidebarOpen = false"></div>

    <aside class="sidebar" :class="{ open: sidebarOpen }" aria-label="会话导航">
      <div class="sidebar-brand">
        <div class="brand-lockup"><span class="brand-mark">脉</span><strong>小脉</strong></div>
        <button class="ghost-icon desktop-collapse" aria-label="收起导航" @click="sidebarOpen = false">◧</button>
      </div>
      <button class="new-chat-btn" @click="createConversation"><span>✦</span> 开启新对话 <kbd>⌘ K</kbd></button>

      <nav class="skill-nav"><button @click="panel='skills'">◇ 技能</button><button @click="panel='plans'">▤ 健康计划</button><button @click="panel='facts'">＋ 个人档案</button></nav>
      <section class="conversation-section" aria-labelledby="history-title">
        <div class="section-title"><h2 id="history-title">对话记录</h2><button class="ghost-icon" aria-label="刷新对话" @click="loadConversations">↻</button></div>
        <div v-if="conversationLoading" class="side-skeleton" aria-label="正在加载会话"><i></i><i></i><i></i></div>
        <div v-else-if="!conversations.length" class="sidebar-empty">还没有对话<br />从一次健康提问开始吧</div>
        <div v-else class="history-list">
          <article v-for="item in conversations" :key="item.conversation_id" class="history-item" :class="{ active: item.conversation_id === activeConversationId }">
            <button class="history-main" @click="selectConversation(item.conversation_id)">
              <span>◎</span><span>{{ item.title || "未命名对话" }}</span>
            </button>
            <div class="history-actions">
              <button aria-label="重命名会话" @click="startRename(item)">✎</button>
              <button aria-label="删除会话" @click="removeConversation(item)">×</button>
            </div>
          </article>
        </div>
      </section>

      <div class="sidebar-footer">
        <ReportTimeline v-if="sessionVerified" :key="'reports' + user.user_id" />
        <KnowledgeLibrary v-if="sessionVerified" :key="user.user_id" />
        <div class="account-row"><span class="account-avatar">{{ (user.display_name || user.username).slice(0, 1) }}</span><span><strong>{{ user.display_name || user.username }}</strong><small>{{ sessionVerified ? "已安全登录" : "正在验证登录…" }}</small></span><button aria-label="退出登录" @click="logout">↪</button></div>
      </div>
    </aside>

    <section class="workspace">
      <header class="workspace-header">
        <div><span class="online-dot"></span> 小脉 · AI 健康咨询师</div>
        <div class="header-actions"><span class="privacy-pill">附件按轮授权 · 档案和计划确认后保存</span><button class="ghost-icon" aria-label="新建对话" @click="createConversation">＋</button></div>
      </header>

      <div v-if="error" class="error-banner" role="alert">
        <span class="error-symbol">!</span><div><strong>操作没有完成</strong><p>{{ error }}</p></div>
        <button v-if="retryAction" @click="retryLastAction">重试</button><button aria-label="关闭错误" @click="error = ''">×</button>
      </div>

      <section ref="messagePane" class="conversation-canvas" aria-live="polite" :aria-busy="loading">
        <div v-if="messageLoading" class="page-loading"><div class="spinner"></div><p>正在载入健康记录…</p></div>

        <div v-else-if="!messages.length" class="welcome-state">
          <div class="hero-orbit" aria-hidden="true"><span>脉</span></div>
          <p class="welcome-kicker">随时在线 · 谨慎可靠</p>
          <h1>我是 <em>小脉</em><br />你的 AI 健康助手</h1>
          <p>医学问题、解读报告、健康建议，都可以来问我。</p>
          <div class="quick-grid" aria-label="快捷入口">
            <button v-for="entry in quickEntries" :key="entry.title" @click="useQuickEntry(entry)"><span :class="`quick-icon ${entry.tone}`">{{ entry.icon }}</span><span><strong>{{ entry.title }}</strong><small>{{ entry.description }}</small></span><b>→</b></button>
          </div>
        </div>

        <div v-else class="message-stack">
          <article v-for="message in messages" :key="message.message_id || message.id" class="message-row" :class="message.role">
            <div v-if="message.role === 'user'" class="user-message"><span>{{ message.content }}</span><small v-if="message.metadata?.file_ids?.length">📎 {{ message.metadata.file_ids.length }} 个附件</small></div>
            <div v-else class="assistant-turn">
              <ExecutionTrace :message="message" :summary="executionLabel(message)" :label="skillLabel"/>
              <section v-if="message.content || !message.streaming" class="answer-card">
              <header><span class="assistant-avatar">脉</span><div><strong>小脉的健康建议</strong><small>基于当前信息整理，不替代医生诊断</small></div><span class="answer-status">{{ message.streaming ? '回答中…' : responseFailed(message) ? '未完成' : statuses[message.metadata?.skill_status] || '已完成' }}</span></header>
              <div v-if="(message.metadata?.requires_emergency ?? (message.metadata?.risk_level === 'high'))" class="risk-card high"><span class="card-label">高风险提示</span><strong>请优先处理危险信号</strong><p>如症状正在发生或持续加重，请立即联系急救或前往急诊。</p></div>
              <div class="answer-content">{{ message.content }}<i v-if="message.streaming" class="stream-cursor"></i></div>
              <details v-if="message.metadata?.sources?.length" class="answer-sources">
                <summary>参考来源 · {{ message.metadata.sources.length }} 条<span class="sources-note">本地知识库优先</span><span class="trace-chevron" aria-hidden="true">›</span></summary>
                <ul><li v-for="source in message.metadata.sources" :key="source.evidence_id"><span class="source-badge">{{ source.source === 'web' ? '网络' : source.source === 'attachment' ? '附件' : '知识库' }}</span><a v-if="safeSourceUrl(source.url)" :href="source.url" target="_blank" rel="noopener noreferrer">[{{ source.evidence_id }}] {{ source.title }}</a><span v-else>[{{ source.evidence_id }}] {{ source.title }}</span><details v-if="source.excerpt"><summary>查看证据</summary><p>{{source.excerpt}}</p><small>{{source.version_id}} {{source.chunk_id}}</small></details><small v-if="source.locator">{{ source.locator }}</small></li></ul>
              </details>
              <footer><span>内容由 AI 生成，请结合实际情况判断</span><button aria-label="复制回答" @click="copyText(message.content)">复制</button></footer>
              </section>
            </div>
          </article>
        </div>
      </section>

      <section class="composer-wrap" aria-label="咨询输入区">
        <div v-if="selectedFiles.length" class="file-strip">
          <article v-for="file in selectedFiles" :key="file.file_id || file.localId" class="file-chip" :class="file.status">
            <span class="file-type">{{ fileIcon(file) }}</span><div><strong>{{ file.name }}</strong><small>{{ fileStateLabel(file) }}</small><div v-if="file.status === 'uploading'" class="mini-progress"><i :style="{ width: `${file.progress || 0}%` }"></i></div></div>
            <label v-if="isVisionPhoto(file)">
              <input v-model="visionIds" type="checkbox" :value="file.file_id" />
              本轮使用 Qwen-VL（硅基流动）
            </label>
            <button v-if="file.status === 'needs_confirmation'" @click="openPreview(file)">确认</button><button v-else-if="file.status === 'failed'" @click="retryFile(file)">重试</button><button v-else @click="openPreview(file)">预览</button><button aria-label="移除附件" @click="removeSelectedFile(file)">×</button>
          </article>
        </div>
        <small v-if="resuming" role="status">正在核对任务和附件…</small>
        <small v-if="selectedFiles.length>5" role="alert">最多选择五个附件，请移除多余的附件。</small>
        <ReportComparison v-if="readyReports.length>1" :key="JSON.stringify(readyReports.map(f=>f.file_id))" :files="readyReports"/>
        <TaskProgress :runs="runs" :enabled="caps.enabled" :label="skillLabel" :caps="caps" @review="reviewTask" @action="runAction"/>
        <form class="composer" @submit.prevent="sendMessage">
          <SkillPicker v-if="picker" :items="choices" :selected="selectedSkills" :index="cursor" @choose="choose"/>
          <div v-if="selectedSkills.length || plan || continuation" class="skill-chips">
            <SkillChip v-for="id in selectedSkills" :key="id" :label="skillLabel(id)" @remove="pick(id)"/>
            <SkillChip v-if="plan" :label="plan.goal" @remove="plan=null"/>
            <SkillChip v-if="continuation" label="继续任务" @remove="continuation=null;plan=null"/>
          </div>
          <textarea ref="composerInput" v-model="messageDraft" :placeholder="caps.enabled?'输入消息，$ 选择技能，/ 查看命令':'描述你的健康问题…'" rows="2" @input="typed" @keydown="keyDown"></textarea>
          <div class="composer-tools">
            <div><button type="button" class="tool-btn" aria-label="上传文件，快捷键 Control 或 Command 加 U" @click="fileInput?.click()">▧</button><input ref="fileInput" class="visually-hidden" type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.heic,.heif,.avif" multiple @change="handleFileInput" /><button v-if="caps.enabled" type="button" class="skill-open" @click="openPicker">◇ 技能</button><span v-else>PDF / 图片 · 单个不超过 10MB</span></div>
            <button class="send-btn" :disabled="!canSend" aria-label="发送咨询">↑</button>
          </div>
        </form>
        <p class="composer-note">AI 建议仅供参考，如遇紧急症状请立即联系急救或前往医院。</p>
      </section>
    </section>

    <div v-if="panel" class="modal-backdrop skill-overlay" @click.self="closePanel" @keydown.esc="closePanel">
      <section class="skill-panel" role="dialog" aria-modal="true" aria-label="健康管理">
        <button class="panel-close" aria-label="关闭" @click="closePanel">×</button>
        <HealthPlan v-if="panel==='plans'" :enabled="caps.plans" :task="reviewing" @saved="finishReview" @continue="continuePlan"/>
        <HealthFactReview v-else-if="panel==='facts'" :enabled="caps.plans" :task="reviewing" @saved="finishReview"/>
        <SkillManager v-else :entries="entries" :caps="caps" :create="panel==='creator'" :task="reviewing" @saved="finishReview" @changed="loadSkills"/>
      </section>
    </div>
    <div v-if="previewFile" class="modal-backdrop" role="presentation" @click.self="previewFile = null">
      <section class="preview-modal" role="dialog" aria-modal="true" aria-labelledby="preview-title">
        <header><div><p class="eyebrow">文件预览</p><h2 id="preview-title">{{ previewFile.name }}</h2></div><button aria-label="关闭预览" @click="previewFile = null">×</button></header>
        <div class="preview-meta"><span>{{ fileIcon(previewFile) }} {{ formatBytes(previewFile.size_bytes) }}</span><span>{{ previewFile.page_count || 1 }} 页</span><span :class="`file-status ${previewFile.status}`">{{ fileStateLabel(previewFile) }}</span></div>
        <div v-if="previewReport" class="report-preview">
          <div class="report-heading"><div><span>报告类型</span><strong>{{ previewReport.report_type }}</strong></div><div><span>报告日期</span><strong>{{ previewReport.report_date || '未识别' }}</strong></div></div>
          <div v-if="previewReport.confirmation_fields?.length" class="confirm-notice"><strong>需要确认 {{ previewReport.confirmation_fields.length }} 个低置信字段</strong><p>请对照原报告核对后再继续，系统不会在确认前解释这些字段。</p></div>
          <div class="preview-table" role="table" aria-label="报告指标"><div class="table-row table-head" role="row"><span>指标</span><span>结果</span><span>参考区间</span><span>标记</span></div><div v-for="metric in previewReport.metrics" :key="metric.name" class="table-row" role="row"><span>{{ metric.name }}</span><span>{{ metric.value }} {{ metric.unit }}</span><span>{{ metric.reference_text }}</span><span :class="`flag ${metric.abnormal_flag}`">{{ flagLabel(metric.abnormal_flag) }}</span></div></div>
        </div>
        <div v-else class="ocr-preview"><p>{{ previewFile.metadata?.ocr?.text || '当前文件暂无可预览文字。' }}</p></div>
        <footer><button class="secondary-btn" @click="previewFile = null">关闭</button><button v-if="previewFile.status === 'needs_confirmation'" class="danger-quiet" :disabled="confirming" @click="confirmPreview(false)">识别有误</button><button v-if="previewFile.status === 'needs_confirmation'" class="primary-btn compact" :disabled="confirming" @click="confirmPreview(true)">{{ confirming ? '确认中…' : '已核对，确认字段' }}</button></footer>
      </section>
    </div>
  </main>
</template>

<script setup>
import {watch} from 'vue'
import {trigger,toggle,keyAction,mergeStep,statuses,selectableSkills,reselectReports} from './state/skills.js'
import SkillChip from './components/SkillChip.vue'
import SkillPicker from './components/SkillPicker.vue'
import ExecutionTrace from './components/ExecutionTrace.vue'
import ReportComparison from './components/ReportComparison.vue'
import TaskProgress from './components/TaskProgress.vue'
import SkillManager from './components/SkillManager.vue'
import HealthPlan from './components/HealthPlan.vue'
import HealthFactReview from './components/HealthFactReview.vue'
import ReportTimeline from "./components/ReportTimeline.vue";
import KnowledgeLibrary from "./components/KnowledgeLibrary.vue";
import { createSession } from "./state/session.js";
import { createAttachments } from "./state/attachments.js";
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { api } from "./api";

const STORAGE_KEY = "healthconsultant_user";
const user = ref(api.hasToken() ? JSON.parse(localStorage.getItem(STORAGE_KEY) || "null") : null);
const sessionVerified = ref(false);
const activeConversationId = ref(localStorage.getItem("healthconsultant_conversation") || "");
const conversations = ref([]);
const messages = ref([]);
const loading = ref(false);
const conversationLoading = ref(false);
const messageLoading = ref(false);
const error = ref("");
const retryAction = ref(null);
const authMode = ref("login");
const messageDraft = ref("");
const sidebarOpen = ref(false);
const entries=ref([]), caps=ref({}), selectedSkills=ref([]), runs=ref([]), panel=ref("")
const reviewing=ref(null)
const resuming=ref(false)
const picker=ref(null), cursor=ref(0), continuation=ref(null), plan=ref(null)
let generation=0
function captureTurn(){
  const valid=session.capture(), version=generation
  return ()=>valid() && generation===version
}
watch([activeConversationId,user],()=>{
  generation++
  resuming.value=false
  reviewing.value=null
  selectedIds.value=[]; selectedSkills.value=[]; runs.value=[]; picker.value=null
  previewFile.value=null; messageDraft.value=""; retryAction.value=null; plan.value=null
  continuation.value=null; panel.value=""; messages.value=[]; loading.value=false
  if(!user.value){ entries.value=[]; caps.value={} }
},{flush:"sync"})
const skillLabel=id=>entries.value.find(s=>s.skill_id===id)?.display_name || id.split("/").pop()
const selectable=computed(()=>selectableSkills(entries.value,caps.value))
const choices=computed(()=>{
  const list=[...selectable.value]
  if(picker.value?.command==="/"){
    for(const [key,label] of [["skills","管理技能"],["plans","继续计划"],["creator","创建技能"]]){
      if(key==="skills"||caps.value[key]) list.unshift({skill_id:key,display_name:label,command:true})
    }
  }
  const query=picker.value?.query.toLowerCase()||""
  return list.filter(s=>[s.name,s.display_name,s.description].some(v=>v?.toLowerCase().includes(query)))
})
async function loadSkills(){
  const valid=session.capture()
  const data=await api.resource("skills")
  if(valid()){ entries.value=data.skills; caps.value={...data.capabilities,options:data.creator_options||{}} }
}
async function loadRuns(){
  const valid=captureTurn()
  if(!activeConversationId.value) return
  const data=await api.resource("conversations/"+activeConversationId.value+"/skill-runs")
  if(valid()) runs.value=data.runs
}
async function runAction(run,action){
  if(resuming.value)return
  const valid=captureTurn()
  resuming.value=action==="resume"
  try {
    const required=action==="resume" ? run.file_ids||[] : []
    if(required.length){
      await loadFiles()
      if(!valid())return
      if(required.some(id=>!files.value.some(f=>f.file_id===id && f.status==="ready"))){
        throw new Error("原附件已失效或待确认，请核对报告后重新开始")
      }
      if(new Set([...required,...selectedIds.value]).size>5)throw new Error("最多选择五个附件，请先移除其他附件")
    }
    let current=run
    if(action!=="resume"||run.status==="paused"||run.expired) current=await api.resource("conversations/"+activeConversationId.value+"/skill-runs/"+run.skill_run_id+"/actions","POST",{action,expected_revision:run.revision})
    if(!valid()) return
    continuation.value=action==="resume"?{...current,file_ids:required}:null
    if(continuation.value){
      selectedSkills.value=[]
      plan.value=null
      if(run.plan_id){
        const selected=await api.resource("health-plans/"+run.plan_id)
        if(!valid())return
        plan.value=selected
      }
      composerInput.value?.focus()
    }
    await loadRuns()
  } catch(err){if(valid())setFailure(err)}
  finally{if(valid())resuming.value=false}
}
function pick(id){
  const next=toggle(selectedSkills.value,id,caps.value.composition?3:1)
  if(next===selectedSkills.value) return setFailure(new Error("最多同时选择三个技能"))
  continuation.value=null; selectedSkills.value=next
}
function choose(item){
  if(!item)return
  const {start,end}=picker.value
  messageDraft.value=messageDraft.value.slice(0,start)+messageDraft.value.slice(end)
  picker.value=null
  if(item.command || item.name==="skill-creator") panel.value=item.command?item.skill_id:"creator"
  else pick(item.skill_id)
  nextTick(()=>composerInput.value?.focus())
}
function typed(event){
  if(!caps.value.enabled||event.isComposing)return
  cursor.value=0
  picker.value=trigger(event.target.value.slice(0,event.target.selectionStart),event.inputType)
}
function keyDown(event){
  const action=keyAction(event,!!picker.value)
  if(!action)return
  event.preventDefault()
  if(action==="send")return sendMessage()
  if(action==="choose")return choose(choices.value[cursor.value])
  if(action==="close"){picker.value=null;return}
  const n=choices.value.length||1
  cursor.value=(cursor.value+n+(action==="next"?1:-1))%n
}
function openPicker(){
  cursor.value=0
  picker.value=picker.value?null:{command:"$",query:"",start:0,end:0}
  composerInput.value?.focus()
}
function reviewTask(run,kind){
  reviewing.value=run
  panel.value=kind
}
async function finishReview(){
  if(!reviewing.value)return
  closePanel()
  continuation.value=null
  await loadRuns()
}
function closePanel(){reviewing.value=null;panel.value="";nextTick(()=>composerInput.value?.focus())}
function continuePlan(item){plan.value=item;continuation.value=null;closePanel()}

const messagePane = ref(null);
const composerInput = ref(null);
const fileInput = ref(null);
let errorTimer = null;

const authForm = reactive({ username: "", password: "", display_name: "", email: "" });
const quickEntries = [
  { icon: "✦", tone: "violet", title: "健康问答", description: "症状与日常健康建议", mode: "qa", prompt: "我想咨询一个健康问题：" },
  { icon: "▤", tone: "blue", title: "报告解读", description: "提取指标并解释异常", mode: "report", prompt: "请帮我解读这份报告，重点关注：" },
  { icon: "⌕", tone: "green", title: "深度搜索", description: "基于知识库查找证据", mode: "search", prompt: "请深入查找并解释：" },
  { icon: "◇", tone: "orange", title: "药盒识别", description: "用法、禁忌与风险提示", mode: "medicine", prompt: "请帮我识别这个药品并说明注意事项：" }
];

const { files, selectedIds, selectedFiles:draftFiles, previewFile, confirming, loadFiles,
  uploadFile, retryFile, confirmPreview, openPreview, removeSelectedFile:removeDraftFile } =
  createAttachments(api, () => captureTurn(), setFailure);
const selectedFiles=computed(()=>{
  const required=continuation.value?.file_ids||[]
  return reselectReports(draftFiles.value,files.value,required)
})
const visionIds = ref([])
const isVisionPhoto = file => file.status === "ready" &&
  ["image/png", "image/jpeg"].includes(file.mime_type) && !file.metadata?.report
watch(selectedFiles, files => {
  visionIds.value = visionIds.value.filter(id => files.some(file => file.file_id === id && isVisionPhoto(file)))
})
const readyReports=computed(()=>selectedFiles.value.filter(f=>f.status==='ready' && f.metadata?.report))
function removeSelectedFile(file){
  if(continuation.value?.file_ids.includes(file.file_id)){
    continuation.value=null
    plan.value=null
  }
  removeDraftFile(file)
}
const session = createSession(api, localStorage, {
  user, sessionVerified, conversations, messages, activeConversationId, messageDraft,
  files, selectedIds, previewFile, confirming, retryAction, sidebarOpen, loading,
  conversationLoading, messageLoading
});
const canSend = computed(() => Boolean(messageDraft.value.trim()) && !loading.value && !resuming.value && selectedFiles.value.length<=5 && (continuation.value?.file_ids||[]).every(id=>selectedFiles.value.some(file=>file.file_id===id)) && selectedFiles.value.every((file) => file.status === "ready"));
const previewReport = computed(() => previewFile.value?.metadata?.report || null);

onMounted(async () => {
  window.addEventListener("keydown", handleGlobalShortcut);
  if (user.value) await bootstrapUser();
});
onBeforeUnmount(() => { window.removeEventListener("keydown", handleGlobalShortcut); clearTimeout(errorTimer); });

function setFailure(err, action = null) {
  if (err?.status === 401 && user.value) {
    clearSession();
    err = new Error("登录已过期，请重新登录");
    action = null;
  }
  error.value = err?.message || "操作失败，请稍后重试";
  retryAction.value = action;
  clearTimeout(errorTimer);
  errorTimer = setTimeout(() => { error.value = ""; retryAction.value = null; }, 5000);
}
async function retryLastAction() { const action = retryAction.value; error.value = ""; retryAction.value = null; if (action) await action(); }
function closeOverlays() { previewFile.value = null; sidebarOpen.value = false; }
function handleGlobalShortcut(event) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); createConversation(); }
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "u") { event.preventDefault(); fileInput.value?.click(); }
}

async function submitAuth() {
  error.value = ""; loading.value = true;
  try {
    const data = authMode.value === "login" ? await api.login({ ...authForm }) : await api.register({ ...authForm });
    api.setToken(data.access_token); sessionVerified.value = true; user.value = data.user; activeConversationId.value = data.conversation_id || "";
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data.user)); localStorage.setItem("healthconsultant_conversation", activeConversationId.value);
    await bootstrapUser();
  } catch (err) { setFailure(err, submitAuth); } finally { loading.value = false; }
}
async function bootstrapUser() {
  conversationLoading.value = true;
  try {
    await Promise.all([loadConversations(), loadFiles(),loadSkills()]);
    if (!user.value) return;
    sessionVerified.value = true;
    const cachedConversationExists = conversations.value.some(
      (item) => item.conversation_id === activeConversationId.value
    );
    if (!cachedConversationExists) {
      activeConversationId.value = conversations.value[0]?.conversation_id || "";
      if (activeConversationId.value) localStorage.setItem("healthconsultant_conversation", activeConversationId.value);
      else localStorage.removeItem("healthconsultant_conversation");
    }
    if (activeConversationId.value) await loadMessages(activeConversationId.value);
  } catch (err) { setFailure(err, bootstrapUser); } finally { conversationLoading.value = false; }
}
async function loadConversations() { const current = session.capture(); const data = await api.listConversations(); if (!current() || !user.value) return; conversations.value = data.conversations || []; }
async function loadMessages(id) { const current = captureTurn(); messageLoading.value = true; try { const [data] = await Promise.all([api.listMessages(id),loadRuns()]); if (!current() || activeConversationId.value !== id) return; messages.value = data.messages || []; await scrollToBottom(); } catch (err) { setFailure(err, () => loadMessages(id)); } finally { messageLoading.value = false; } }
async function createConversation() {
  const valid=captureTurn(); try { const data = await api.createConversation(); if(!valid())return; conversations.value.unshift(data.conversation); await selectConversation(data.conversation.conversation_id); composerInput.value?.focus(); } catch (err) { setFailure(err, createConversation); }
}
async function selectConversation(id) { activeConversationId.value = id; localStorage.setItem("healthconsultant_conversation", id); sidebarOpen.value = false; await loadMessages(id); }
function startRename(item) { const title = window.prompt("输入新的会话名称", item.title || ""); if (title?.trim()) api.updateConversation(item.conversation_id, title.trim()).then(loadConversations).catch((err) => setFailure(err)); }
async function removeConversation(item) { if (!window.confirm(`删除「${item.title || "未命名对话"}」？`)) return; try { await api.deleteConversation(item.conversation_id); await loadConversations(); if (activeConversationId.value === item.conversation_id) { activeConversationId.value = conversations.value[0]?.conversation_id || ""; messages.value = []; if (activeConversationId.value) { localStorage.setItem("healthconsultant_conversation", activeConversationId.value); await loadMessages(activeConversationId.value); } else localStorage.removeItem("healthconsultant_conversation"); } } catch (err) { setFailure(err, () => removeConversation(item)); } }

function safeSourceUrl(value) {
  try { return ["https:", "http:"].includes(new URL(value).protocol); } catch { return false; }
}
function responseFailed(message) {
  return message.metadata?.response_status === "failed" || message.content?.startsWith("我暂时无法完成完整 Agent 流程");
}
function executionLabel(message) {
  const steps = message.metadata?.execution_steps || [];
  const current = steps.find((step) => step.status === "running");
  if (message.streaming) return current ? current.label + "…" : "正在处理…";
  if (message.metadata?.response_status === "failed" || steps.some((step) => step.status === "failed")) return "处理未完成 · 查看执行步骤";
  return `已完成 ${steps.length} 个步骤`;
}

async function sendMessage(replay) {
  const saved=replay?.requestId?replay:null;
  const requestId = saved ? saved.requestId : (globalThis.crypto?.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"));
  if (!canSend.value) return;
  const approvedPhotos = [...visionIds.value]
  if (!activeConversationId.value) {
    const draft={content:messageDraft.value,files:[...selectedIds.value],skills:[...selectedSkills.value],plan:plan.value}
    const valid=session.capture()
    await createConversation()
    if(!valid()||!activeConversationId.value)return
    messageDraft.value=draft.content;selectedIds.value=draft.files;selectedSkills.value=draft.skills;plan.value=draft.plan
  }
  if (!user.value || !activeConversationId.value) return;
  const content=saved?.content??messageDraft.value.trim()
  const fileIds=saved?.fileIds??selectedFiles.value.map(file=>file.file_id)
  const photos = selectedFiles.value.filter(file =>
    fileIds.includes(file.file_id) && approvedPhotos.includes(file.file_id) && isVisionPhoto(file))
  const options=saved?{...saved.options}:{
    ...(selectedSkills.value.length?{requested_skills:[...selectedSkills.value]}:{}),
    ...(continuation.value?{skill_run_id:continuation.value.skill_run_id,expected_revision:continuation.value.revision}:{}),
    ...(plan.value?{plan_id:plan.value.id,plan_revision:plan.value.revision}:{})
  }
  if (!saved && photos.length) options.vision_file_ids = photos.map(file => file.file_id)
  visionIds.value = []
  const current=captureTurn()
  let inProgress=false
  const conversationId = activeConversationId.value;
  const localAssistantId = `stream-${Date.now()}`;
  messageDraft.value = ""; messages.value.push({ message_id: `local-${Date.now()}`, role: "user", content, metadata: { file_ids: fileIds } });
  messages.value.push({ message_id: localAssistantId, role: "assistant", content: "", metadata: { risk_level: "low", execution_steps: [] }, streaming: true });
  loading.value = true; await scrollToBottom();
  const retry = () => { if (!current() || conversationId !== activeConversationId.value) return; messageDraft.value = content; return sendMessage({content,fileIds,options,requestId}); };
  try {
    await api.streamMessage(conversationId, content, fileIds, (event) => {
      if (!current() || conversationId !== activeConversationId.value) return;
      const assistant = messages.value.find((message) => message.message_id === localAssistantId);
      if (event.type === "progress" && assistant) {
        if(!assistant.metadata.execution_steps.length && caps.value.enabled)loadRuns().catch(()=>{})
        const steps = assistant.metadata.execution_steps;
        mergeStep(steps,event);
        scrollToBottom();
      }
      if (event.type === "delta" && assistant) { assistant.content += event.content; scrollToBottom(); }
      if (event.type === "done") {
        inProgress=!!event.in_progress;
        messages.value = event.messages || messages.value;
        conversations.value = event.conversations || conversations.value;
      }
    }, requestId, options);
    if(!current())return
    if(inProgress){
      await loadMessages(conversationId)
      for(let i=0;i<60&&current()&&runs.value.some(r=>r.status==="running"&&!r.expired);i++){
        await new Promise(resolve=>setTimeout(resolve,2000))
        if(current())await loadMessages(conversationId)
      }
    } else await loadRuns()
    if(current()){selectedIds.value=[];selectedSkills.value=[];continuation.value=null;plan.value=null;await scrollToBottom()}
  }
  catch (err) { if (!current() || conversationId !== activeConversationId.value) return; messageDraft.value=content; setFailure(err, err.status ? null : retry); loadMessages(conversationId).catch(()=>{}); messages.value = messages.value.filter((message) => !["local-", "stream-"].some((prefix) => String(message.message_id).startsWith(prefix))); }
  finally { if (current()) loading.value = false; }
}

function useQuickEntry(entry) { const name=({report:"report-analysis",search:"medical-research",medicine:"medication-guidance"})[entry.mode]; selectedSkills.value=caps.value.enabled&&selectable.value.some(s=>s.name===name)?["official/"+name]:[]; continuation.value=null; messageDraft.value = entry.prompt; nextTick(() => composerInput.value?.focus()); if (entry.mode === "report" || entry.mode === "medicine") nextTick(() => fileInput.value?.click()); }
async function handleFileInput(event) { const current = captureTurn(); const selected = Array.from(event.target.files || []); event.target.value = ""; for (const file of selected) if (current()) await uploadFile(file); }
function fileIcon(file) { return file.mime_type === "application/pdf" || file.name?.toLowerCase().endsWith(".pdf") ? "PDF" : "IMG"; }
function fileStateLabel(file) { return ({ uploading: `上传中 ${file.progress || 0}%`, pending: "等待处理", ready: "已解析", needs_confirmation: "待确认", failed: "处理失败", rejected: "已拒绝" })[file.status] || "等待上传"; }
function formatBytes(value = 0) { return value > 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(value / 1024))} KB`; }
function flagLabel(flag) { return ({ high: "偏高", low: "偏低", normal: "正常", abnormal: "异常", unknown: "待判断" })[flag] || flag; }

async function copyText(text) { try { await navigator.clipboard.writeText(text); } catch { setFailure(new Error("复制失败，请手动选择文本")); } }
function clearSession() {
  session.clear();
  authForm.password = "";
}
function logout() { api.logout().catch(() => {}); clearSession(); error.value = ""; }

async function scrollToBottom() { await nextTick(); if (messagePane.value) messagePane.value.scrollTop = messagePane.value.scrollHeight; }
</script>
