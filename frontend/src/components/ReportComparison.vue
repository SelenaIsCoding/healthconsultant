<template>
  <details @toggle="toggle">
    <summary>核对所选报告的日期与单位</summary>
    <div role="status" class="comparison">
      <p>按日期排列已确认指标，日期仅供本地核对。未做单位换算。</p>
      <p v-if="notice">{{notice}}</p>
      <template v-else>
        <p v-for="id in missing" :key="id">{{names.get(id)}} · 暂无已确认指标</p>
        <section v-for="rows in result.series" :key="rows[0].name + rows[0].unit">
          <strong>{{rows[0].name}} · {{rows[0].unit}}</strong>
          <ol><li v-for="m in rows" :key="m.file_id">
            {{m.date}} · {{m.value}} · {{names.get(m.file_id)}} 第 {{m.source.page}} 页
          </li></ol>
        </section>
        <strong v-if="result.separate.length">无法判断趋势</strong>
        <p v-for="m in result.separate" :key="m.file_id + ':' + m.metric">
          {{names.get(m.file_id)}} · {{m.date || '日期未知'}} · {{m.name}} {{m.value}} {{m.unit}} · {{m.reason}}
        </p>
      </template>
    </div>
  </details>
</template>
<script setup>
import {computed, ref} from 'vue'
import {api} from '../api.js'
import {compareReports} from '../state/reportComparison.js'

const props = defineProps({files:{type:Array,required:true}})
const names = computed(() => new Map(props.files.map(f => [f.file_id, f.name])))
const result = ref({series:[], separate:[]})
const notice = ref('')
const missing = ref([])
let generation = 0
async function toggle(event) {
  const current = ++generation
  result.value = {series:[], separate:[]}
  missing.value = []
  if (!event.target.open) return
  notice.value = '正在核对报告…'
  try {
    const {metrics} = await api.records()
    if (current !== generation) return
    const ids = [...names.value.keys()]
    result.value = compareReports(metrics, ids)
    missing.value = ids.filter(id => !metrics.some(m => m.file_id === id))
    notice.value = ''
  } catch {
    if (current === generation) notice.value = '暂时无法核对，请收起后重新打开。'
  }
}
</script>
<style scoped>
details {font-size: .9rem; margin: 6px auto; max-width: 760px}
summary {cursor: pointer}
.comparison {max-height: 24vh; overflow: auto; overflow-wrap: anywhere; padding: 8px; line-height: 1.6}
</style>
