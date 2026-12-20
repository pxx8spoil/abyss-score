<template>
  <div>
    <el-card>
      <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px">
        <h2 style="margin:0">丢符统计</h2>
        <div style="display:flex; gap:8px; flex-wrap:wrap">
          <el-select v-model="seasonId" @change="loadRounds" size="default" style="width:120px">
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
          <el-select v-model="roundId" @change="onRoundChange" size="default" style="width:220px">
            <el-option v-for="r in rounds" :key="r.id" :label="`${r.round_date} (${r.week_key})`" :value="r.id" />
          </el-select>
          <el-tag v-if="currentRoundIsLocked" type="warning" effect="dark">已结算锁定</el-tag>
          <span v-if="snapshotInfo" style="font-size:12px;color:#909399">{{ snapshotInfo }}</span>
          <el-tag v-if="historyEditMode" type="danger">历史编辑模式</el-tag>
          <el-button v-if="currentRoundIsLocked && !historyEditMode" type="warning" plain @click="enterHistoryEdit">编辑历史数据</el-button>
          <el-button @click="openLayerConfigDlg" :disabled="isHistoryReadonly">层配置</el-button>
          <el-button type="primary" :loading="saving" @click="saveRoundInfo" :disabled="!roundId || isHistoryReadonly">保存</el-button>
          <el-button @click="exportCsv" :disabled="!roundId">导出CSV</el-button>
          <el-button @click="exportImage" :disabled="!roundId">导出图片</el-button>
        </div>
      </div>

      <!-- 表1：小队×层数丢符人数矩阵 -->
      <h3 style="margin-top:20px">一、各小队丢符层数分布</h3>
      <el-table
        :data="squadRows"
        border
        size="small"
        :header-cell-style="{ background: '#fff3cd' }"
        :row-class-name="matrixRowClass"
        :cell-class-name="matrixCellClass"
      >
        <el-table-column label="小队" prop="label" width="72" fixed align="center" />
        <el-table-column v-for="l in layers" :key="l" :prop="String(l)" :label="String(l)" width="56" align="center">
          <template #header>
            <div>{{ bossName(l) }}</div>
            <div style="font-weight:normal;color:#606266">{{ l }}</div>
          </template>
        </el-table-column>
        <el-table-column label="空" prop="zero" width="56" align="center" />
      </el-table>

      <!-- 表2：层数/血量/Boss/次数/丢符数 -->
      <h3 style="margin-top:24px">二、深渊层信息</h3>
      <div style="display:flex; align-items:center; gap:12px; margin-bottom:10px; flex-wrap:wrap">
        <span>赛季：{{ currentSeasonCode }}</span>
        <span>轮次：{{ currentRoundLabel }}</span>
        <span style="display:inline-flex; align-items:center; gap:6px">
          属性：<el-input v-model="element" placeholder="如 风系" style="width:140px" size="small" :disabled="isHistoryReadonly" />
        </span>
      </div>
      <el-table
        :data="layerRows"
        border
        size="small"
        :header-cell-style="{ background: '#fff3cd' }"
        :row-class-name="layerRowClass"
        :cell-class-name="layerCellClass"
      >
        <el-table-column label="层数" prop="layer" width="70" align="center" />
        <el-table-column label="血量(万)" prop="hp" width="90" align="center" />
        <el-table-column label="Boss" prop="boss_name" width="160">
          <template #default="{ row }">
            <el-input
              v-if="!row.__isSummary && !isHistoryReadonly"
              :model-value="row.boss_name"
              size="small"
              placeholder="Boss名称"
              @update:model-value="(v) => { row.boss_name = v; onBossInput(row) }"
              @blur="onBossBlur(row)"
            />
            <span v-else-if="!row.__isSummary">{{ row.boss_name || '—' }}</span>
            <div v-if="!row.__isSummary && (row.boss_name || '').trim()" class="boss-hint">
              <span v-if="row.__checking" class="muted">校验中…</span>
              <template v-else-if="row.__match">
                <el-tag v-if="row.__match.canonical" type="success" size="small">匹配：{{ row.__match.canonical }}</el-tag>
                <el-tag v-else-if="row.__addedDraft === row.boss_name.trim()" type="info" size="small">已加入草稿，待确认</el-tag>
                <template v-else>
                  <el-tag type="warning" size="small">未识别</el-tag>
                  <el-button link type="primary" size="small" @click="promptAddBoss(row)">加入草稿</el-button>
                </template>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="属性" prop="boss_attribute" width="110" align="center">
          <template #default="{ row }">
            <el-input
              v-if="!row.__isSummary && !isHistoryReadonly"
              :model-value="row.boss_attribute"
              size="small"
              placeholder="正常"
              @update:model-value="(v) => { row.boss_attribute = v }"
            />
            <span v-else-if="!row.__isSummary">{{ row.boss_attribute || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="次数" prop="times" width="110" align="center">
          <template #default="{ row }">
            <el-select
              v-if="!row.__isSummary && !isHistoryReadonly"
              :model-value="row.times"
              size="small"
              style="width:80px"
              @update:model-value="(v) => { row.times = v; recalcAvgHp(row) }"
            >
              <el-option :value="0" label="0" />
              <el-option :value="1" label="1" />
              <el-option :value="1.5" label="1.5" />
              <el-option :value="2" label="2" />
            </el-select>
            <span v-else-if="!row.__isSummary">{{ row.times }}</span>
          </template>
        </el-table-column>
        <el-table-column label="丢符数" prop="lost_count" width="90" align="center" />
        <el-table-column label="剩余血量(万)" prop="remaining_hp" width="120" align="center">
          <template #default="{ row }">
            <el-input-number
              v-if="!row.__isSummary && !isHistoryReadonly"
              v-model="row.remaining_hp"
              size="small"
              :min="0"
              :controls="false"
              placeholder="0"
              style="width: 100px"
            />
            <span v-else-if="!row.__isSummary">{{ row.remaining_hp }}</span>
          </template>
        </el-table-column>
        <el-table-column label="人均血量" prop="avg_hp" width="100" align="center" />
      </el-table>
    </el-card>

    <!-- 层配置弹窗：每层 Boss 血量 + 丢符伤害比例，按所选轮次生效 -->
    <el-dialog v-model="cfgDlgVisible" title="层配置（Boss 血量 + 丢符伤害比例）" width="680px" append-to-body>
      <div style="margin-bottom:10px">
        <div style="font-weight:600; margin-bottom:6px">
          当前赛季：{{ currentSeasonCode }} · 当前轮次：{{ currentRoundLabel }}
        </div>
        <div v-if="snapshotInfo" style="font-size:12px; color:#909399; margin-bottom:6px">{{ snapshotInfo }}</div>
        <el-alert
          v-if="isHistoryReadonly"
          type="warning"
          :closable="false"
          show-icon
          style="margin-bottom:8px"
          title="该轮已结算，成绩已锁定。请先在页面点击「编辑历史数据」并确认后再修改。"
        />
        <span style="color:#909399; font-size:13px; display:block; margin-bottom:8px">
          配置按轮次保存：默认只作用于当前轮；未勾选的历史轮次成绩保持不变。后续轮次自动沿用最近一轮的比例。
          保存时必须携带当前赛季，前端不会把本轮配置写入其他赛季。
        </span>
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:10px">
          <span style="font-size:14px; color:#303133">生效轮次：</span>
          <el-select
            v-model="targetRoundIds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            size="small"
            placeholder="选择生效轮次（默认当前轮）"
            style="flex:1; min-width:320px"
          >
            <el-option
              v-for="r in rounds"
              :key="r.id"
              :label="`${r.round_date} (${r.week_key})`"
              :value="r.id"
            />
          </el-select>
        </div>
        <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap">
          <span style="font-size:14px">统一比例：</span>
          <el-input-number
            v-model="globalRatioPct"
            :min="0" :max="100" :step="0.1"
            :controls="false"
            style="width:110px"
          />
          <span style="color:#909399; font-size:13px">%</span>
          <el-button type="primary" size="small" @click="applyGlobalRatio">应用到所有层</el-button>
        </div>
      </div>
      <el-table :data="cfgRows" border size="small" :header-cell-style="{ background: '#fff3cd' }">
        <el-table-column label="层数" prop="layer" width="80" align="center" />
        <el-table-column label="Boss血量(万)" width="160" align="center">
          <template #default="{ row }">
            <el-input-number v-model="row.boss_hp_wan" size="small" :min="0" :controls="false" style="width:130px" />
          </template>
        </el-table-column>
        <el-table-column label="丢符伤害(自动)" width="180" align="center">
          <template #default="{ row }">
            <span>{{ computeRowDamage(row).toLocaleString() }}</span>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="cfgDlgVisible = false">取消</el-button>
        <el-button :loading="cfgSaving" :disabled="isHistoryReadonly" @click="saveLayerConfigs">保存</el-button>
        <el-button :loading="cfgSaving" type="primary" :disabled="isHistoryReadonly" @click="saveAndRecompute">保存并重算</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiSeasons, apiRounds,
  apiLossStatsMatrix, apiLossStatsLayerInfo, apiSaveLossStatsRoundInfo,
  apiExportLossStatsCsvUrl, apiExportLossStatsImageUrl,
  apiLayerConfigs, apiSaveLayerConfigs, apiRecomputeRound,
  apiCreateSeasonBoss, apiSeasonBossMatchPreview,
} from '../../api'
import { snapshotTimeText } from '../../utils/snapshotTime'

const seasons = ref([])
const seasonId = ref(null)
const rounds = ref([])
const roundId = ref(null)
// 层数范围由后端统一起始层配置返回（默认 60 起），前端不再硬编码
const layers = ref([])

// squadRows 末尾追加一行 __isSummary 合计行；layerRows 同理
const squadRows = ref([])
const layerRows = ref([])
const element = ref('')
const saving = ref(false)

// 层配置弹窗
const cfgDlgVisible = ref(false)
const cfgSaving = ref(false)
const cfgRows = ref([])  // [{layer, boss_hp_wan, damage_ratio}]
const globalRatioPct = ref(1.4)  // 统一比例（%）
const targetRoundIds = ref([])  // 本次配置生效的轮次，默认当前轮
const historyEditMode = ref(false)  // 已锁定轮次的历史编辑模式
const cfgSeasonId = ref(null)  // 打开弹窗时锁定的赛季，防止切换赛季后串数据

const currentSeasonCode = computed(() => {
  const s = seasons.value.find(x => x.id === seasonId.value)
  return s ? s.season_code : '-'
})
const currentRound = computed(() => rounds.value.find(x => x.id === roundId.value) || null)
const currentRoundLabel = computed(() => {
  const r = currentRound.value
  return r ? `${r.round_date} (${r.week_key})` : '-'
})
const currentRoundIsLocked = computed(() => !!currentRound.value?.is_locked)
const isHistoryReadonly = computed(() => currentRoundIsLocked.value && !historyEditMode.value)
const snapshotInfo = computed(() => snapshotTimeText(currentRound.value))

function bossName(layer) {
  const r = layerRows.value.find(x => x.layer === layer)
  return r ? (r.boss_name || '') : ''
}

// ===== 表1行/单元格样式 =====
function matrixRowClass({ row }) { return row.__isSummary ? 'sum-row' : '' }
function matrixCellClass({ row, column, columnIndex }) {
  if (columnIndex === 0) return row.__isSummary ? 'sum-label' : ''
  const v = Number(row[column.property] || 0)
  if (v <= 0) return row.__isSummary ? 'sum-cell' : ''
  return row.__isSummary ? 'sum-cell-red' : 'cell-red'
}

// ===== 表2行/单元格样式 =====
function layerRowClass({ row }) { return row.__isSummary ? 'sum-row' : '' }
function layerCellClass({ row, column }) {
  if (!row.__isSummary) {
    return column.property === 'lost_count' && row.lost_count > 0 ? 'cell-red' : ''
  }
  return column.property === 'lost_count' ? 'sum-cell-red' : 'sum-cell'
}

async function loadSeasons() {
  seasons.value = await apiSeasons()
  if (seasons.value.length) { seasonId.value = seasons.value[0].id; loadRounds() }
}
async function loadRounds() {
  if (!seasonId.value) return
  // 切换赛季时清空上一赛季的缓存轮次/配置，避免在 S16 页面保存 S17 的值
  historyEditMode.value = false
  cfgDlgVisible.value = false
  cfgRows.value = []
  targetRoundIds.value = []
  cfgSeasonId.value = null
  rounds.value = await apiRounds(seasonId.value)
  if (rounds.value.length) { roundId.value = rounds.value[0].id; loadData() }
  else { roundId.value = null; layerRows.value = []; squadRows.value = [] }
}
function onRoundChange() {
  historyEditMode.value = false
  loadData()
}
async function loadData() {
  if (!roundId.value) return
  const [matrix, info] = await Promise.all([
    apiLossStatsMatrix(roundId.value),
    apiLossStatsLayerInfo(roundId.value),
  ])
  layers.value = matrix.layers || []
  const dataRows = matrix.squads.map(sq => ({ label: `第${sq.squad_no}队`, ...sq.counts }))
  squadRows.value = [...dataRows, { label: '合计', __isSummary: true, ...matrix.totals }]
  const rows = info.rows
  const total = rows.reduce((s, r) => s + (r.lost_count || 0), 0)
  layerRows.value = [...rows, { layer: '合计', hp: '', boss_name: '', boss_attribute: '', times: '', remaining_hp: '', avg_hp: '', lost_count: total, __isSummary: true }]
  element.value = info.element || ''
}

async function enterHistoryEdit() {
  const r = currentRound.value
  if (!r) return
  try {
    await ElMessageBox.prompt(
      `你正在修改 ${currentSeasonCode.value} ${r.week_key}（${r.round_date}）的已锁定成绩，` +
      '改完会影响该周的历史统计，确认继续？',
      '编辑历史数据',
      {
        type: 'warning',
        confirmButtonText: '确认继续',
        cancelButtonText: '取消',
        inputPlaceholder: '请输入「确认修改」',
        inputValidator: (v) => (v === '确认修改' ? true : '请输入「确认修改」以继续'),
      },
    )
    historyEditMode.value = true
    ElMessage.success('已进入历史编辑模式，保存时会写入审计日志')
  } catch {
    historyEditMode.value = false
  }
}

function recalcAvgHp(row) {
  const hp = Number(row.hp) || 0
  const times = Number(row.times) || 0
  row.avg_hp = times > 0 ? Math.round(hp / times * 10) / 10 : 0
}
function onBossInput(row) {
  const hasBoss = !!(row.boss_name && row.boss_name.trim())
  if (hasBoss) {
    if (!row.times) row.times = 1
    // Boss 自身属性：填了 Boss 名后默认「正常」，不覆盖已手填的值（与轮次属性无关）
    if (!(row.boss_attribute || '').trim()) row.boss_attribute = '正常'
  } else {
    row.times = 0
    row.boss_attribute = ''
  }
  recalcAvgHp(row)
  row.__match = null
  row.__addedDraft = null
  if (row.__timer) clearTimeout(row.__timer)
  const name = (row.boss_name || '').trim()
  if (!name || !seasonId.value) { row.__checking = false; return }
  row.__checking = true
  row.__timer = setTimeout(() => checkBoss(row, name), 350)
}

async function checkBoss(row, name) {
  try {
    const result = await apiSeasonBossMatchPreview(name, seasonId.value)
    if ((row.boss_name || '').trim() === name) row.__match = result
  } catch {
    if ((row.boss_name || '').trim() === name) row.__match = null
  } finally {
    if ((row.boss_name || '').trim() === name) row.__checking = false
  }
}

function onBossBlur(row) {
  const name = (row.boss_name || '').trim()
  if (!name) return
  // 已经在草稿里或已匹配到规范名，不再弹窗
  if (row.__match?.canonical) return
  const drafts = row.__match?.draft_candidates || []
  if (drafts.some((d) => (typeof d === 'string' ? d : d.canonical) === name)) return
  if (row.__askedName === name) return
  promptAddBoss(row)
}

async function promptAddBoss(row) {
  const name = (row.boss_name || '').trim()
  if (!name) return
  if (!seasonId.value) return ElMessage.warning('请先选择赛季')
  const drafts = row.__match?.draft_candidates || []
  if (drafts.some((d) => (typeof d === 'string' ? d : d.canonical) === name)) {
    ElMessage.info('该 Boss 已在草稿名单中，请到名单页确认')
    return
  }
  try {
    await ElMessageBox.confirm(
      `「${name}」不在 Boss 名单中，是否加入？`,
      '加入 Boss 草稿',
      { type: 'warning', confirmButtonText: '加入草稿', cancelButtonText: '不加入' },
    )
  } catch {
    row.__askedName = name
    return
  }
  try {
    const rnd = rounds.value.find((r) => r.id === roundId.value)
    const note = `手工添加；来源 ${currentSeasonCode.value} ${rnd?.week_key || ''} L${row.layer}`
    await apiCreateSeasonBoss({
      season_id: seasonId.value,
      canonical_name: name,
      aliases: [name],
      status: 'draft',
      high_cost_status: 'draft',
      note: note.slice(0, 255),
    })
    row.__addedDraft = name
    row.__askedName = name
    ElMessage.success('已加入草稿，需在名单页确认后参与匹配')
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function saveRoundInfo() {
  saving.value = true
  try {
    const result = await apiSaveLossStatsRoundInfo({
      round_id: roundId.value,
      element: element.value,
      layers: layerRows.value
        .filter(r => !r.__isSummary)
        .map(r => ({ layer: r.layer, boss_name: r.boss_name, boss_attribute: r.boss_attribute, times: r.times, remaining_hp: r.remaining_hp })),
      confirm_historical_edit: historyEditMode.value,
      operator: currentSeasonCode.value ? `admin@${currentSeasonCode.value}` : 'admin',
    })
    ElMessage.success(`已保存，重新匹配 ${result.matched ?? 0} 条，未识别 ${result.unknown ?? 0} 条`)
  } catch (e) { ElMessage.error(e.message) }
  finally { saving.value = false }
}
function exportCsv() { window.open(apiExportLossStatsCsvUrl(roundId.value), '_blank') }
function exportImage() { window.open(apiExportLossStatsImageUrl(roundId.value), '_blank') }

// ===== 按轮次层配置 =====
function computeRowDamage(row) {
  return Math.round((Number(row.boss_hp_wan) || 0) * 10000 * (Number(row.damage_ratio) || 0))
}
function applyGlobalRatio() {
  const r = (Number(globalRatioPct.value) || 0) / 100
  cfgRows.value.forEach(row => { row.damage_ratio = r })
  ElMessage.success(`已将所有层比例统一为 ${globalRatioPct.value}%`)
}
async function openLayerConfigDlg() {
  try {
    const baseRoundId = roundId.value || rounds.value[0]?.id
    if (!baseRoundId || !seasonId.value) return
    // 记住打开弹窗时的赛季，保存时只允许写这个赛季的轮次
    cfgSeasonId.value = seasonId.value
    const all = await apiLayerConfigs(baseRoundId, seasonId.value)
    const wanted = new Set([0, ...layers.value])
    cfgRows.value = all
      .filter(r => wanted.has(r.layer))
      .sort((a, b) => a.layer - b.layer)
      .map(r => ({
        layer: r.layer,
        boss_hp_wan: r.boss_hp_wan,
        damage_ratio: r.damage_ratio,
      }))
    // 用当前起始层的比例初始化统一比例（通常所有层一致）
    const first = cfgRows.value.find(r => r.layer === layers.value[0]) || cfgRows.value[0]
    globalRatioPct.value = first ? Math.round(first.damage_ratio * 1000) / 10 : 1.4
    // 默认只选中当前轮（列表已按日期倒序，第一项即最近的周五轮次）
    targetRoundIds.value = baseRoundId ? [baseRoundId] : []
    cfgDlgVisible.value = true
  } catch (e) { ElMessage.error(e.message) }
}

function collectLayerPayload() {
  return cfgRows.value.map(r => ({
    layer: r.layer,
    boss_hp_wan: Number(r.boss_hp_wan) || 0,
    damage_ratio: Number(r.damage_ratio) || 0.014,
  }))
}

async function persistLayerConfigs() {
  if (!targetRoundIds.value.length) {
    ElMessage.warning('请选择至少一个生效轮次')
    return false
  }
  if (!cfgSeasonId.value) {
    ElMessage.warning('缺少当前赛季，请重新打开层配置')
    return false
  }
  const seasonRoundIds = new Set(rounds.value.map(r => r.id))
  const invalid = targetRoundIds.value.filter(id => !seasonRoundIds.has(id))
  if (invalid.length) {
    ElMessage.error('所选轮次不属于当前赛季，已阻止保存')
    return false
  }
  await apiSaveLayerConfigs(
    collectLayerPayload(),
    targetRoundIds.value,
    cfgSeasonId.value,
    historyEditMode.value,
    currentSeasonCode.value ? `admin@${currentSeasonCode.value}` : 'admin',
  )
  ElMessage.success('层配置已保存到所选轮次')
  cfgDlgVisible.value = false
  await loadData()
  return true
}

async function saveLayerConfigs() {
  cfgSaving.value = true
  try {
    await persistLayerConfigs()
  } catch (e) { ElMessage.error(e.message) }
  finally { cfgSaving.value = false }
}

async function saveAndRecompute() {
  cfgSaving.value = true
  try {
    const ok = await persistLayerConfigs()
    if (!ok) return
    // 只重算本次明确选中的轮次；未选中的历史成绩保持原样
    let okCount = 0, skipCount = 0
    for (const rid of targetRoundIds.value) {
      try {
        const res = await apiRecomputeRound(
          rid,
          historyEditMode.value,
          currentSeasonCode.value ? `admin@${currentSeasonCode.value}` : 'admin',
        )
        if (res && res.computed > 0) okCount++
        else skipCount++
      } catch {}
    }
    ElMessage.success(`重算完成：${okCount} 轮已重算，${skipCount} 轮无战报跳过`)
    await loadData()
  } catch (e) { ElMessage.error(e.message) }
  finally { cfgSaving.value = false }
}

onMounted(loadSeasons)
</script>

<style scoped>
:deep(td.cell-red .cell) { color: #e64343; font-weight: bold; }
:deep(tr.sum-row td.el-table__cell) { background: #ffe0e0 !important; }
:deep(td.sum-cell .cell), :deep(td.sum-label .cell) { font-weight: bold; color: #303133; }
:deep(td.sum-cell-red .cell) { font-weight: bold; color: #e64343; }
:deep(tr.sum-row:hover > td.el-table__cell) { background: #ffe0e0 !important; }
.boss-hint { display: flex; align-items: center; gap: 6px; margin-top: 3px; flex-wrap: wrap; }
.muted { color: #909399; font-size: 12px; }
</style>
