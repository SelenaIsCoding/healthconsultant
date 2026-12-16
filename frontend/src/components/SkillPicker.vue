<template>
  <div class="skill-picker" role="listbox" aria-label="可选技能">
    <button v-for="(item,i) in items" :key="item.skill_id" type="button" role="option" :aria-selected="index===i" @mousedown.prevent @click="$emit('choose',item)">
      <strong>{{ selected.includes(item.skill_id)?'✓ ':'◇ ' }}{{ item.display_name }}</strong><small>{{ item.description }}</small>
    </button>
    <p v-if="!items.length">无匹配技能，按 Esc 关闭</p>
  </div>
</template>
<script setup>
import {watch,nextTick} from 'vue'
const props=defineProps({items:Array,index:Number,selected:Array})
defineEmits(['choose'])
watch(()=>props.index,()=>nextTick(()=>document.querySelector('.skill-picker [aria-selected=true]')?.scrollIntoView({block:'nearest'})))
</script>
