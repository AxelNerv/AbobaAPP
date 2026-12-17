<template>
  <svg
    :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    :stroke-width="strokeWidth" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
  >
    <!-- A roof with a snow cap, a bundled viewer and a gift for the random pick. -->
    <path v-if="name === 'home'" d="m2 12 8.6-8a2 2 0 0 1 2.8 0l8.6 8-2 2-8-7-8 7Zm3 1v8h14v-8M10 21v-5h4v5M16 6V3h3v6" />
    <g v-else-if="name === 'user'">
      <circle cx="12" cy="3" r="1.5" />
      <path d="M6.5 9c0-6.5 11-6.5 11 0M5 9h14v3H5zM8 12a4 4 0 0 0 8 0M4 22c1-6 15-6 16 0M15 18v4" />
    </g>
    <path v-else-if="name === 'random'" d="M3 8h18v4H3zM5 12v9h14v-9M12 8v13M12 8C1 8 6-4 12 8c6-12 11 0 0 0Z" />
    <g v-else-if="name === 'fingerprint'">
      <path d="M9 5V3h6v2M12 2V1" />
      <circle cx="12" cy="14" r="8" />
      <path d="M10 10.5 9 17.5m6-7-1 7M8 13h8m-8 2.5h8" stroke-width="1.35" />
    </g>
    <g v-else-if="name === 'search'">
      <circle cx="10" cy="10" r="7" />
      <path d="m15 15 6 6M10 6v8M6.5 8l7 4m0-4-7 4" />
    </g>
    <g v-else-if="name === 'settings'">
      <circle cx="12" cy="12" r="3" />
      <path v-for="i in 6" :key="i" :transform="`rotate(${i * 60} 12 12)`" d="M12 2v7M9.5 4 12 6.5 14.5 4" />
    </g>
    <g v-else-if="name === 'bell' || name === 'bellOff'">
      <path d="M12 6c-5 0-6 4-6 7l-2 4h16l-2-4c0-3-1-7-6-7ZM10 20q2 3 4 0M12 6c-8 0-4-9 0-1 4-8 8 1 0 1Z" />
      <path v-if="name === 'bellOff'" d="M2 2l20 20" />
    </g>
    <g v-else-if="name === 'heart'">
      <path d="M12 21 4 13C-2 6 7 0 12 7c5-7 14-1 8 6Z" :fill="filled ? 'currentColor' : 'none'" />
      <path v-if="!filled" d="M12 10v6m-2.7-4.5 5.4 3m0-3-5.4 3" stroke-width="1.3" />
    </g>
    <g v-else-if="name === 'movie' || name === 'series'">
      <rect x="3" y="6" width="18" height="14" rx="3" />
      <path d="M4 8q2-3 5-1t6 0q3-2 5 1M10 11l5 2.5-5 2.5Z" />
      <path v-if="name === 'series'" d="M7 3h10" />
    </g>
  </svg>
</template>

<script setup>
defineProps({ name: String, size: [Number, String], strokeWidth: [Number, String], filled: Boolean })
</script>
