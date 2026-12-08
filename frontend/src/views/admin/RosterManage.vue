<template>
  <div>
    <el-card>
      <h2>成员管理</h2>
      <p class="tip">上传官方家族花名册 xlsx，系统按 UID 自动同步成员变动：
        新人自动按顺序填入 0-9 队（每队最多 10 人）；不在花名册的从花名册移除（后15名历史数据保留）。
        也可在此手动新增/删除/改昵称成员。</p>
      <el-form inline>
        <el-form-item>
          <el-button type="primary" :loading="loading" @click="triggerUpload">上传家族花名册 xlsx</el-button>
          <input ref="fileInput" type="file" accept=".xlsx" style="display:none" @change="onFile" />
        </el-form-item>
        <el-form-item>
          <el-button @click="openAdd">新增成员</el-button>
          <el-button @click="openImport">批量导入</el-button>
          <el-button @click="loadMembers">刷新</el-button>
        </el-form-item>
      </el-form>

      <el-alert v-if="result" :type="result.removed.length > 0 ? 'warning' : 'success'" :closable="false" show-icon style="margin: 12px 0">
        <div>花名册共 {{ result.total_in_roster }} 人 · 保留 {{ result.kept }} · 新增 {{ result.added.length }} · 移除 {{ result.removed.length }} · 昵称更新 {{ result.nickname_updated.length }}</div>
      </el-alert>

      <el-tabs v-if="result" v-model="activeTab" style="margin-top: 8px">
        <el-tab-pane :label="`新增 ${result.added.length}`" name="added">
          <el-table :data="result.added" border size="small">
            <el-table-column label="UID" prop="uid" width="140" />
            <el-table-column label="昵称" prop="nickname" />
            <el-table-column label="分配小队" width="120">
              <template #default="{ row }">
                <el-tag v-if="row.squad_no != null">第{{ row.squad_no }}队</el-tag>
                <el-tag v-else type="warning">未分配</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
        <el-tab-pane :label="`移除 ${result.removed.length}`" name="removed">
          <el-table :data="result.removed" border size="small">
            <el-table-column label="UID" prop="uid" width="140" />
            <el-table-column label="昵称" prop="nickname" />
          </el-table>
        </el-tab-pane>
        <el-tab-pane :label="`昵称更新 ${result.nickname_updated.length}`" name="nick">
          <el-table :data="result.nickname_updated" border size="small">
            <el-table-column label="UID" prop="uid" width="140" />
            <el-table-column label="原昵称" prop="old" />
            <el-table-column label="新昵称" prop="new" />
          </el-table>
        </el-tab-pane>
      </el-tabs>

      <h3 style="margin-top: 20px">当前花名册（{{ members.length }} 人）</h3>
      <el-table :data="members" border size="small">
        <el-table-column label="UID" prop="uid" width="140" />
        <el-table-column label="昵称" prop="current_nickname" />
        <el-table-column label="小队" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.squad_no != null">第{{ row.squad_no }}队</el-tag>
            <el-tag v-else type="warning">未分配</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="序号" width="80">
          <template #default="{ row }">{{ row.squad_no != null && row.seq_no != null ? `${row.squad_no}.${row.seq_no}` : '无' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="200">
          <template #default="{ row }">
            <el-button size="small" @click="openEdit(row)">改昵称</el-button>
            <el-button size="small" type="danger" @click="del(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="addVisible" title="新增成员" width="480px">
      <el-form label-width="80px">
        <el-form-item label="UID"><el-input v-model="addForm.uid" /></el-form-item>
        <el-form-item label="昵称"><el-input v-model="addForm.current_nickname" /></el-form-item>
        <el-form-item label="小队">
          <el-select v-model="addForm.squad_id" placeholder="选小队（可留空）" clearable style="width: 100%">
            <el-option v-for="s in squads" :key="s.id" :label="`第${s.squad_no}队`" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="序号"><el-input-number v-model="addForm.seq_no" :min="0" :max="9" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addVisible = false">取消</el-button>
        <el-button type="primary" @click="doAdd">保存</el-button>
      </template>
    </el-dialog>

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

    <el-dialog v-model="importVisible" title="批量导入成员" width="640px">
      <p style="color:#909399;font-size:13px">每行一条，格式：UID 昵称（空格分隔），或：UID,昵称。选择目标小队后导入。</p>
      <el-form label-width="80px">
        <el-form-item label="小队">
          <el-select v-model="importForm.squad_no" style="width: 200px">
            <el-option v-for="n in 10" :key="n" :label="`第${n-1}队`" :value="n-1" />
          </el-select>
        </el-form-item>
        <el-form-item label="文本">
          <el-input v-model="importForm.text" type="textarea" :rows="10" placeholder="200135529 月孤行&#10;415494203,এ᭄忆梦໊࿐" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="importVisible = false">取消</el-button>
        <el-button type="primary" :loading="importLoading" @click="doImport">导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { apiSyncRoster, apiListMembers, apiListSquads, apiCreateMember, apiUpdateMember, apiDeleteMember, apiImportMembers } from '../../api'

const loading = ref(false)
const fileInput = ref(null)
const result = ref(null)
const activeTab = ref('added')
const members = ref([])
const squads = ref([])

const addVisible = ref(false)
const addForm = reactive({ uid: '', current_nickname: '', squad_id: null, seq_no: 0 })
const editVisible = ref(false)
const editForm = reactive({ id: 0, uid: '', current_nickname: '' })
const importVisible = ref(false)
const importForm = reactive({ squad_no: 0, text: '' })
const importLoading = ref(false)

function triggerUpload() { fileInput.value?.click() }
async function onFile(e) {
  const f = e.target.files?.[0]
  if (!f) return
  loading.value = true
  try {
    result.value = await apiSyncRoster(f)
    ElMessage.success(`同步完成：新增 ${result.value.added.length}，移除 ${result.value.removed.length}`)
    await loadMembers()
  } catch (err) {
    ElMessage.error(err.message)
  } finally {
    loading.value = false
    e.target.value = ''
  }
}

async function loadMembers() {
  members.value = await apiListMembers()
}
async function loadSquads() {
  squads.value = await apiListSquads()
}

function openAdd() { Object.assign(addForm, { uid: '', current_nickname: '', squad_id: null, seq_no: 0 }); addVisible.value = true }
async function doAdd() {
  try {
    await apiCreateMember({ uid: Number(addForm.uid), current_nickname: addForm.current_nickname, squad_id: addForm.squad_id, seq_no: addForm.squad_id != null ? addForm.seq_no : null })
    ElMessage.success('已新增')
    addVisible.value = false
    loadMembers()
  } catch (e) { ElMessage.error(e.message) }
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
async function del(row) {
  await ElMessageBox.confirm(`从花名册彻底删除 ${row.current_nickname}(${row.uid})？（后15名历史数据保留）`, '确认', { type: 'warning' })
  try {
    await apiDeleteMember(row.id)
    ElMessage.success('已删除')
    loadMembers()
  } catch (e) { ElMessage.error(e.message) }
}
function openImport() { importForm.text = ''; importVisible.value = true }
async function doImport() {
  importLoading.value = true
  try {
    const lines = importForm.text.split(/\r?\n/).map(s => s.trim()).filter(Boolean)
    const ms = lines.map(line => {
      const m = line.includes(',') ? line.split(',') : line.split(/\s+/)
      return { uid: Number(m[0].trim()), current_nickname: m.slice(1).join(m.includes(',') ? ',' : ' ').trim() }
    }).filter(x => x.uid && x.current_nickname)
    const r = await apiImportMembers({ squad_no: importForm.squad_no, members: ms })
    ElMessage.success(`导入成功 ${r.created} 个；跳过 ${r.skipped.length} 个`)
    importVisible.value = false
    loadMembers()
  } catch (e) { ElMessage.error(e.message) } finally { importLoading.value = false }
}

onMounted(() => { loadSquads(); loadMembers() })
</script>

<style scoped>
.tip { color: #909399; font-size: 13px; line-height: 1.6; }
</style>
