<template><button type="button" class="skill-chip" :aria-label="'移除'+label" @click="$emit('remove')">{{ label }} ×</button></template>
<script setup>
defineProps({label:String})
defineEmits(['remove'])
</script>
