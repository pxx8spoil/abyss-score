<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>相似周查询</h2>
          <div class="sub" v-if="round">
            {{ round.season_code }} · {{ round.week_key }} · {{ round.round_date }}
            <el-tag :type="round.is_current_week ? 'success' : 'danger'" size="small" style="margin-left: 6px">
              {{ round.is_current_week ? '本周' : '非本周' }}
            </el-tag>
            <span v-if="!round.is_current_week && round.expected_date" class="warn-text">
              · 本周应为 {{ round.expected_date }}
            </span>
          </div>
        </div>
      </div>

      <div class="attr-bar">
        <span class="attr-label">本周属性</span>
        <el-input
          v-model="attributeInput"
          placeholder="例如：雷+水+风"
          clearable
          :disabled="lockWeek"
          style="max-width: 320px"
          @input="schedulePreview"
        />
        <span class="attr-label">锁定本周成绩</span>
        <el-tooltip content="开启后以本轮已保存的属性查询，输入框只读，避免误改本周数据" placement="top">
          <el-switch v-model="lockWeek" @change="onLockWeekChange" />
        </el-tooltip>
        <el-checkbox v-model="saveAttribute" :disabled="lockWeek || roundEnded || locked">同时更新本周属性</el-checkbox>
        <el-button
          type="primary"
          :loading="querying"
          :disabled="previewOverflow || !attributeInput.trim()"
          @click="runQuery"
        >查询</el-button>
        <span v-if="!attributeInput.trim()" class="tip">请先填写本周属性</span>
        <span v-if="locked && lock" class="tip">锁定至 {{ formatTime(lock.unlock_at) }} 解锁</span>
      </div>

      <div v-if="preview" class="attr-preview">
        <template v-if="preview.recognized">
          <el-tag size="small" :type="['SS+', 'SS', 'S'].includes(preview.level_scored) ? 'danger' : 'success'">
            {{ preview.canonical }}
          </el-tag>
          <span class="tip">
            等级 {{ preview.level_scored || preview.level_label || preview.level }} · 分值 {{ preview.score ?? '—' }}
          </span>
          <span v-if="preview.level_scheme === 'legacy'" class="tip">· 旧方案（三档），查询按分值制分档</span>
          <span v-if="(preview.unrecognized || []).length" class="warn-text">
            · 未识别：{{ preview.unrecognized.join('、') }}
          </span>
        </template>
        <span v-else class="warn-text">无法识别，无法查询相似周</span>
        <span v-if="preview.overflow" class="warn-text">{{ preview.overflow_message }}，无法查询</span>
      </div>

      <el-alert
        v-if="attributeMissing"
        type="warning"
        :closable="false"
        show-icon
        class="block"
        title="请先填写本周属性"
        :description="data?.message || '本周轮次属性为空，填写后再查询相似周。'"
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
        <div>已有真实战报数据或已过解锁时间，后端会拒绝回写属性；查询不受影响。</div>
      </el-alert>

      <el-alert
        v-if="locked"
        type="warning"
        :closable="false"
        show-icon
        class="block"
        :title="lock?.message || '本周已结束，等待真实数据比对'"
      >
        <div>锁定期间查询不受影响；锁定至 {{ formatTime(lock?.unlock_at) }} 自动解锁。</div>
      </el-alert>
    </el-card>

    <el-card class="block">
      <div class="filters">
        <div class="filter-item">
          <span class="filter-label">按赛季</span>
          <el-select
            v-model="filters.seasonIds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            clearable
            placeholder="全部赛季"
            style="width: 200px"
            @change="reload"
          >
            <el-option v-for="s in season.seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </div>
        <div class="filter-item">
          <span class="filter-label">按等级分段</span>
          <el-select
            v-model="filters.levels"
            multiple
            collapse-tags
            collapse-tags-tooltip
            clearable
            placeholder="全部等级"
            style="width: 180px"
            @change="reload"
          >
            <el-option v-for="l in levelOrder" :key="l" :label="l" :value="l" />
          </el-select>
        </div>
        <div class="filter-item">
          <span class="filter-label">按属性</span>
          <el-select
            v-model="filters.attributes"
            multiple
            collapse-tags
            collapse-tags-tooltip
            clearable
            placeholder="全部属性"
            style="width: 220px"
            @change="reload"
          >
            <el-option v-for="a in attributeOptions" :key="a" :label="a" :value="a" />
          </el-select>
        </div>
      </div>
      <div class="result-head">
        <span>共 {{ items.length }} 周</span>
        <span class="tip">等级相同 {{ sameLevelItems.length }} 周 · 相差 1 级 {{ nearLevelItems.length }} 周</span>
      </div>
    </el-card>

    <el-card v-loading="querying" class="block">
      <el-empty v-if="!items.length" :description="emptyText" />
      <template v-else>
        <section v-if="sameLevelItems.length" class="group">
          <h3>属性等级相同（{{ sameLevelItems.length }} 周）</h3>
          <el-table
            :data="sameLevelItems"
            border
            row-key="round_id"
            @expand-change="onExpandChange"
          >
            <el-table-column type="expand" width="48">
              <template #default="{ row }">
                <SimilarWeekLayers :rows="layerRows(row.round_id)" :loading="!!layerLoading[row.round_id]" />
              </template>
            </el-table-column>
            <el-table-column label="周编号" prop="week_key" width="140" />
            <el-table-column label="属性" min-width="200">
              <template #default="{ row }">{{ row.element || row.attribute_canonical || '—' }}</template>
            </el-table-column>
          </el-table>
        </section>

        <section v-if="nearLevelItems.length" class="group">
          <h3>等级相差 1 级（{{ nearLevelItems.length }} 周）</h3>
          <el-table
            :data="nearLevelItems"
            border
            row-key="round_id"
            @expand-change="onExpandChange"
          >
            <el-table-column type="expand" width="48">
              <template #default="{ row }">
                <SimilarWeekLayers :rows="layerRows(row.round_id)" :loading="!!layerLoading[row.round_id]" />
              </template>
            </el-table-column>
            <el-table-column label="周编号" prop="week_key" width="140" />
            <el-table-column label="属性" min-width="200">
              <template #default="{ row }">{{ row.element || row.attribute_canonical || '—' }}</template>
            </el-table-column>
          </el-table>
        </section>
      </template>
    </el-card>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiSimilarWeeks,
  apiPreviewForecastAttribute,
  apiForecastAttributes,
  apiLossStatsLayerInfo,
} from '../../api'
import { useSeasonStore } from '../../stores/season'
import { useIdentityStore } from '../../stores/identity'
import SimilarWeekLayers from '../../components/SimilarWeekLayers.vue'

const season = useSeasonStore()
const identity = useIdentityStore()

const loading = ref(false)
const querying = ref(false)
const data = ref(null)
const attributeInput = ref('')
const lockWeek = ref(false)
const saveAttribute = ref(false)
const preview = ref(null)
const attributeOptions = ref([])
const layerCache = ref({})
const layerLoading = ref({})
const filters = ref({ seasonIds: [], levels: [], attributes: [] })
let previewTimer = null

const round = computed(() => data.value?.round || null)
const roundId = computed(() => round.value?.round_id || null)
const locked = computed(() => !!data.value?.locked)
const lock = computed(() => data.value?.lock || null)
const roundEnded = computed(() => !!round.value?.ended)
const attributeMissing = computed(() => data.value?.reason === 'attribute_missing')
const savedAttribute = computed(() => round.value?.element || '')
const items = computed(() => data.value?.items || [])
const sameLevelItems = computed(() => items.value.filter((x) => x.same_level))
const nearLevelItems = computed(() => items.value.filter((x) => !x.same_level))
const levelOrder = computed(() => data.value?.level_order?.length ? data.value.level_order : ['SS+', 'SS', 'S', 'A', 'B', 'C', 'D'])
const previewOverflow = computed(() => !!preview.value?.overflow)
const emptyText = computed(() =>
  attributeMissing.value ? '请先填写本周属性后查询' : '没有符合筛选条件的相似周'
)

async function fetchMatches({ save = false, silent = false } = {}) {
  if (save) {
    const raw = attributeInput.value.trim()
    if (!raw) {
      ElMessage.warning('请输入本周属性，例如：雷+水+风')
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
  querying.value = true
  try {
    const res = await apiSimilarWeeks({
      round_id: roundId.value || undefined,
      attribute_raw: attributeInput.value.trim() || undefined,
      save_attribute: save,
      season_ids: filters.value.seasonIds,
      levels: filters.value.levels,
      attributes: filters.value.attributes,
      created_by: identity.label || 'admin',
    })
    data.value = res
    if (!attributeInput.value.trim() && res.target?.element) {
      attributeInput.value = res.target.element
      schedulePreview()
    }
    if (res.attribute_saved) {
      const old = res.attribute_old?.element || '空'
      ElMessage.success(`已更新本轮属性：${old} → ${attributeInput.value.trim()}`)
    } else if (save) {
      ElMessage.success('本轮属性与查询条件一致，无需更新')
    }
    if (!silent && res.reason === 'attribute_unrecognized') {
      ElMessage.warning(res.message || '本周属性无法识别')
    }
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    querying.value = false
  }
}

function runQuery() {
  fetchMatches({ save: saveAttribute.value })
}

function reload() {
  fetchMatches({ silent: true })
}

function onLockWeekChange(val) {
  if (!val) return
  saveAttribute.value = false
  attributeInput.value = savedAttribute.value
  preview.value = null
  schedulePreview()
}

function layerRows(rid) {
  const cache = layerCache.value[rid]
  if (!cache) return []
  const rows = cache.rows || []
  const total = rows.reduce((s, r) => s + (r.lost_count || 0), 0)
  return [
    ...rows,
    {
      layer: '合计',
      hp: '',
      boss_name: '',
      boss_attribute: '',
      times: '',
      remaining_hp: '',
      avg_hp: '',
      lost_count: total,
      __isSummary: true,
    },
  ]
}

async function onExpandChange(row, expandedRows) {
  const opened = Array.isArray(expandedRows) ? expandedRows.includes(row) : !!expandedRows
  if (!opened) return
  const rid = row.round_id
  if (layerCache.value[rid] || layerLoading.value[rid]) return
  layerLoading.value = { ...layerLoading.value, [rid]: true }
  try {
    const info = await apiLossStatsLayerInfo(rid)
    layerCache.value = { ...layerCache.value, [rid]: { rows: info.rows || [], element: info.element || '' } }
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    layerLoading.value = { ...layerLoading.value, [rid]: false }
  }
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
  } catch {
    preview.value = null
  }
}

function formatTime(v) {
  if (!v) return ''
  return String(v).replace('T', ' ').slice(0, 19)
}

onMounted(async () => {
  loading.value = true
  try {
    if (!season.seasons.length) await season.loadSeasons()
    const cfg = await apiForecastAttributes().catch(() => null)
    if (cfg?.config) {
      attributeOptions.value = [
        ...(cfg.config.top1_names || []),
        ...(cfg.config.top2_names || []),
      ]
    }
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
  await fetchMatches({ silent: true })
})

onUnmounted(() => {
  clearTimeout(previewTimer)
})
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { margin: 0; }
.sub { color: #909399; font-size: 13px; margin-top: 6px; }
.attr-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 12px 0 4px; }
.attr-label { font-weight: 600; }
.attr-preview { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; margin-bottom: 8px; }
.attr-preview .tip { color: #909399; }
.tip { color: #909399; font-size: 13px; }
.warn-text { color: #f56c6c; }
.block { margin-top: 12px; }
.filters { display: flex; align-items: center; gap: 20px; flex-wrap: wrap; }
.filter-item { display: flex; align-items: center; gap: 8px; }
.filter-label { font-size: 14px; color: #303133; }
.result-head { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; margin-top: 12px; font-size: 13px; color: #606266; }
.group + .group { margin-top: 18px; }
h3 { margin: 0 0 10px; font-size: 15px; }
</style>
