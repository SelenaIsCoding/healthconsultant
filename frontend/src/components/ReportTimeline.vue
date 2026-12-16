<template>
  <button @click="open">健康档案</button>
  <dialog ref="panel">
    <button @click="panel.close()">关闭</button>
    <p>仅授权后，所选报告中支持的指标、值、单位和页码可发送给云端模型。不会发送 OCR 全文。已保存的对话可能保留此前授权内容。</p>
    <button @click="update(() => api.cloud(!data.cloud))">{{data.cloud?'关闭':'允许'}}云端处理</button>
    <p role="alert">{{error}}</p>
    <p v-if="!data.metrics.length">暂无已确认的报告指标</p>
    <p v-for="m in data.metrics" :key="m.file_id + ':' + m.metric">
      {{m.date || '日期未知'}} · {{m.name}} {{m.value}} {{m.unit}} · 第 {{m.source.page}} 页 · 修订 {{m.revision}}
      <small v-if="!m.comparable">不可直接比较</small>
      <button @click="correct(m)">更正</button>
    </p>
  </dialog>
</template>
<script setup>
import { ref } from "vue";
import { api } from "../api.js";
const panel=ref(), data=ref({metrics:[]}),error=ref("");
async function update(action) {
  try {error.value=""; if(action) await action(); data.value=await api.records();}
  catch(e){error.value=e.message;}
}
function open(){panel.value.showModal();update();}
function correct(m){
  const value=prompt("更正会清除从首次使用此报告起的后续对话内容。请输入核对后的数值（含比较符）",m.value);
  if(value && value!==m.value) update(async()=>{await api.correct(m,value);location.reload();});
}
</script>
<style scoped>dialog{max-width:min(520px,90vw);padding:24px;border:0;border-radius:16px}p{margin:16px 0}</style>
