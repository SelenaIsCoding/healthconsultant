<template>
  <h2>{{facts?'个人档案':'健康计划'}}</h2>
  <p>{{facts?'仅保存本人逐项确认的信息。报告指标请在报告时间线核对。':'保存仅供本人查看。跨会话继续时，需另行允许云端处理当前计划。'}}</p>
  <p role="alert">{{error}}</p>
  <template v-if="!edit">
    <button v-if="enabled" class="accent" @click="start()">＋ {{facts?'新增事实':'制定计划'}}</button>
    <p v-if="!records.length">暂无已确认记录</p>
    <article v-for="r in records" :key="r.id">
      <h3>{{facts?fields[r.field]+' · '+r.value:r.goal+' · '+states[r.status]}}</h3>
      <p v-if="facts">本人确认 · {{new Date(r.confirmed_at).toLocaleDateString()}}</p>
      <template v-else>
        <p v-if="r.needs_review" role="status">关联资料已变更，计划已暂停。请重新核对目标和里程碑后再授权。</p>
        <ol><li v-for="(m,i) in r.items" :key="i">{{m.title}} · {{m.status==='completed'?'已完成':m.available?'可推进':'等待前置项或恢复'}}</li></ol>
        <p v-for="q in r.questions" :key="q">待决 · {{q}}</p>
        <details><summary>确认历史</summary><p v-for="d in r.decisions" :key="d.confirmed_at">{{new Date(d.confirmed_at).toLocaleString()}} · {{d.decision.goal}} · {{d.decision.items.filter(i=>i.status==='completed').length}} 项完成</p></details>
        <button v-if="enabled && r.status==='active' && r.cloud" @click="$emit('continue',r)">在对话中继续</button>
      </template>
      <button @click="start(r)">{{facts?'纠正':'调整计划与授权'}}</button>
      <button @click="remove(r)">{{facts?'撤销并删除':'删除计划'}}</button>
    </article>
  </template>
  <form v-else-if="!preview" @submit.prevent="prepare">
    <p v-if="!facts && task?.plan_draft">以下为尚未保存的计划草稿，可逐项修改，确认后才会保存。</p>
    <template v-if="facts">
      <label>字段<select v-model="edit.field"><option v-for="(v,k) in fields" :key="k" :value="k">{{v}}</option></select></label>
      <label>本人提供的内容<input required v-model.trim="edit.value"></label>
    </template>
    <template v-else>
      <label>目标<input required v-model.trim="edit.goal"></label>
      <p v-if="!enabled">当前仅可纠正内容或撤销云端授权。</p>
      <label>状态<select :disabled="!enabled" v-model="edit.status"><option v-for="(v,k) in states" :key="k" :value="k">{{v}}</option></select></label>
      <div v-for="(m,i) in edit.items" :key="i">
        <label>里程碑 {{i+1}}<input required v-model.trim="m.title"></label>
        <label v-for="j in i" :key="j"><input type="checkbox" v-model="m.depends_on" :disabled="!enabled" :value="j-1">依赖第 {{j}} 项</label>
        <label><input type="checkbox" v-model="m.status" true-value="completed" false-value="pending" :disabled="!enabled || m.depends_on.some(j=>edit.items[j].status!=='completed')">已完成</label>
      </div>
      <button type="button" v-if="enabled" @click="edit.items.push(item())">＋ 添加里程碑</button>
      <button type="button" v-if="enabled && edit.items.length>1" @click="edit.items.pop()">移除末项</button>
      <label>待决问题（每行一条）<textarea v-model="questions"></textarea></label>
      <label><input type="checkbox" v-model="edit.cloud" :disabled="!enabled && !records.find(r=>r.id===edit.id)?.cloud">允许在我选择此计划时发送给云端模型</label>
    </template>
    <button class="accent">预览变更</button><button type="button" @click="edit=null">取消</button>
  </form>
  <template v-else>
    <h3>确认保存范围</h3>
    <p v-if="preview.source_count">本次计划关联 {{preview.source_count}} 份资料。资料失效时，计划将暂停并关闭云端处理。</p>
    <ul v-if="!facts && preview.before">
      <li v-for="line in planChanges(preview.before, preview.after)" :key="line">{{line}}</li>
    </ul>
    <p v-if="facts && preview.before">原记录 · {{preview.before.goal||preview.before.value}}</p>
    <p v-if="facts">{{fields[edit.field]}} · {{edit.value}}（本人提供）</p>
    <template v-else>
      <p>{{edit.goal}} · {{states[edit.status]}} · {{edit.cloud?'允许所选计划云端处理':'仅保存'}}</p>
      <p v-for="(m,i) in edit.items" :key="i">{{i+1}}. {{m.title}} · {{m.status==='completed'?'已完成':'待完成'}} · 依赖 {{m.depends_on.map(j=>j+1).join('、')||'无'}}</p>
      <p>{{questions}}</p>
    </template>
    <button class="accent" @click="save">确认保存</button><button @click="preview=null">返回修改</button><button @click="preview=edit=null">放弃</button>
  </template>
</template>
<script setup>
import {ref,onMounted} from 'vue'
import {api} from '../api'
import {planChanges} from '../state/plans'
const props=defineProps({enabled:Boolean,facts:Boolean,task:Object})
const emit=defineEmits(['continue','saved'])
const fields={preference:'偏好',constraint:'限制',allergy:'过敏史',history:'既往史'}
const states={active:'进行中',paused:'已暂停',completed:'已完成'}
const records=ref([]),edit=ref(null),preview=ref(null),questions=ref(''),error=ref('')
const path=props.facts?'health-facts':'health-plans'
let key
const item=()=>({title:'',depends_on:[],status:'pending'})
async function refresh(){try{records.value=await api.resource(path);error.value=''}catch(e){error.value=e.message}}
onMounted(async()=>{
  await refresh()
  if(!props.task||error.value)return
  const existing=records.value.find(r=>r.id===props.task.plan_id)
  if(props.task.plan_id&&!props.facts&&!existing){error.value='关联计划已失效';return}
  start(existing || (!props.facts && props.task.plan_draft))
})
function start(r){
  const data=r?.id?{id:r.id,expected_revision:r.revision}:{}
  if(props.task)Object.assign(data,{skill_run_id:props.task.skill_run_id,skill_revision:props.task.revision})
  questions.value=r?.questions?.join('\n')||''
  edit.value=props.facts?{...data,field:r?.field||'preference',value:r?.value||''}:{...data,goal:r?.goal||'',cloud:r?.cloud||false,status:r?.status||'active',items:r?.items.map(({title,status,depends_on})=>({title,status,depends_on:[...depends_on]}))||[item()]}
}
async function prepare(){
  if(!props.facts)edit.value.questions=questions.value.split('\n').filter(Boolean)
  try{preview.value=await api.resource(path+'/preview','POST',edit.value);key=crypto.randomUUID();error.value=''}catch(e){error.value=e.message}
}
async function save(){
  try{
    const id=edit.value.id
    await api.resource(id?path+'/'+id:path,id?'PATCH':'POST',{...edit.value,preview_digest:preview.value.preview_digest},key)
    edit.value=preview.value=null;emit('saved');if(!props.task)await refresh()
  }catch(e){error.value=e.message}
}
async function remove(r){
  if(!confirm('确认删除此记录及其历史？'))return
  try{await api.resource(path+'/'+r.id+'?expected_revision='+r.revision,'DELETE',undefined,crypto.randomUUID());await refresh()}catch(e){error.value=e.message}
}
</script>
