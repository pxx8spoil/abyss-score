<template>
  <div>
    <el-card>
      <h2>完整成绩（管理/队长）</h2>
      <el-form inline>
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
        <el-form-item>
          <el-tag v-if="currentRoundIsLocked" type="warning" effect="dark">已结算锁定</el-tag>
          <span v-if="snapshotInfo" style="margin-left:8px;font-size:12px;color:#909399">{{ snapshotInfo }}</span>
          <el-tag v-if="historyEditMode" type="danger" style="margin-left:6px">历史编辑模式</el-tag>
          <el-button v-if="currentRoundIsLocked && !historyEditMode" type="warning" plain size="small" style="margin-left:8px" @click="enterHistoryEdit">编辑历史数据</el-button>
          <el-button @click="recompute" :loading="recomputing" :disabled="isHistoryReadonly">重新计算</el-button>
          <el-button @click="exportUrl">导出深渊表</el-button>
        </el-form-item>
      </el-form>
      <el-alert
        v-if="isHistoryReadonly"
        type="warning"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        title="该轮已结算，成绩已锁定，当前为只读快照。如需修改请点击「编辑历史数据」。"
      />
      <el-table :data="sortedRows" border height="600">
        <el-table-column label="去符名次" prop="net_rank" width="112" align="center">
          <template #header><sort-head label="去符名次" k="net_rank" /></template>
        </el-table-column>
        <el-table-column label="原排名" prop="raw_rank" width="100" align="center">
          <template #header><sort-head label="原排名" k="raw_rank" /></template>
        </el-table-column>
        <el-table-column label="UID" prop="uid" width="130" />
        <el-table-column label="昵称" prop="nickname" />
        <el-table-column label="小队" width="104" align="center">
          <template #header><sort-head label="小队" k="squad_no" /></template>
          <template #default="{ row }">{{ row.squad_no != null ? `第${row.squad_no}队` : '未分配' }}</template>
        </el-table-column>
        <el-table-column label="原始伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.raw_damage) }}</template>
        </el-table-column>
        <el-table-column label="丢符层" prop="lost_layer" width="100" align="center">
          <template #header><sort-head label="丢符层" k="lost_layer" /></template>
        </el-table-column>
        <el-table-column label="符伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.talisman_damage) }}</template>
        </el-table-column>
        <el-table-column label="去符伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.net_damage) }}</template>
        </el-table-column>
        <el-table-column label="波动" width="96" align="center">
          <template #header><sort-head label="波动" k="rank_delta" /></template>
          <template #default="{ row }">
            <span :style="{color: row.rank_delta > 0 ? '#67c23a' : (row.rank_delta < 0 ? '#f56c6c' : '#909399')}">
              {{ row.rank_delta > 0 ? '+' : '' }}{{ row.rank_delta }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="后15" width="70">
          <template #default="{ row }">
            <el-tag v-if="row.is_bottom15" type="danger" size="small">后15</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { ref, computed, h, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { apiSeasons, apiRounds, apiFullResults, apiRecompute, apiExportAbyssTableUrl } from '../../api'
import { snapshotTimeText } from '../../utils/snapshotTime'

const seasons = ref([])
const seasonId = ref(null)
const rounds = ref([])
const roundId = ref(null)
const rows = ref([])
const recomputing = ref(false)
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
    ElMessage.success('已进入历史编辑模式，重算时会写入审计日志')
  } catch {
    historyEditMode.value = false
  }
}

// ===== 排序：表头右侧独立按钮，点击循环 升序→降序→取消 =====
const sortKey = ref(null)
const sortDir = ref('asc')

function toggleSort(k) {
  if (sortKey.value !== k) { sortKey.value = k; sortDir.value = 'asc' }
  else if (sortDir.value === 'asc') { sortDir.value = 'desc' }
  else { sortKey.value = null }
}
function arrowText(k) {
  if (sortKey.value !== k) return '⇅'
  return sortDir.value === 'asc' ? '↑' : '↓'
}

// 表头组件：列名 + 右侧独立排序按钮
const SortHead = (props) => h('div', { class: 'sort-head' }, [
  h('span', null, props.label),
  h('button', {
    class: ['sort-btn', { active: sortKey.value === props.k }],
    title: '点击排序',
    onClick: () => toggleSort(props.k),
  }, arrowText(props.k)),
])
SortHead.props = ['label', 'k']

const sortedRows = computed(() => {
  if (!sortKey.value) return rows.value
  const k = sortKey.value
  const dir = sortDir.value === 'asc' ? 1 : -1
  const val = (r) => (k === 'squad_no' ? (r.squad_no ?? 99) : Number(r[k] ?? 0))
  return [...rows.value].sort((a, b) => {
    const d = (val(a) - val(b)) * dir
    return d !== 0 ? d : (a.net_rank ?? 0) - (b.net_rank ?? 0) // 同值按名次稳定排列
  })
})

function formatNum(n) { return Number(n).toLocaleString() }

async function loadSeasons() {
  seasons.value = await apiSeasons()
  if (seasons.value.length) { seasonId.value = seasons.value[0].id; loadRounds() }
}
async function loadRounds() {
  if (!seasonId.value) return
  historyEditMode.value = false
  rounds.value = await apiRounds(seasonId.value)
  if (rounds.value.length) { roundId.value = rounds.value[0].id; load() }
}
function onRoundChange() {
  historyEditMode.value = false
  load()
}
async function load() {
  if (!roundId.value) return
  rows.value = await apiFullResults(roundId.value)
}
async function recompute() {
  recomputing.value = true
  try {
    await apiRecompute(
      roundId.value,
      historyEditMode.value,
      currentSeasonCode.value ? `admin@${currentSeasonCode.value}` : 'admin',
    )
    await load()
    ElMessage.success('已重新计算')
  } catch (e) { ElMessage.error(e.message) } finally { recomputing.value = false }
}
function exportUrl() {
  if (!roundId.value) return
  window.open(apiExportAbyssTableUrl(roundId.value), '_blank')
}
onMounted(loadSeasons)
</script>

<style scoped>
/* 表头：列名 + 右侧独立排序按钮 */
.sort-head {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
}
.sort-head span { white-space: nowrap; }
.sort-btn {
  border: 1px solid #dcdfe6;
  background: #fff;
  color: #606266;
  border-radius: 4px;
  width: 30px;
  height: 24px;
  font-size: 14px;
  line-height: 1;
  padding: 0;
  cursor: pointer;
}
.sort-btn:hover { border-color: #409eff; color: #409eff; }
.sort-btn.active { background: #409eff; border-color: #409eff; color: #fff; }
</style>
