<template>
  <SkillCreator v-if="editing" :item="editing" :entries="entries" :options="caps.options" :task="task" @saved="$emit('saved')" @close="editing=null;$emit('changed')"/>
  <template v-else>
    <h2>技能</h2>
    <p v-if="!caps.enabled">当前仅可查看已配置的技能。</p>
    <button v-if="caps.creator" class="accent" @click="editing={}">＋ 创建个人技能</button>
    <p role="alert">{{error}}</p>
    <section v-for="origin in ['official','user']" :key="origin">
      <h3>{{origin==='official'?'官方技能':'个人技能'}}</h3>
      <details v-for="s in entries.filter(x=>x.origin===origin)" :key="s.skill_id" @toggle="inspect($event,s)">
        <summary>{{s.display_name}} · v{{s.version}} · {{s.enabled?'已启用':'已停用'}}</summary>
        <p>{{s.description}}</p>
        <p v-if="details[s.skill_id]">工具 {{details[s.skill_id].tools.join('、')||'无'}} · 依赖 {{details[s.skill_id].children.join('、')||'无'}} · 资源 {{details[s.skill_id].resources.join('、')||'无'}}</p>
        <label><input type="checkbox" :disabled="!caps.enabled" :checked="s.enabled" @change="set(s,!s.enabled,s.allow_auto)">启用</label>
        <label v-if="s.invocation==='both'||origin==='user'"><input type="checkbox" :checked="s.allow_auto" :disabled="!caps.enabled||!s.enabled" @change="set(s,s.enabled,!s.allow_auto)">自动匹配</label>
        <template v-if="origin==='user'">
          <button v-if="caps.creator && details[s.skill_id]" @click="editing=details[s.skill_id]">编辑</button>
          <button @click="remove(s)">删除</button>
          <details v-for="v in history[s.skill_id]" :key="v.version"><summary>版本 {{v.version}}</summary>
            <pre>{{v.definition}}</pre><button v-if="caps.creator && v.version!==Number(s.version)" @click="rollback(s,v)">确认回滚为新版本</button>
          </details>
        </template>
      </details>
    </section>
  </template>
</template>
<script setup>
import {ref} from 'vue'
import {api} from '../api'
import SkillCreator from './SkillCreator.vue'
const props=defineProps({entries:Array,caps:Object,create:Boolean,task:Object})
const emit=defineEmits(['changed','saved'])
const editing=ref(props.create?{}:null), error=ref(''), details=ref({}), history=ref({})
async function inspect(event,s){
  if(!event.target.open)return
  try{
    details.value[s.skill_id]=await api.resource('skills/'+s.skill_id)
    if(s.origin==='user')history.value[s.skill_id]=await api.resource('skills/'+s.skill_id+'/versions')
  }catch(e){error.value=e.message}
}
async function change(s,path,method,data){
  try{
    await api.resource('skills/'+s.skill_id+path,method,data,crypto.randomUUID())
    error.value='';emit('changed')
    if(method!=='DELETE')await inspect({target:{open:true}},s)
  }catch(e){error.value=e.message}
}
function set(s,enabled,allow_auto){return change(s,'/preferences','PUT',{enabled,allow_auto})}
function remove(s){if(confirm('删除技能和全部版本？'))change(s,'?expected_revision='+s.version,'DELETE')}
function rollback(s,{version,expected_revision,preview_digest}){change(s,'/rollback','POST',{version,expected_revision,preview_digest})}
</script>
