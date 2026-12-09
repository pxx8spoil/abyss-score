<template>
  <div>
    <el-card>
      <h2>填写丢符层数</h2>
      <p class="tip" v-if="identity.isCaptain">你是第{{ identity.squadNo }}队队长，仅可填写本队成员。</p>
      <el-form inline label-width="80px">
        <el-form-item label="赛季">
          <el-select v-model="seasonId" @change="loadRounds" style="width: 160px">
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="轮次">
          <el-select v-model="roundId" @change="onRoundChange" style="width: 240px">
            <el-option v-for="r in rounds" :key="r.id" :label="`${r.round_date} (${r.week_key})`" :value="r.id" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="currentRoundIsLocked">
          <el-tag type="warning" effect="dark">已结算锁定</el-tag>
          <span v-if="snapshotInfo" style="margin-left:8px;font-size:12px;color:#909399">{{ snapshotInfo }}</span>
          <el-tag v-if="historyEditMode" type="danger" style="margin-left:6px">历史编辑模式</el-tag>
          <el-button v-if="!historyEditMode" type="warning" plain size="small" style="margin-left:8px" @click="enterHistoryEdit">编辑历史数据</el-button>
        </el-form-item>
        <el-form-item v-if="identity.isAdmin" label="小队">
          <el-select v-model="squadNo" @change="loadMembers" style="width: 140px">
            <el-option v-for="n in 10" :key="n" :label="`第${n-1}队`" :value="n-1" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="submitLoading" @click="submit" :disabled="!roundId || !rows.length || isHistoryReadonly">批量提交</el-button>
          <el-button v-if="identity.isAdmin" :loading="importLoading" @click="triggerImport" :disabled="!roundId || isHistoryReadonly">导入队长表 xlsx</el-button>
          <el-button v-if="identity.isAdmin" :disabled="!roundId" @click="exportCsv">导出CSV</el-button>
          <el-button v-if="identity.isAdmin" type="warning" :loading="advanceLoading" @click="onAdvance" :disabled="!roundId || currentRoundIsLocked">保存本轮并进入下一轮</el-button>
          <input ref="importInput" type="file" accept=".xlsx" style="display:none" @change="onImportFile" />
        </el-form-item>
      </el-form>

      <el-alert v-if="importResult" :type="importResult.unmatched_count > 0 ? 'warning' : 'success'" :closable="false" show-icon style="margin-bottom: 12px">
        <div>导入队长表：标题「{{ importResult.title }}」 表内日期 {{ importResult.table_date }}</div>
        <div>总行数 {{ importResult.total_rows }} · 匹配 {{ importResult.matched }} · 未匹配 {{ importResult.unmatched_count }} · 写入 {{ importResult.upserted }} · 计算 {{ importResult.computed_results }}</div>
        <div v-if="importResult.unmatched?.length" style="font-size:12px;margin-top:4px">
          未匹配昵称(前10)：{{ importResult.unmatched.slice(0,10).map(x => x.nickname).join('、') }}
        </div>
      </el-alert>
      <el-alert
        v-if="isHistoryReadonly"
        type="warning"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        title="该轮已结算，成绩已锁定。请点击「编辑历史数据」并确认后再修改。"
      />
      <el-table :data="rows" border>
        <el-table-column label="UID" prop="uid" width="140" />
        <el-table-column label="昵称" prop="current_nickname" />
        <el-table-column label="丢符层数" width="200">
          <template #default="{ row }">
            <el-input-number
              v-model="row.lost_layer"
              :min="0" :max="75" :step="1"
              controls-position="right"
              style="width: 160px"
              :disabled="isHistoryReadonly"
            />
          </template>
        </el-table-column>
        <el-table-column label="符伤害(预览)" width="140">
          <template #default="{ row }">{{ formatNum(chart[row.lost_layer] || 0) }}</template>
        </el-table-column>
      </el-table>
      <p style="margin-top:8px;color:#909399;font-size:13px">提示：0 层=未丢符，不扣伤害。层数对照表见数据初始化。</p>
    </el-card>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useIdentityStore } from '../../stores/identity'
import { apiSeasons, apiRounds, apiListMembers, apiRoundRoster, apiSubmitLoss, apiGetLoss, apiImportLossTable, apiAdvanceRound, apiExportTalismanLossCsvUrl } from '../../api'
import { snapshotTimeText } from '../../utils/snapshotTime'

const identity = useIdentityStore()
const seasons = ref([])
const seasonId = ref(null)
const rounds = ref([])
const roundId = ref(null)
const squadNo = ref(identity.isCaptain ? identity.squadNo : 0)
const rows = ref([])
const chart = ref({})
const submitLoading = ref(false)
const importLoading = ref(false)
const advanceLoading = ref(false)
const importResult = ref(null)
const importInput = ref(null)
const historyEditMode = ref(false)

const currentRound = computed(() => rounds.value.find(r => r.id === roundId.value) || null)
const currentRoundIsLocked = computed(() => !!currentRound.value?.is_locked)
const isHistoryReadonly = computed(() => currentRoundIsLocked.value && !historyEditMode.value)
const currentSeasonCode = computed(() => seasons.value.find(s => s.id === seasonId.value)?.season_code || '')
const snapshotInfo = computed(() => snapshotTimeText(currentRound.value))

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
    ElMessage.success('已进入历史编辑模式，提交时会写入审计日志')
  } catch {
    historyEditMode.value = false
  }
}

function triggerImport() { importInput.value?.click() }
function exportCsv() {
  if (!roundId.value) { ElMessage.warning('请先选择轮次'); return }
  window.open(apiExportTalismanLossCsvUrl(roundId.value), '_blank')
}
async function onImportFile(e) {
  const f = e.target.files?.[0]
  if (!f) return
  importLoading.value = true
  try {
    importResult.value = await apiImportLossTable(
      f, roundId.value, historyEditMode.value,
      identity.isAdmin ? `admin@${currentSeasonCode.value}` : identity.label,
    )
    ElMessage.success(`导入完成：匹配 ${importResult.value.matched}，未匹配 ${importResult.value.unmatched_count}`)
    await loadMembers()
  } catch (err) { ElMessage.error(err.message) }
  finally { importLoading.value = false; e.target.value = '' }
}

function formatNum(n) { return Number(n).toLocaleString() }

async function loadSeasons() {
  seasons.value = await apiSeasons()
  if (seasons.value.length) { seasonId.value = seasons.value[0].id; loadRounds() }
}
async function loadRounds() {
  if (!seasonId.value) return
  historyEditMode.value = false
  rounds.value = await apiRounds(seasonId.value)
  if (rounds.value.length) { roundId.value = rounds.value[0].id; loadMembers() }
}
function onRoundChange() {
  historyEditMode.value = false
  loadMembers()
}
async function loadMembers() {
  rows.value = []
  // 拉本队成员：有轮次时取该轮快照名单（历史轮次显示当周队员，换人不影响旧数据），无轮次取当前名单
  const sn = identity.isCaptain ? identity.squadNo : squadNo.value
  let ms
  if (roundId.value) {
    ms = await apiRoundRoster(roundId.value, sn)
  } else {
    ms = await apiListMembers(sn)
  }
  if (!roundId.value) {
    // 无轮次：仅展示成员名单，丢符默认 0
    rows.value = ms.map(m => ({ uid: m.uid, current_nickname: m.current_nickname, lost_layer: 0 }))
    loadChart()
    return
  }
  // 有轮次：合并已填丢符
  try {
    const losses = await apiGetLoss(roundId.value, sn)
    const lossMap = {}
    losses.forEach(l => lossMap[l.uid] = l.lost_layer)
    rows.value = ms.map(m => ({ uid: m.uid, current_nickname: m.current_nickname, lost_layer: lossMap[m.uid] || 0 }))
  } catch {
    rows.value = ms.map(m => ({ uid: m.uid, current_nickname: m.current_nickname, lost_layer: 0 }))
  }
  loadChart()
}
async function loadChart() {
  // 简单：从 talisman_damage_chart 不开放接口，前端用本地数据
  // 这里用静态对照表（与 csv 一致）
  const data = [[0,0],[56,3815000],[57,4410000],[58,4977000],[59,5530000],[60,6237000],[61,7007000],[62,7777000],[63,8617000],[64,9527000],[65,10437000],[66,11270000],[67,11914000],[68,12635000],[69,13377000],[70,13657000],[71,14151200],[72,15260000],[73,16520000],[74,17920000],[75,19460000]]
  const m = {}
  data.forEach(([l, d]) => m[l] = d)
  chart.value = m
}
async function submit() {
  submitLoading.value = true
  try {
    const items = rows.value.map(r => ({ uid: r.uid, lost_layer: r.lost_layer }))
    const r = await apiSubmitLoss({
      round_id: roundId.value,
      squad_no: identity.isCaptain ? identity.squadNo : squadNo.value,
      items,
      submitted_by: identity.label,
      confirm_historical_edit: historyEditMode.value,
    })
    ElMessage.success(`已提交 ${r.upserted} 条，重新计算 ${r.computed_results} 条`)
  } catch (e) { ElMessage.error(e.message) } finally { submitLoading.value = false }
}

async function onAdvance() {
  const rnd = rounds.value.find(r => r.id === roundId.value)
  await ElMessageBox.confirm(
    `确认结束当前轮（${rnd?.week_key || roundId.value}）并进入下一轮？\n` +
    `当前轮已填写的丢符层数将保存为历史数据，不会清空；下一轮为空白状态，可直接上传新战报。`,
    '保存本轮并进入下一轮',
    { type: 'warning', confirmButtonText: '保存并进入下一轮', cancelButtonText: '取消' }
  )
  advanceLoading.value = true
  try {
    const r = await apiAdvanceRound(seasonId.value, roundId.value)
    ElMessage.success(`已保存本轮 ${r.preserved_losses ?? 0} 条丢符记录，进入下一轮 ${r.new_round.week_key} (${r.new_round.round_date})`)
    seasonId.value = seasonId.value  // 保持同赛季
    await loadRounds()  // 刷新轮次列表（会选中新建的轮次）
  } catch (e) { ElMessage.error(e.message) } finally { advanceLoading.value = false }
}

onMounted(() => {
  loadSeasons()
  loadMembers()  // 进页面即展示本队成员名单（沿用小队管理）
})
</script>

<style scoped>
.tip { color: #909399; font-size: 13px; }
</style>
