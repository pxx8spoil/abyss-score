<template>
  <div>
    <el-card>
      <h2>小队管理</h2>

      <el-form inline label-width="64px">
        <el-form-item label="赛季">
          <el-select v-model="seasonId" @change="loadRounds" style="width: 140px">
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="轮次">
          <el-select v-model="roundId" @change="onRoundChange" style="width: 240px">
            <el-option v-for="r in rounds" :key="r.id" :label="`${r.round_date} (${r.week_key})`" :value="r.id" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saveLoading" @click="saveRoster" :disabled="!roundId">保存本周小队</el-button>
          <el-tag v-if="status" :type="status.saved ? 'success' : 'info'" effect="plain">
            {{ status.saved ? '本周小队已保存' : '尚未保存' }}
          </el-tag>
        </el-form-item>
      </el-form>

      <el-alert
        :title="status && (status.new_count + status.moved_count)
          ? `本周相对上周：新入小队 ${status.new_count} 人，调整小队 ${status.moved_count} 人（导出图片时黄色高亮）`
          : '本周相对上周无人事变动（或还没有上周基线）'"
        :type="status && (status.new_count + status.moved_count) ? 'warning' : 'info'"
        :closable="false" show-icon style="margin-bottom: 12px">
        <template v-if="status && (status.new_count + status.moved_count)">
          <div v-if="status.new_members.length" style="font-size:13px">
            新入：{{ status.new_members.slice(0, 12).map(m => `${m.nickname}(第${m.squad_no}队)`).join('、') }}
            <span v-if="status.new_members.length > 12"> 等{{ status.new_members.length }}人</span>
          </div>
          <div v-if="status.moved_members.length" style="font-size:13px">
            调队：{{ status.moved_members.slice(0, 12).map(m => `${m.nickname}(第${m.from_squad_no}队→第${m.squad_no}队)`).join('、') }}
            <span v-if="status.moved_members.length > 12"> 等{{ status.moved_members.length }}人</span>
          </div>
          <div style="font-size:12px;color:#909399;margin-top:4px">
            提示：保存后若继续手动调队，变动仍会实时高亮；下一周保存后，本周的高亮自动取消。
          </div>
        </template>
      </el-alert>

      <el-row :gutter="16" class="stack-cols">
        <el-col :span="5">
          <el-select v-model="filterSquad" placeholder="按小队筛选" clearable @change="loadMembers" style="width: 100%">
            <el-option v-for="n in 10" :key="n" :label="`第${n-1}队`" :value="n-1" />
          </el-select>
        </el-col>
        <el-col :span="6">
          <el-input v-model="searchText" placeholder="搜索昵称（模糊匹配）" clearable style="width: 100%" />
        </el-col>
        <el-col :span="13" style="text-align: right">
          <el-button @click="exportImage" :disabled="!roundId">导出图片</el-button>
          <el-button @click="exportCsv">导出CSV</el-button>
          <el-button @click="refreshAll">刷新</el-button>
        </el-col>
      </el-row>
      <el-table :data="filteredMembers" style="margin-top: 12px" border :row-class-name="rowClass">
        <el-table-column label="UID" prop="uid" width="140" />
        <el-table-column label="昵称" width="260">
          <template #default="{ row }">
            <span v-if="row.is_captain" style="color:#e6a23c;font-weight:bold;">★ </span>
            {{ row.current_nickname }}
            <el-tag v-if="changeType(row.uid) === 'new'" type="warning" size="small" effect="dark" style="margin-left:6px">新入</el-tag>
            <el-tag v-else-if="changeType(row.uid) === 'moved'" type="warning" size="small" effect="plain" style="margin-left:6px">调队</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="小队" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.squad_no != null">第{{ row.squad_no }}队</el-tag>
            <el-tag v-else type="warning">未分配</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="序号" width="80">
          <template #default="{ row }">{{ row.squad_no != null && row.seq_no != null ? `${row.squad_no}.${row.seq_no}` : '-' }}</template>
        </el-table-column>
        <el-table-column label="队长" width="80" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.is_captain" type="warning" effect="dark">队长</el-tag>
            <span v-else style="color:#c0c4cc">-</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="320">
          <template #default="{ row }">
            <el-select v-model="row.squad_no" placeholder="分配小队" size="small" style="width: 110px" @change="(v) => assignSquad(row, v)">
              <el-option v-for="n in 10" :key="n" :label="`第${n-1}队`" :value="n-1" />
            </el-select>
            <el-button size="small" @click="openEdit(row)">改昵称</el-button>
            <el-button v-if="row.is_captain" size="small" type="info" @click="unsetCaptain(row)">取消队长</el-button>
            <el-button v-else-if="row.squad_no != null" size="small" type="success" @click="setCaptain(row)">设为队长</el-button>
            <el-button size="small" type="warning" @click="removeFromSquad(row)">移出小队</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="editVisible" title="修改昵称" width="420px">
      <el-form label-width="80px">
        <el-form-item label="UID">{{ editForm.uid }}</el-form-item>
        <el-form-item label="新昵称"><el-input v-model="editForm.current_nickname" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="doEdit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiSeasons, apiRounds, apiListMembers, apiUpdateMember, apiAssignSquad,
  apiRemoveFromSquad, apiSetCaptain, apiUnsetCaptain,
  apiExportSquadsCsvUrl, apiExportSquadImageUrl,
  apiSaveSquadRoster, apiSquadRosterStatus,
} from '../../api'

const seasons = ref([])
const seasonId = ref(null)
const rounds = ref([])
const roundId = ref(null)

const filterSquad = ref(null)
const searchText = ref('')
const members = ref([])
const status = ref(null)
const saveLoading = ref(false)

const filteredMembers = computed(() => {
  const q = searchText.value.trim().toLowerCase()
  if (!q) return members.value
  return members.value.filter(m => (m.current_nickname || '').toLowerCase().includes(q))
})

const editVisible = ref(false)
const editForm = reactive({ id: 0, uid: '', current_nickname: '' })

function changeType(uid) {
  return status.value?.changes?.[String(uid)] || ''
}
function rowClass({ row }) {
  const t = changeType(row.uid)
  if (t === 'new') return 'hl-change'
  if (t === 'moved') return 'hl-change'
  return ''
}

async function loadSeasons() {
  seasons.value = await apiSeasons()
  if (seasons.value.length) { seasonId.value = seasons.value[0].id; await loadRounds() }
}
async function loadRounds() {
  if (!seasonId.value) return
  rounds.value = await apiRounds(seasonId.value)
  if (rounds.value.length) { roundId.value = rounds.value[0].id } else { roundId.value = null }
  await refreshAll()
}
async function onRoundChange() { await refreshAll() }
async function refreshAll() {
  await Promise.all([loadMembers(), loadStatus()])
}
async function loadMembers() {
  members.value = await apiListMembers(filterSquad.value ?? undefined)
}
async function loadStatus() {
  if (!roundId.value) { status.value = null; return }
  try { status.value = await apiSquadRosterStatus(roundId.value) }
  catch { status.value = null }
}

async function saveRoster() {
  const rnd = rounds.value.find(r => r.id === roundId.value)
  await ElMessageBox.confirm(
    `确认把当前小队名单保存为「${rnd?.week_key || ''}（${rnd?.round_date || ''}）」的周快照？\n` +
    `保存后即作为下一周比对基线；本周新入/调队成员会在导出图片中黄色高亮，下一周自动取消。`,
    '保存本周小队',
    { type: 'warning', confirmButtonText: '确认保存', cancelButtonText: '取消' }
  )
  saveLoading.value = true
  try {
    const r = await apiSaveSquadRoster(roundId.value)
    ElMessage.success(`已保存 ${r.saved} 人：新入 ${r.new_count} 人，调队 ${r.moved_count} 人`)
    await loadStatus()
  } catch (e) { ElMessage.error(e.message) } finally { saveLoading.value = false }
}

function openEdit(row) { Object.assign(editForm, { id: row.id, uid: row.uid, current_nickname: row.current_nickname }); editVisible.value = true }
async function doEdit() {
  try {
    await apiUpdateMember(editForm.id, { current_nickname: editForm.current_nickname })
    ElMessage.success('已更新')
    editVisible.value = false
    loadMembers()
  } catch (e) { ElMessage.error(e.message) }
}
async function removeFromSquad(row) {
  await ElMessageBox.confirm(`将 ${row.current_nickname}(${row.uid}) 移出当前小队？（不从花名册删除）`, '确认', { type: 'warning' })
  try {
    await apiRemoveFromSquad(row.id)
    ElMessage.success('已移出小队')
    await refreshAll()
  } catch (e) { ElMessage.error(e.message) }
}
async function assignSquad(row, squadNo) {
  try {
    await apiAssignSquad(row.id, squadNo)
    ElMessage.success('已分配')
    await refreshAll()
  } catch (e) { ElMessage.error(e.message) }
}
async function setCaptain(row) {
  try {
    await apiSetCaptain(row.id)
    ElMessage.success(`${row.current_nickname} 已设为队长`)
    loadMembers()
  } catch (e) { ElMessage.error(e.message) }
}
async function unsetCaptain(row) {
  await ElMessageBox.confirm(`取消 ${row.current_nickname} 的队长标记？`, '确认', { type: 'warning' })
  try {
    await apiUnsetCaptain(row.id)
    ElMessage.success('已取消队长')
    loadMembers()
  } catch (e) { ElMessage.error(e.message) }
}
function exportImage() { window.open(apiExportSquadImageUrl(roundId.value), '_blank') }
function exportCsv() { window.open(apiExportSquadsCsvUrl(), '_blank') }

onMounted(() => { loadSeasons() })
</script>

<style scoped>
:deep(.el-table .hl-change td) {
  background-color: #ffe678 !important;
}
</style>
