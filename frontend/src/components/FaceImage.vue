<template>
    <div class="fi-wrap">
      <img :src="src" @load="onLoad" />
      <div v-for="(f, i) in faces" :key="i" class="fi-box"
           :class="{ sel: i === selected, low: (f.quality?.score ?? 1) < 0.2 }"
           :style="boxStyle(f)" @click="$emit('update:selected', i)">
        <span class="fi-tag">#{{ i }} · D{{ (f.quality?.det_score ?? 0).toFixed(2) }} · Q{{ (f.quality?.score ?? 0).toFixed(2) }}</span>
      </div>
    </div>
  </template>
  <script setup>
  import { ref } from 'vue'
  defineProps({ src: String, faces: { type: Array, default: () => [] }, selected: { type: Number, default: 0 } })
  defineEmits(['update:selected'])
  const dims = ref({ w: 1, h: 1 })
  function onLoad(e) { dims.value = { w: e.target.naturalWidth, h: e.target.naturalHeight } }
  function boxStyle(f) {
    const [x1, y1, x2, y2] = f.bbox, { w, h } = dims.value
    return { left: (x1 / w * 100) + '%', top: (y1 / h * 100) + '%',
             width: ((x2 - x1) / w * 100) + '%', height: ((y2 - y1) / h * 100) + '%' }
  }
  </script>
  