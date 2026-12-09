<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>逐层方案</h2>
          <div class="sub" v-if="round">
            {{ round.season_code }} · {{ round.week_key }} · {{ round.round_date }}
            <span v-if="lastRun"> · 上次运行：{{ lastRun }}</span>
          </div>
        </div>
      </div>

      <el-alert
        v-if="locked"
        type="warning"
        :closable="false"
        show-icon
        class="lock-tip"
        :title="lockMessage"
      >
        <div v-if="lock">锁定区间：{{ formatTime(lock.lock_at) }} ~ {{ formatTime(lock.unlock_at) }}，到点自动解锁</div>
      </el-alert>

      <el-alert
        v-if="recomputed"
        type="info"
        :closable="false"
        show-icon
        class="lock-tip"
        :title="recomputedNote"
      >
        <div>
          该记录缺少当日配置快照，以下逐层方案按当前规则临时计算，未写入新记录<span v-if="sourceRecordId">（原记录 #{{ sourceRecordId }}）</span>。
        </div>
      </el-alert>

      <el-row :gutter="12" class="budget-row">
        <el-col v-for="b in budgetCards" :key="b.label" :xs="24" :sm="8">
          <div class="budget">
            <div class="label">{{ b.label }}</div>
            <div class="value">{{ b.value }}</div>
            <el-progress :percentage="b.percent" :show-text="false" :status="b.percent >= 100 ? 'exception' : undefined" />
            <div class="hint">{{ b.hint }}</div>
          </div>
        </el-col>
      </el-row>

      <el-table
        :data="layers"
        border
        size="small"
        max-height="620"
        :row-class-name="rowClass"
      >
        <el-table-column label="层号" prop="layer" width="66" align="center" fixed />
        <el-table-column label="Boss" min-width="160">
          <template #default="{ row }">
            <div>{{ row.boss_name || '—' }}</div>
            <div class="boss-meta">
              <el-tag v-if="row.boss_match_type" size="small" effect="plain">{{ matchTypeLabel(row.boss_match_type) }}</el-tag>
              <el-tag v-if="row.high_cost" type="warning" size="small" style="margin-left: 4px">高消耗</el-tag>
              <el-tag v-if="row.unknown_boss" type="info" size="small" style="margin-left: 4px">未识别</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-for="a in attempts" :key="a" :label="`${a} 次`" width="150" align="center">
          <template #default="{ row }">
            <template v-if="option(row, a)">
              <div>补 {{ option(row, a).talismans === null ? '—' : option(row, a).talismans }} 符</div>
              <div class="opt-meta">{{ option(row, a).time_minutes }} 分 / 额外失败 {{ option(row, a).failure_cost }}</div>
              <el-tag v-if="!option(row, a).feasible" type="info" size="small">不可行</el-tag>
            </template>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <el-table-column label="推荐打法" width="120" align="center">
          <template #default="{ row }">
            <template v-if="row.recommended">
              <div>{{ row.recommended.attempts }} 次</div>
              <div class="opt-meta">补 {{ row.recommended.talismans }} 符 / {{ row.recommended.time_minutes }} 分</div>
              <div v-if="row.deaths_used !== null && row.deaths_used !== undefined" class="opt-meta">
                累计失败 {{ row.deaths_used }} / {{ row.deaths_target }} 次
              </div>
            </template>
            <span v-else class="muted">未纳入</span>
          </template>
        </el-table-column>
        <el-table-column label="推荐理由" min-width="240" prop="reason" show-overflow-tooltip />
        <el-table-column label="预算/时间回退" width="120" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.fallback" :type="row.fallback.type === 'time' ? 'warning' : 'danger'" size="small">
              {{ row.fallback.label }}
            </el-tag>
            <span v-else class="muted">无</span>
          </template>
        </el-table-column>
        <el-table-column label="置信度" width="84" align="center">
          <template #default="{ row }">
            <el-tag :type="confidenceType(row.confidence)" size="small">{{ confidenceLabel(row.confidence) }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!layers.length && !loading" class="empty-tip">暂无逐层方案，请先在「本周推断」里运行推断。</div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { apiForecastLayers } from '../../api'
import { useSeasonStore } from '../../stores/season'

const season = useSeasonStore()
const loading = ref(false)
const data = ref(null)
const attempts = [1.0, 1.5, 2.0]

const roundId = computed(() => season.currentRoundId)
const round = computed(() => data.value?.round || null)
const layers = computed(() => data.value?.layers || [])
const budget = computed(() => data.value?.budget || {})
const lastRun = computed(() => formatTime(data.value?.last_run_at))
const locked = computed(() => !!data.value?.locked)
const lock = computed(() => data.value?.lock || null)
const lockMessage = computed(() => lock.value?.message || '本周已结束，等待真实数据比对')
const recomputed = computed(() => !!data.value?.recomputed)
const recomputedNote = computed(() => data.value?.recomputed_note || '按当前规则重算，非当日快照')
const sourceRecordId = computed(() => data.value?.source_record_id || null)

const budgetCards = computed(() => {
  const b = budget.value
  const pct = (used, max) => {
    if (!max) return 0
    return Math.min(100, Math.round((Number(used || 0) / Number(max)) * 100))
  }
  return [
    {
      label: '整周符数',
      value: `${fmt(b.talismans_used)} / ${fmt(b.total_talismans)}`,
      percent: pct(b.talismans_used, b.total_talismans),
      hint: `余 ${fmt(b.talismans_remaining)} 张 · 每人上限 ${fmt(b.talismans_per_person)} 张`,
    },
    {
      label: '失败次数',
      value: `${fmt(b.deaths_used ?? b.failures_used)} / ${fmt(b.max_failures)}`,
      percent: pct(b.deaths_used ?? b.failures_used, b.max_failures),
      hint: `目标 ${fmt(b.deaths_target)} 次 · 差距 ${fmt(b.deaths_gap)} · 余 ${fmt(b.failures_remaining)} 次`,
    },
    {
      label: '总时长',
      value: `${fmt(b.time_used)} / ${fmt(b.max_total_minutes)} 分`,
      percent: pct(b.time_used, b.max_total_minutes),
      hint: `余 ${fmt(b.time_remaining)} 分 · 最后进场预留 ${fmt(b.reserve_last_attempt_time)} 分 · 低层固定 ${fmt(b.base_low_layer_minutes)} 分`,
    },
  ]
})

function option(row, a) {
  return (row.options || []).find((o) => Number(o.attempts) === Number(a)) || null
}

function rowClass({ row }) {
  if (!row.recommended) return 'row-unreachable'
  if (row.high_cost) return 'row-high'
  return ''
}

function matchTypeLabel(t) {
  return {
    season: '赛季名单',
    exact: '精确匹配',
    alias: '别名匹配',
    fuzzy: '模糊匹配',
    high_cost: '高消耗',
    unknown: '未识别',
  }[t] || t
}

function fmt(v) {
  if (v === null || v === undefined || v === '') return '—'
  return v
}

function formatTime(v) {
  if (!v) return ''
  return String(v).replace('T', ' ').slice(0, 19)
}

function confidenceLabel(v) {
  return { high: '高', medium: '中', low: '低' }[v] || '—'
}

function confidenceType(v) {
  return { high: 'success', medium: 'warning', low: 'info' }[v] || 'info'
}

async function load() {
  loading.value = true
  try {
    // roundId 未就绪时交给后端取当前赛季最近一轮
    data.value = await apiForecastLayers(roundId.value || undefined)
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

watch(roundId, load, { immediate: true })
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { margin: 0; }
.sub { color: #909399; font-size: 13px; margin-top: 6px; }
.lock-tip { margin-top: 12px; }
.budget-row { margin: 14px 0 4px; }
.budget { background: #f5f7fa; border-radius: 6px; padding: 12px; margin-bottom: 12px; }
.budget .label { color: #909399; font-size: 13px; }
.budget .value { font-size: 20px; font-weight: 600; margin: 4px 0 8px; }
.budget .hint { color: #909399; font-size: 12px; margin-top: 6px; }
.boss-meta { margin-top: 4px; }
.opt-meta { color: #909399; font-size: 12px; }
.muted { color: #c0c4cc; font-size: 12px; }
.empty-tip { color: #909399; font-size: 13px; padding: 8px 0; }
:deep(.row-unreachable) { color: #b1b3b8; }
:deep(.row-high) { background: #fdf6ec; }
h3 { margin: 16px 0 8px; font-size: 15px; }
</style>
