<template>
  <details @toggle="event => event.target.open && load()">
    <summary>主题页与出处</summary>
    <p v-if="error">{{ error }}</p>
    <p v-else-if="!pages.length">没有可见主题页</p>
    <section v-for="page in pages" :key="page.id">
      <strong>{{page.topic}} · {{page.state === 'published' ? '已发布' : '待审核'}}</strong>
      <div v-for="claim in page.claims" :key="claim.id" class="compare">
        <p>摘录 {{claim.quote}}</p><p>原文 {{claim.original}}</p>
      </div>
      <button v-if="review && page.state==='pending_review'" @click="load(page)">已核对原文和适用条件，发布</button>
    </section>
  </details>
</template>
<script setup>
import { ref } from "vue";
import { api } from "../api.js";
const props = defineProps({source:String,review:Boolean});
const pages = ref([]), error = ref("");
async function load(page) {
  error.value = "";
  try {
    if (page) await api.publishWiki(props.source,page);
    pages.value = await api.wiki(props.source,props.review);
  } catch(e) { pages.value=[]; error.value=e.message; }
}
</script>
<style scoped>.compare{display:grid;grid-template-columns:1fr 1fr;gap:1em;overflow-wrap:anywhere}</style>
