<template>
  <div class="run-strip" v-for="r in runs" :key="r.skill_run_id">
    <span>{{ r.selected_skills.map(label).join('、') || '本轮咨询' }} · {{ r.expired?'执行超时，可继续并重新输入':statuses[r.status] }}</span>
    <template v-if="r.status==='waiting_confirmation'">
      <button v-for="kind in (r.confirmations||[]).filter(k=>k==='creator'?caps.creator:caps.plans)" :key="kind" @click="$emit('review',r,kind)">
        {{kind==='creator'?'预览技能':kind==='facts'?'核对档案':'核对计划'}}
      </button>
      <small v-if="!caps.plans && r.confirmations?.some(k=>k!=='creator')">尚未开放保存，仅供本轮查看</small>
    </template>
    <button v-if="enabled && r.status==='waiting_review'" @click="$emit('action',r,'check_review')">查询审核进度</button>
    <small v-if="r.question">{{r.question}}</small>
    <button v-if="enabled && (r.expired || ['paused','waiting_input','waiting_confirmation'].includes(r.status))" @click="$emit('action',r,'resume')">{{r.file_ids?.length ? '选择原附件并继续（'+r.file_ids.length+'）' : '继续'}}</button>
    <button v-if="!['paused','waiting_review'].includes(r.status)" @click="$emit('action',r,'pause')">暂停</button>
    <button @click="$emit('action',r,'cancel')">退出</button>
  </div>
</template>
<script setup>
import {statuses} from '../state/skills.js'
defineProps({runs:Array,label:Function,enabled:Boolean,caps:Object})
defineEmits(['action','review'])
</script>
