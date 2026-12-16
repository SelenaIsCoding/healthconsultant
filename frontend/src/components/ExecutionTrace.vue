<template>
  <details v-if="message.streaming || steps.length" class="execution-details">
    <summary><span v-if="message.streaming" class="spinner trace-spinner"></span>
      {{ names ? '使用了 '+names+' · ' : '' }}{{ message.streaming ? summary : statuses[message.metadata?.skill_status] || summary }}
      <span class="trace-chevron" aria-hidden="true">›</span></summary>
    <ol><li v-for="step in steps" :key="step.step_id||step.step" :class="step.status"><span aria-hidden="true">{{step.status==='completed'?'✓':step.status==='failed'?'!':'·'}}</span>{{step.label}}<small>{{statuses[step.status]}}</small></li></ol>
  </details>
</template>
<script setup>
import {computed} from 'vue'
import {statuses} from '../state/skills.js'
const props=defineProps({message:Object,summary:String,label:Function})
const steps=computed(()=>props.message.metadata?.execution_steps||[])
const names=computed(()=>props.message.metadata?.selected_skills?.map(props.label).join('、'))
</script>
