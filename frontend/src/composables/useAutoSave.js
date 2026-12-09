import { ref } from 'vue'

/**
 * 配置页自动保存：防抖调度 + 保存状态 + 失败保留草稿。
 * saveFn 抛错时状态变 error，本地表单不会被回滚，重试即再次执行 saveFn。
 */
export function useAutoSave(saveFn, { delay = 600, snapshot = null } = {}) {
  const status = ref('idle') // idle | saving | saved | error
  const error = ref('')
  const savedAt = ref(null)
  let timer = null
  let pending = false
  let lastSnapshot = null

  async function run() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    const snap = snapshot ? snapshot() : null
    if (snap !== null && snap === lastSnapshot && status.value !== 'error') {
      return
    }
    if (status.value === 'saving') {
      pending = true
      return
    }
    status.value = 'saving'
    error.value = ''
    try {
      await saveFn()
      lastSnapshot = snap
      status.value = 'saved'
      savedAt.value = new Date()
    } catch (e) {
      status.value = 'error'
      error.value = e?.message || String(e)
    } finally {
      if (pending) {
        pending = false
        run()
      }
    }
  }

  function schedule(ms = delay) {
    if (timer) clearTimeout(timer)
    timer = setTimeout(run, ms)
  }

  function flush() {
    return run()
  }

  function reset() {
    if (timer) clearTimeout(timer)
    timer = null
    pending = false
    lastSnapshot = null
    status.value = 'idle'
    error.value = ''
  }

  return { status, error, savedAt, schedule, flush, reset }
}
