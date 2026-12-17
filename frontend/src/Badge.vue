<script setup lang="ts">
defineProps<{ value: string; label: string }>()
</script>

<template><span class="badge" :data-value="value">{{ label }}</span></template>
