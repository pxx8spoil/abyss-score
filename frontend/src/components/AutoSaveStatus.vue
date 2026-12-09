<template>
  <span class="auto-save-status">
    <el-tag v-if="status === 'saving'" type="info" size="small">保存中…</el-tag>
    <el-tag v-else-if="status === 'saved'" type="success" size="small">已保存 {{ savedTime }}</el-tag>
    <el-tag
      v-else-if="status === 'error'"
      type="danger"
      size="small"
      class="retry"
      @click="$emit('retry')"
    >
      保存失败：{{ error }}（点击重试）
    </el-tag>
    <span v-else class="tip">自动保存已开启</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  status: { type: String, default: 'idle' },
  error: { type: String, default: '' },
  savedAt: { type: Date, default: null },
})
defineEmits(['retry'])

const savedTime = computed(() => {
  const d = props.savedAt
  if (!d) return ''
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
})
</script>

<style scoped>
.auto-save-status { display: inline-flex; align-items: center; }
.auto-save-status .tip { color: #909399; font-size: 12px; }
.retry { cursor: pointer; }
</style>
