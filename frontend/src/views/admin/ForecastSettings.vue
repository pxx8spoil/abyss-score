<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>规则配置</h2>
          <div class="sub">
            修改后保存即可用于下一次推断；已有历史推断记录不会变化。
            <span v-if="settings.updated_at">最近更新：{{ formatTime(settings.updated_at) }}（{{ settings.updated_by || '—' }}）</span>
          </div>
        </div>
        <div class="actions">
          <AutoSaveStatus
            :status="auto.status.value"
            :error="auto.error.value"
            :saved-at="auto.savedAt.value"
            @retry="auto.flush()"
          />
          <el-button :loading="loading" @click="load">重新加载</el-button>
          <el-button @click="fillDefaults">填入默认值</el-button>
          <el-button type="primary" :loading="saving" @click="save">保存配置</el-button>
        </div>
      </div>

      <h3>资源预算</h3>
      <el-form label-width="180px" class="form">
        <el-form-item v-for="f in groups.budget" :key="f.key">
          <template #label>
            <span>{{ f.label }}</span>
          </template>
          <div class="control">
            <el-input-number v-model="form[f.key]" :min="f.min" :max="f.max" :step="f.step || 1" :precision="f.precision" />
            <span class="tip">{{ f.tip }}（默认 {{ defaults[f.key] }}）</span>
          </div>
        </el-form-item>
      </el-form>

      <h3>时间模型</h3>
      <el-form label-width="180px" class="form">
        <el-form-item v-for="f in groups.time" :key="f.key">
          <template #label>{{ f.label }}</template>
          <div class="control">
            <el-input-number v-model="form[f.key]" :min="f.min" :max="f.max" :step="f.step || 1" :precision="f.precision" />
            <span class="tip">{{ f.tip }}（默认 {{ defaults[f.key] }}）</span>
          </div>
        </el-form-item>
      </el-form>

      <h3>推断口径</h3>
      <el-form label-width="180px" class="form">
        <el-form-item label="最高层上限">
          <el-radio-group v-model="form.max_forecast_layer" @change="auto.flush()">
            <el-radio v-for="l in maxLayerOptions" :key="l" :value="l">{{ l }}</el-radio>
          </el-radio-group>
          <span class="tip">本周最多规划到该层（默认 {{ defaults.max_forecast_layer }}）</span>
        </el-form-item>
        <el-form-item label="高消耗模式">
          <el-select v-model="form.high_cost_mode" style="width: 220px" @change="auto.flush()">
            <el-option label="prefer_talisman（优先补符保持 1 次）" value="prefer_talisman" />
            <el-option label="prefer_attempts（优先改次数）" value="prefer_attempts" />
          </el-select>
          <span class="tip">高消耗层默认策略（默认 {{ defaults.high_cost_mode }}）</span>
        </el-form-item>
        <el-form-item label="每赛季排除前 N 轮">
          <el-input-number v-model="form.exclude_first_n_rounds" :min="0" :max="50" />
          <span class="tip">这些轮次不参与参考样本（默认 {{ defaults.exclude_first_n_rounds }}）</span>
        </el-form-item>
      </el-form>

      <h3>属性 top2 折算 top1</h3>
      <el-form label-width="180px" class="form">
        <el-form-item label="3 个及以上 top2 折算 top1">
          <el-switch v-model="form.top2_three_to_top1" @change="auto.flush()" />
          <span class="tip">现有规则，默认开启</span>
        </el-form-item>
        <el-form-item label="2 个及以上 top2 折算 top1">
          <el-switch v-model="form.top2_two_to_top1" @change="auto.flush()" />
          <span class="tip">开启后 2 个 top2 即按 top1 处理（默认关闭）</span>
        </el-form-item>
        <el-form-item label="1 个 top2 折算 top1">
          <el-switch v-model="form.top2_one_to_top1" @change="auto.flush()" />
          <span class="tip">开启后任意 top2 即按 top1 处理（默认关闭）</span>
        </el-form-item>
      </el-form>

      <h3>锁定期</h3>
      <el-alert
        :type="lockStatusTitle === '锁定中' ? 'warning' : 'success'"
        :closable="false"
        show-icon
        class="lock-summary"
        :title="lockStatusTitle"
      >
        <div>{{ lockWindowText }}</div>
        <div>{{ lockStatusText }}</div>
      </el-alert>
      <el-form label-width="180px" class="form">
        <el-form-item label="启用锁定期">
          <el-switch v-model="form.lock_enabled" active-text="开启" inactive-text="关闭" @change="auto.flush()" />
          <span class="tip">保存后立即生效；关闭后任何时间都可以重新推断</span>
        </el-form-item>
        <el-form-item label="锁定开始 - 星期">
          <el-select v-model="form.lock_weekday" style="width: 160px" :disabled="!form.lock_enabled" @change="auto.flush()">
            <el-option v-for="(w, i) in weekdays" :key="i" :label="w" :value="i" />
          </el-select>
          <span class="tip">默认周五（0=周一）</span>
        </el-form-item>
        <el-form-item label="锁定开始 - 时间">
          <el-input-number v-model="form.lock_hour" :min="0" :max="23" :disabled="!form.lock_enabled" /> : 
          <el-input-number v-model="form.lock_minute" :min="0" :max="59" :disabled="!form.lock_enabled" />
          <span class="tip">默认 21:00</span>
        </el-form-item>
        <el-form-item label="锁定结束 - 星期">
          <el-select v-model="form.lock_end_weekday" style="width: 160px" :disabled="!form.lock_enabled" @change="auto.flush()">
            <el-option v-for="(w, i) in weekdays" :key="i" :label="w" :value="i" />
          </el-select>
          <span class="tip">默认周日（0=周一）</span>
        </el-form-item>
        <el-form-item label="锁定结束 - 时间">
          <el-input-number v-model="form.lock_end_hour" :min="0" :max="23" :disabled="!form.lock_enabled" /> : 
          <el-input-number v-model="form.lock_end_minute" :min="0" :max="59" :disabled="!form.lock_enabled" />
          <span class="tip">默认 05:00；到点自动解锁，可以正常推断</span>
        </el-form-item>
      </el-form>

      <h3>模型解释扩展（预留）</h3>
      <el-form label-width="180px" class="form">
        <el-form-item label="启用大模型解释">
          <el-switch v-model="form.llm_enabled" @change="auto.flush()" />
          <span class="tip">默认关闭；当前只有规则解释器，不会调用外部模型</span>
        </el-form-item>
      </el-form>

      <h3>最近操作日志</h3>
      <el-table :data="logs" border size="small" max-height="320">
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatTime(row.changed_at) }}</template>
        </el-table-column>
        <el-table-column label="操作人" prop="changed_by" width="110" />
        <el-table-column label="变更">
          <template #default="{ row }">
            <span v-for="(item, idx) in changeLines(row.changes)" :key="idx">
              {{ item }}<br v-if="idx < changeLines(row.changes).length - 1" />
            </span>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!logs.length" class="empty-tip">暂无变更记录。</div>
    </el-card>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { apiForecastSettings, apiUpdateForecastSettings } from '../../api'
import { useIdentityStore } from '../../stores/identity'
import AutoSaveStatus from '../../components/AutoSaveStatus.vue'
import { useAutoSave } from '../../composables/useAutoSave'

const identity = useIdentityStore()
const loading = ref(false)
const saving = ref(false)
const settings = ref({})
const defaults = ref({})
const logs = ref([])
const lockStatus = ref(null)
const form = reactive({})

const fields = {
  budget: [
    { key: 'weekly_talisman_budget', label: '整周符预算', min: 1, max: 100000, tip: '全周共享符数硬上限 N' },
    { key: 'talismans_per_person', label: '每人每周符数上限', min: 1, max: 10, tip: '每人每周最多投放的符数' },
    { key: 'max_failures', label: '失败次数上限', min: 0, max: 100, step: 0.5, precision: 1, tip: '1.5 次记 0.5 次失败，2 次记 1 次' },
    { key: 'target_deaths', label: '目标失败次数', min: 0, max: 100, step: 0.5, precision: 1, tip: '尽量贴近该次数、留出余量；不能超过失败上限' },
  ],
  time: [
    { key: 'max_total_minutes', label: '总时长上限（分钟）', min: 1, max: 1440, step: 1, precision: 1, tip: '整周总耗时硬约束' },
    { key: 'reserve_last_attempt_time', label: '最后进场预留（分钟）', min: 0, max: 1440, step: 0.5, precision: 1, tip: '累计耗时 + 预留时间不得超过总时长上限，默认沿用 1 次耗时' },
    { key: 'low_layer_start', label: '低层区间起点', min: 1, max: 100, tip: '从该层开始计入低层固定耗时' },
    { key: 'low_layer_minutes', label: '普通单层耗时（分钟）', min: 0, max: 60, step: 0.5, precision: 1, tip: '低层及高层起点以下的单次耗时' },
    { key: 'high_layer_start', label: '高层起点（层）', min: 56, max: 75, tip: '只有超过该层才按高层单次耗时；默认 60，56–60 层仍按普通单层耗时' },
    { key: 'deep_layer_minutes', label: '高层单次耗时（分钟）', min: 0, max: 120, step: 0.5, precision: 1, tip: '超过高层起点后 1 次方案的耗时，默认 2.5' },
    { key: 'multi_attempt_minutes', label: '1.5/2 次耗时（分钟）', min: 0, max: 240, step: 0.5, precision: 1, tip: '1.5 次与 2 次共用该耗时' },
  ],
}
const groups = fields
const maxLayerOptions = [74, 75]
const weekdays = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

const lockWindowText = computed(() => {
  const format = (day, hour, minute) =>
    `${weekdays[Number(day)] || '—'} ${String(hour ?? 0).padStart(2, '0')}:${String(minute ?? 0).padStart(2, '0')}`
  return `锁定区间：${format(form.lock_weekday, form.lock_hour, form.lock_minute)} 至 ${format(form.lock_end_weekday, form.lock_end_hour, form.lock_end_minute)}`
})

const lockStatusTitle = computed(() => {
  if (!form.lock_enabled) return '可推断'
  return lockStatus.value?.locked ? '锁定中' : '可推断'
})

const lockStatusText = computed(() => {
  if (!form.lock_enabled) return '当前状态：可推断（锁定期已关闭）'
  if (lockStatus.value?.locked) {
    return `当前状态：锁定中（将于${formatUnlock(lockStatus.value.unlock_at)}自动解锁）`
  }
  return '当前状态：可推断'
})

function formatUnlock(v) {
  if (!v) return '周日 05:00'
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return '周日 05:00'
  const day = weekdays[(d.getDay() + 6) % 7]
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${day} ${hh}:${mm}`
}

const LABELS = {
  weekly_talisman_budget: '整周符预算',
  talismans_per_person: '每人每周符数上限',
  max_failures: '失败次数上限',
  target_deaths: '目标失败次数',
  max_total_minutes: '总时长上限',
  reserve_last_attempt_time: '最后进场预留时间',
  low_layer_start: '低层区间起点',
  low_layer_minutes: '普通单层耗时',
  high_layer_start: '高层起点',
  deep_layer_minutes: '高层单次耗时',
  multi_attempt_minutes: '1.5/2 次耗时',
  max_forecast_layer: '最高层上限',
  high_cost_mode: '高消耗模式',
  exclude_first_n_rounds: '每赛季排除前 N 轮',
  top2_three_to_top1: '3×top2 折算 top1',
  top2_two_to_top1: '2×top2 折算 top1',
  top2_one_to_top1: '1×top2 折算 top1',
  lock_enabled: '启用锁定期',
  lock_weekday: '锁定星期',
  lock_hour: '锁定小时',
  lock_minute: '锁定分钟',
  lock_end_weekday: '解锁星期',
  lock_end_hour: '解锁小时',
  lock_end_minute: '解锁分钟',
  llm_enabled: '启用大模型解释',
}

const hydrating = ref(false)

function applyMeta(payload) {
  settings.value = payload.settings || {}
  defaults.value = payload.defaults || {}
  logs.value = payload.logs || []
  lockStatus.value = payload.lock_status || null
}

function applySettings(payload) {
  applyMeta(payload)
  hydrating.value = true
  Object.keys(defaults.value).forEach((key) => {
    form[key] = settings.value[key]
  })
  nextTick(() => {
    hydrating.value = false
  })
}

function lockWindowInvalid() {
  const startKey = Number(form.lock_weekday) * 10000 + Number(form.lock_hour) * 100 + Number(form.lock_minute)
  const endKey = Number(form.lock_end_weekday) * 10000 + Number(form.lock_end_hour) * 100 + Number(form.lock_end_minute)
  return endKey <= startKey
}

const auto = useAutoSave(async () => {
  if (lockWindowInvalid()) {
    throw new Error('锁定期结束时间必须晚于开始时间（同一周内）')
  }
  const payload = { ...form, updated_by: identity.label || 'admin' }
  applyMeta(await apiUpdateForecastSettings(payload))
}, { delay: 600, snapshot: () => JSON.stringify(form) })

watch(form, () => {
  if (hydrating.value) return
  auto.schedule()
}, { deep: true })

async function load() {
  loading.value = true
  try {
    applySettings(await apiForecastSettings())
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

function fillDefaults() {
  Object.keys(defaults.value).forEach((key) => {
    form[key] = defaults.value[key]
  })
  ElMessage.info('已填入默认值，将自动保存')
}

async function save() {
  if (lockWindowInvalid()) {
    ElMessage.error('锁定期结束时间必须晚于开始时间（同一周内）')
    return
  }
  saving.value = true
  try {
    await auto.flush()
    if (auto.status.value === 'error') {
      ElMessage.error(auto.error.value)
    } else {
      ElMessage.success('配置已保存，下次推断生效')
    }
  } finally {
    saving.value = false
  }
}

function changeLines(changes) {
  return Object.entries(changes || {}).map(([key, v]) => `${LABELS[key] || key}: ${v.before} → ${v.after}`)
}

function formatTime(v) {
  if (!v) return '—'
  return String(v).replace('T', ' ').slice(0, 19)
}

onMounted(load)
onBeforeUnmount(() => auto.reset())
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { margin: 0; }
.sub { color: #909399; font-size: 13px; margin-top: 6px; line-height: 1.7; }
h3 { margin: 20px 0 10px; font-size: 15px; }
.form { max-width: 760px; }
.control { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.tip { color: #909399; font-size: 12px; }
.lock-summary { max-width: 760px; margin-bottom: 12px; }
.empty-tip { color: #909399; font-size: 13px; padding: 8px 0; }
</style>
