<template><HealthPlan facts :enabled="enabled"/></template>
<script setup>
import HealthPlan from './HealthPlan.vue'
defineProps({enabled:Boolean})
</script>
