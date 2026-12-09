<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>本周推断</h2>
          <div class="sub" v-if="round">
            {{ round.season_code }} · {{ round.week_key }} · {{ round.round_date }}
            <el-tag :type="round.is_current_week ? 'success' : 'danger'" size="small" style="margin-left: 6px">
              {{ round.is_current_week ? '本周' : '非本周' }}
            </el-tag>
            <span v-if="!round.is_current_week && round.expected_date" class="warn-text">
              · 本周应为 {{ round.expected_date }}
            </span>
            <span v-if="lastRun"> · 上次运行：{{ lastRun }}</span>
          </div>
        </div>
      </div>

      <div class="attr-bar">
        <span class="attr-label">本周属性</span>
        <el-input
          v-model="attributeInput"
          placeholder="例如：雷+水+风"
          clearable
          style="max-width: 320px"
          @input="schedulePreview"
        />
        <el-checkbox v-model="saveAttribute" :disabled="roundEnded">同时更新本周属性</el-checkbox>
        <span v-if="roundEnded" class="tip">该轮已结束，属性只读</span>
        <el-button
          type="primary"
          :loading="running"
          :disabled="locked || previewOverflow || !attributeInput.trim()"
          @click="runForecast"
        >推断</el-button>
        <span v-if="!attributeInput.trim()" class="tip">请先填写本周属性</span>
        <span v-if="locked && lock" class="tip">锁定至 {{ formatTime(lock.unlock_at) }} 解锁</span>
      </div>
      <div v-if="preview" class="attr-preview">
        <template v-if="preview.recognized">
          <el-tag size="small" :type="['SS+', 'SS', 'S'].includes(preview.level) ? 'danger' : 'success'">{{ preview.canonical }}</el-tag>
          <span class="tip">
            等级 {{ preview.level_label || preview.level }} · 分值 {{ preview.score ?? '—' }}
            <template v-if="preview.level_scheme === 'legacy'"> · 旧方案（三档）</template>
          </span>
          <span v-if="preview.folded" class="tip">· 已触发折算：{{ preview.note }}</span>
          <span v-if="preview.level_scheme === 'legacy' && preview.level_scored" class="tip">
            · 分值制 {{ preview.level_scored }}（{{ preview.scored_score ?? '—' }} 分）
          </span>
          <span v-if="!preview.overflow && preview.level_scheme === 'multi_tier' && preview.level !== 'other'" class="tip">
            · 窗口 ±{{ preview.level_window_default }}
            <template v-if="(preview.window_levels || []).length">
              （{{ preview.window_levels.join('、') }}，{{ preview.window_sample_count }} 条）
            </template>
          </span>
          <span v-if="!preview.overflow && preview.will_relax" class="warn-text">
            · 窗口内样本不足，推断时会继续放宽
          </span>
          <span v-if="(preview.unrecognized || []).length" class="warn-text">
            · 未识别：{{ preview.unrecognized.join('、') }}（按 other 处理）
          </span>
        </template>
        <span v-else class="warn-text">
          无法识别，将按 other 处理<span v-if="(preview.unrecognized || []).length">；未识别：{{ preview.unrecognized.join('、') }}</span>
        </span>
        <span v-if="preview.overflow" class="warn-text">{{ preview.overflow_message }}，无法提交</span>
      </div>

      <el-alert
        v-if="attributeMissing"
        type="warning"
        :closable="false"
        show-icon
        class="block"
        title="请先填写本周属性"
        :description="data?.message || '本周轮次属性为空，填写后再点击推断。'"
      />

      <el-alert
        v-if="round && round.is_current_week === false"
        type="error"
        :closable="false"
        show-icon
        class="block"
        :title="`当前定位的不是本周场次（本周应为 ${round.expected_date}）`"
        :description="round.fallback_reason || '数据缺失时已回退到最近一轮，请核对后再操作。'"
      />

      <el-alert
        v-if="roundEnded"
        type="info"
        :closable="false"
        show-icon
        class="block"
        title="该轮已结束，属性只读"
      >
        <div>已有真实战报数据或已过解锁时间，后端会拒绝回写属性。</div>
      </el-alert>

      <el-alert
        v-if="forecastUnrecognized.length"
        type="error"
        :closable="false"
        show-icon
        class="block"
        title="部分属性未识别，将按 other 处理"
        :description="forecastUnrecognized.join('、')"
      />

      <el-alert
        v-if="locked"
        type="warning"
        :closable="false"
        show-icon
        class="block"
        :title="lockMessage"
      >
        <div>本周推断已锁定，查询不受影响；锁定至 {{ formatTime(lock?.unlock_at) }} 自动解锁。</div>
        <div v-if="lock">锁定区间：{{ formatTime(lock.lock_at) }} ~ {{ formatTime(lock.unlock_at) }}</div>
      </el-alert>

      <el-alert
        v-if="recomputed"
        type="info"
        :closable="false"
        show-icon
        class="block"
        :title="recomputedNote"
      >
        <div>
          该记录缺少当日配置快照，以下结果按当前规则临时计算，未写入新记录<span v-if="sourceRecordId">（原记录 #{{ sourceRecordId }}）</span>。
        </div>
      </el-alert>

      <el-alert
        v-if="missing.length"
        type="warning"
        :closable="false"
        show-icon
        title="数据不足，推断结果仅供参考"
        class="block"
      >
        <ul class="missing">
          <li v-for="m in missing" :key="m">{{ m }}</li>
        </ul>
      </el-alert>

      <el-alert
        v-for="w in warnings"
        :key="w"
        :title="w"
        type="info"
        :closable="false"
        show-icon
        class="warn"
      />

      <template v-if="forecast">
        <el-descriptions title="属性解析" :column="4" border size="small" class="block">
          <el-descriptions-item label="原文">{{ forecast.attribute_raw || '—' }}</el-descriptions-item>
          <el-descriptions-item label="规范属性">{{ forecast.attribute }}</el-descriptions-item>
          <el-descriptions-item label="等级">
            <el-tag size="small">{{ forecast.attribute_level }}</el-tag>
            <el-tag size="small" type="info" effect="plain" style="margin-left: 6px">
              {{ forecast.level_scheme === 'legacy' ? '旧方案（三档）' : '分值制' }}
            </el-tag>
            <span v-if="forecast.attribute_score !== undefined && forecast.attribute_score !== null" class="tip">
              · {{ forecast.attribute_score }} 分
            </span>
            <el-tag
              v-if="forecast.level_scheme === 'legacy' && forecast.attribute_level_scored"
              type="info"
              effect="plain"
              size="small"
              style="margin-left: 6px"
            >
              分值制 {{ forecast.attribute_level_scored }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="折算说明">{{ forecast.attribute_note || '—' }}</el-descriptions-item>
          <el-descriptions-item label="强度修正">
            {{ pct(forecast.strength_delta) }}（{{ forecast.delta_source }}）
          </el-descriptions-item>
          <el-descriptions-item label="高消耗模式">{{ forecast.high_cost_mode || '—' }}</el-descriptions-item>
          <el-descriptions-item label="规则版本">{{ forecast.rule_version || '—' }}</el-descriptions-item>
          <el-descriptions-item label="推断记录">
            {{ recomputed ? `临时重算（原记录 #${sourceRecordId}）` : `#${forecast.forecast_id}` }}
          </el-descriptions-item>
        </el-descriptions>

        <el-row :gutter="12" class="metrics">
          <el-col v-for="m in metrics" :key="m.label" :xs="12" :sm="8" :md="6">
            <div class="metric">
              <div class="label">{{ m.label }}</div>
              <div class="value">{{ m.value }}</div>
              <div class="hint">{{ m.hint }}</div>
            </div>
          </el-col>
        </el-row>

        <h3>逐层方案摘要</h3>
        <el-table :data="summaryRows" border size="small" max-height="420">
          <el-table-column label="层号" prop="layer" width="70" align="center" />
          <el-table-column label="Boss" min-width="150">
            <template #default="{ row }">
              <span>{{ row.boss_name || '—' }}</span>
              <el-tag v-if="row.high_cost" type="warning" size="small" style="margin-left: 6px">高消耗</el-tag>
              <el-tag v-if="row.unknown_boss" type="info" size="small" style="margin-left: 6px">未识别</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="推荐打法" width="110" align="center">
            <template #default="{ row }">{{ row.recommended.attempts }} 次</template>
          </el-table-column>
          <el-table-column label="补符数" width="90" align="center">
            <template #default="{ row }">{{ row.recommended.talismans }}</template>
          </el-table-column>
          <el-table-column label="耗时" width="90" align="center">
            <template #default="{ row }">{{ row.recommended.time_minutes }} 分</template>
          </el-table-column>
          <el-table-column label="额外失败" width="90" align="center">
            <template #default="{ row }">{{ row.recommended.failure_cost }} 次</template>
          </el-table-column>
          <el-table-column label="累计失败 / 目标" width="130" align="center">
            <template #default="{ row }">
              <span v-if="row.deaths_used !== null && row.deaths_used !== undefined">
                {{ row.deaths_used }} / {{ row.deaths_target }} 次
              </span>
              <span v-else>—</span>
            </template>
          </el-table-column>
          <el-table-column label="置信度" width="90" align="center">
            <template #default="{ row }">
              <el-tag :type="confidenceType(row.confidence)" size="small">{{ confidenceLabel(row.confidence) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="样本来源" width="160">
            <template #default="{ row }">
              <div>{{ (row.level_used || []).join('、') || '—' }}</div>
              <div class="tip">
                窗口 ±{{ row.level_window ?? 0 }} ·
                样本 {{ row.sample_count ?? 0 }} 条<span v-if="row.same_level_sample_count !== undefined"> / 同级 {{ row.same_level_sample_count }}</span>
              </div>
              <div v-if="forecast && forecast.level_scheme === 'legacy' && forecast.attribute_level_scored" class="tip">
                分值制目标档 {{ forecast.attribute_level_scored }}
              </div>
              <div v-if="row.level_window_extended" class="warn-text">
                额外放宽 {{ row.level_relax_steps }} 档至 ±{{ row.level_window }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="备注" min-width="220" prop="reason" show-overflow-tooltip />
        </el-table>
        <div v-if="!summaryRows.length" class="empty-tip">当前没有可纳入本周方案的可达层。</div>

        <h3>参考样本轮次</h3>
        <el-table :data="forecast.similar_rounds || []" border size="small" max-height="320">
          <el-table-column label="轮次" width="110">
            <template #default="{ row }">#{{ row.round_id }}</template>
          </el-table-column>
          <el-table-column label="周次" prop="week_key" width="120" />
          <el-table-column label="赛季" prop="season_code" width="90" />
          <el-table-column label="层号" prop="layer" width="70" align="center" />
          <el-table-column label="D1(mid)" prop="d1_mid" width="120" />
          <el-table-column label="权重" prop="weight" width="90" />
          <el-table-column label="来源" prop="source" width="110" show-overflow-tooltip />
        </el-table>
        <div v-if="!(forecast.similar_rounds || []).length" class="empty-tip">没有命中参考样本轮次。</div>
      </template>
      <el-empty v-else-if="!loading" description="暂无推断结果" />
    </el-card>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiEnsureCurrentForecastRound,
  apiForecastCurrent,
  apiForecastRun,
  apiPreviewForecastAttribute,
} from '../../api'
import { useSeasonStore } from '../../stores/season'
import { useIdentityStore } from '../../stores/identity'

const season = useSeasonStore()
const identity = useIdentityStore()
const loading = ref(false)
const running = ref(false)
const data = ref(null)
const attributeInput = ref('')
const saveAttribute = ref(false)
const preview = ref(null)
let previewTimer = null

const roundId = computed(() => season.currentRoundId)
const round = computed(() => data.value?.round || null)
const forecast = computed(() => data.value?.forecast || null)
const warnings = computed(() => forecast.value?.warnings || [])
const forecastUnrecognized = computed(() => forecast.value?.attribute_unrecognized || [])
const previewOverflow = computed(() => !!preview.value?.overflow)
const savedAttribute = computed(() => round.value?.element || '')
const attributeDirty = computed(() => attributeInput.value.trim() !== savedAttribute.value.trim())

const lastRun = computed(() => formatTime(forecast.value?.last_run_at))
const locked = computed(() => !!data.value?.locked)
const roundEnded = computed(() => !!round.value?.ended)
const attributeMissing = computed(() => data.value?.reason === 'attribute_missing')
const lock = computed(() => data.value?.lock || null)
const lockMessage = computed(() => lock.value?.message || '本周已结束，等待真实数据比对')
const recomputed = computed(() => !!data.value?.recomputed)
const recomputedNote = computed(() => data.value?.recomputed_note || '按当前规则重算，非当日快照')
const sourceRecordId = computed(() => data.value?.source_record_id || null)

const summaryRows = computed(() =>
  (forecast.value?.plan || []).filter((r) => r.recommended && r.reachable)
)

const missing = computed(() => {
  const f = forecast.value
  if (!f) return []
  const rows = f.plan || []
  const out = []
  if (!f.attribute_recognized) out.push('本周属性为空或无法识别，已按 other 处理，置信度强制降级。')
  if (!rows.some((r) => (r.sample_count || 0) > 0)) {
    out.push('没有可用的历史反推样本：需要 round_layer_info.times>0，且轮次不在每赛季前 N 轮。')
  }
  if (!rows.some((r) => (r.boss_hp || 0) > 0 && (r.talisman_damage || 0) > 0)) {
    out.push('缺少层配置（Boss 血量 / 符伤害），无法计算补符数。')
  }
  if (!f.budget || !f.budget.total_talismans) {
    out.push('缺少有效的整周符预算配置，请到「规则配置」检查。')
  }
  return out
})

const metrics = computed(() => {
  const f = forecast.value
  if (!f) return []
  const p = f.prediction || {}
  const top = p.top_layer || {}
  const tRange = p.total_talismans_range || []
  const timeRange = p.total_time_range || []
  const budget = f.budget || {}
  return [
    {
      label: '预测最高层',
      value: fmt(top.point),
      hint: `区间 ${fmt(top.low)} ~ ${fmt(top.high)}`,
    },
    {
      label: '总符数',
      value: fmt(p.total_talismans),
      hint: `区间 ${tRange.length ? `${tRange[0]} ~ ${tRange[1]}` : '—'} / 预算 ${fmt(budget.total_talismans)}`,
    },
    {
      label: '总耗时',
      value: `${fmt(p.total_time_minutes)} 分`,
      hint: `区间 ${timeRange.length ? `${timeRange[0]} ~ ${timeRange[1]} 分` : '—'} / 上限 ${fmt(budget.max_total_minutes)} 分 · 最后进场预留 ${fmt(budget.reserve_last_attempt_time)} 分`,
    },
    {
      label: '失败次数',
      value: `${fmt(p.deaths_used ?? p.failures_used)} / ${fmt(p.deaths_target)}`,
      hint: `目标 ${fmt(p.deaths_target)} 次 · 差距 ${fmt(p.deaths_gap)} · 上限 ${fmt(budget.max_failures)} 次`,
    },
    {
      label: '置信度',
      value: confidenceLabel(p.confidence),
      hint: `score ${fmt(p.confidence_score)}`,
    },
    {
      label: 'n_eff',
      value: fmt(p.n_eff),
      hint: '有效样本量',
    },
    {
      label: '样本轮次',
      value: fmt(p.matched_rounds),
      hint: `相似样本 ${(f.similar_rounds || []).length} 条`,
    },
    {
      label: '可达层数',
      value: fmt(summaryRows.value.length),
      hint: `最高到第 ${fmt(top.point)} 层`,
    },
  ]
})

let loadSeq = 0

async function load(rid = roundId.value) {
  const seq = ++loadSeq
  loading.value = true
  try {
    const payload = await apiForecastCurrent(rid || undefined)
    if (seq !== loadSeq) return
    data.value = payload
    attributeInput.value = savedAttribute.value
    preview.value = null
    if (attributeInput.value) schedulePreview()
  } catch (e) {
    if (seq === loadSeq) ElMessage.error(e.message)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function init() {
  let ensuredId = roundId.value
  try {
    const ensured = await apiEnsureCurrentForecastRound(identity.label || 'admin')
    if (ensured?.created) ElMessage.info(ensured.message || '已自动开始本周轮次')
    const rid = ensured?.round?.round_id
    if (rid) {
      ensuredId = rid
      if (rid !== roundId.value) {
        season.setRound(rid)
        return // 由 roundId 的 watch 触发加载
      }
    }
  } catch (e) {
    ElMessage.warning(`本周轮次检查失败：${e.message}`)
  }
  await load(ensuredId)
}

function schedulePreview() {
  clearTimeout(previewTimer)
  if (!attributeInput.value.trim()) {
    preview.value = null
    return
  }
  previewTimer = setTimeout(runPreview, 350)
}

async function runPreview() {
  const raw = attributeInput.value.trim()
  if (!raw) {
    preview.value = null
    return
  }
  try {
    preview.value = await apiPreviewForecastAttribute({ raw })
  } catch (e) {
    preview.value = null
  }
}

async function runForecast() {
  const raw = attributeInput.value.trim()
  if (!raw) {
    ElMessage.warning('请输入本周属性，例如：雷+水+风')
    return
  }
  if (previewOverflow.value) {
    ElMessage.error(preview.value.overflow_message || '属性数量超出上限 3 个')
    return
  }
  if (saveAttribute.value) {
    if (roundEnded.value) {
      ElMessage.error('该轮已结束，不能修改属性')
      return
    }
    if (!roundId.value) {
      ElMessage.error('未定位到当前轮次，无法回写属性')
      return
    }
    const r = round.value || {}
    try {
      await ElMessageBox.confirm(
        `将把 ${r.season_code || ''} ${r.week_key || ''} ${r.round_date || ''} 的属性从「${savedAttribute.value || '空'}」改成「${raw}」，确定？`,
        '确认更新本轮属性',
        { type: 'warning', confirmButtonText: '确认更新', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  running.value = true
  try {
    data.value = await apiForecastRun(roundId.value || undefined, identity.label || 'admin', {
      attribute_raw: raw,
      save_attribute: saveAttribute.value,
    })
    const unrecognized = data.value?.unrecognized || []
    if (unrecognized.length) {
      ElMessage.warning(`部分属性未识别，将按 other 处理：${unrecognized.join('、')}`)
    } else if (data.value?.attribute_saved) {
      const old = data.value?.attribute_old?.element || '空'
      ElMessage.success(`已重新推断，本轮属性已从「${old}」更新为「${raw}」`)
    } else {
      ElMessage.success('已按本周属性重新推断')
    }
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    running.value = false
  }
}

function handleBeforeUnload(e) {
  if (!attributeDirty.value) return
  e.preventDefault()
  e.returnValue = ''
}

onMounted(() => {
  window.addEventListener('beforeunload', handleBeforeUnload)
  init()
})
onUnmounted(() => {
  window.removeEventListener('beforeunload', handleBeforeUnload)
  clearTimeout(previewTimer)
})

onBeforeRouteLeave(async () => {
  if (!attributeDirty.value) return true
  try {
    await ElMessageBox.confirm('本周属性有未保存的修改，确定离开？', '提示', {
      type: 'warning',
      confirmButtonText: '离开',
      cancelButtonText: '留在本页',
    })
    return true
  } catch {
    return false
  }
})

function fmt(v) {
  if (v === null || v === undefined || v === '') return '—'
  return v
}

function pct(v) {
  if (v === null || v === undefined) return '—'
  return `${(Number(v) * 100).toFixed(1)}%`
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

watch(roundId, (id) => {
  if (id) load(id)
})
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.attr-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 12px 0 4px; }
.attr-label { font-weight: 600; }
.attr-preview { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; margin-bottom: 8px; }
.attr-preview .tip { color: #909399; }
.warn-text { color: #f56c6c; }
.head h2 { margin: 0; }
.sub { color: #909399; font-size: 13px; margin-top: 6px; }
.block { margin: 12px 0; }
.warn { margin-bottom: 8px; }
.missing { margin: 4px 0 0; padding-left: 18px; }
.metrics { margin-top: 4px; }
.metric { background: #f5f7fa; border-radius: 6px; padding: 12px; margin-bottom: 12px; }
.metric .label { color: #909399; font-size: 13px; }
.metric .value { font-size: 22px; font-weight: 600; margin: 4px 0; }
.metric .hint { color: #909399; font-size: 12px; }
h3 { margin: 16px 0 8px; font-size: 15px; }
.empty-tip { color: #909399; font-size: 13px; padding: 8px 0; }
</style>
