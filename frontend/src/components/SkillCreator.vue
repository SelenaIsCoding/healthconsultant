<template>
  <h2>{{item.skill_id?'编辑':'创建'}}个人技能</h2>
  <form v-if="!preview" @submit.prevent="prepare">
    <label v-for="(label,key) in labels" :key="key">{{label}}<input required v-model.trim="data[key]" :disabled="key==='slug'&&!!item.skill_id"></label>
    <label>输出模板<select v-model="data.template">
      <option :value="null">不使用模板</option>
      <option v-for="(label,id) in options.templates" :key="id" :value="id">{{label}}</option>
    </select></label>
    <h3>步骤</h3>
    <label v-for="(label,key) in actions" :key="key"><input type="checkbox" :value="key" v-model="data.actions">{{label}}</label>
    <h3>委托官方技能</h3>
    <label v-for="s in entries.filter(s=>options.children?.includes(s.skill_id) || data.children.includes(s.skill_id))" :key="s.skill_id"><input type="checkbox" :value="s.skill_id" v-model="data.children">{{s.display_name}}</label>
    <h3>只读工具</h3>
    <label v-for="(label,key) in availableTools" :key="key"><input type="checkbox" :value="key" v-model="data.tools">{{label}}</label>
    <button class="accent" :disabled="busy">校验并预览</button>
  </form>
  <template v-else>
    <pre>{{preview.markdown}}</pre><details open><summary>权限与变更</summary><pre>{{preview.changes}}</pre></details>
    <button :disabled="busy" @click="preview=null">继续修改</button><button class="accent" :disabled="busy" @click="publish">确认发布</button>
  </template>
  <button :disabled="busy && !!preview" @click="cancel">取消草稿</button>
  <p role="alert">{{error}}</p>
</template>
<script setup>
import {ref, computed, onBeforeUnmount} from 'vue'
import {draftSession} from '../state/creator'
import {api} from '../api'
const props=defineProps({item:Object,entries:Array,task:Object,options:{type:Object,default:()=>({})}})
const emit=defineEmits(['close','saved'])
const labels={slug:'英文标识（如 weekly-review）',display_name:'技能名称',description:'在什么情况下使用',input:'必要输入',output:'预期输出',stop:'停止条件'}
const actions={ask:'追问',summarize:'总结',compare:'对比',checklist:'清单'}
const tools={rag_retrieval:'本地检索',report_reader:'报告读取',medicine_reader:'药品核验',mental_support:'心理支持'}
const data=ref(props.item.definition?{...JSON.parse(JSON.stringify(props.item.definition)),expected_revision:Number(props.item.version),skill_id:props.item.skill_id.split('/')[1]}:{tools:[],children:[],actions:['summarize'],template:null})
const preview=ref(null),error=ref('')
const availableTools=computed(()=>Object.fromEntries(Object.entries(tools).filter(([key])=>
  props.options.tools?.includes(key) || data.value.tools.includes(key))))
const busy=ref(false)
const session=draftSession(api.resource)
onBeforeUnmount(()=>{session.cancel().catch(()=>{})})
async function prepare(){
  if(busy.value)return
  busy.value=true
  try{
    preview.value=await session.prepare(data.value)
    error.value=''
  }catch(e){error.value=e.message}finally{busy.value=false}
}
async function publish(){
  if(busy.value)return
  busy.value=true
  try{
    const linked=props.task?{skill_run_id:props.task.skill_run_id,skill_revision:props.task.revision}:{}
    await session.publish(linked)
    emit('saved')
    emit('close')
  }catch(e){error.value=e.message}finally{busy.value=false}
}
async function cancel(){
  try{await session.cancel();emit('close')}catch(e){error.value=e.message}
}
</script>
