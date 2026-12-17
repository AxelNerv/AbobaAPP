<template>
  <img v-if="season === 'halloween'" src="@/assets/halloween-ghost.svg" class="seasonal-ghost" alt="" aria-hidden="true" />
  <img v-else-if="season === 'winter'" src="@/assets/winter-snowman.svg" class="seasonal-ghost winter-snowman" alt="" aria-hidden="true" />
</template>
<script setup>
import { useThemeStore } from '@/store/theme'
import { computed } from 'vue'
const props = defineProps({ preview: { type: String, default: '' } })
const theme = useThemeStore()
const season = computed(() => props.preview || theme.theme)
</script>
<style scoped>
.seasonal-ghost { width: 54px; height: 60px; pointer-events: none; opacity: .74; animation: ghost-drift 7s ease-in-out infinite; }
.winter-snowman { animation: none; opacity: .94; }
@keyframes ghost-drift { 50% { transform: translateY(-4px) rotate(3deg); } }
@media (prefers-reduced-motion: reduce) { .seasonal-ghost { animation: none; } }
</style>
