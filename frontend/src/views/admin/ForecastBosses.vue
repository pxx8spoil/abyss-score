<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>赛季 Boss 名单</h2>
          <div class="sub">只有 confirmed 且启用的记录参与匹配；draft 只做预览提示，disabled 不参与。</div>
        </div>
        <div class="actions">
          <el-button type="primary" @click="openCreate">新增 Boss</el-button>
          <el-button :disabled="!selectedIds.length" @click="batchConfirm">批量确认</el-button>
          <el-button :disabled="!selectedIds.length" @click="batchDisable">批量停用</el-button>
        </div>
      </div>

      <el-row :gutter="12" class="stats">
        <el-col :xs="8" :sm="8">
          <div class="stat confirmed"><div class="label">confirmed</div><div class="value">{{ stats.confirmed }}</div></div>
        </el-col>
        <el-col :xs="8" :sm="8">
          <div class="stat draft"><div class="label">draft</div><div class="value">{{ stats.draft }}</div></div>
        </el-col>
        <el-col :xs="8" :sm="8">
          <div class="stat disabled"><div class="label">disabled</div><div class="value">{{ stats.disabled }}</div></div>
        </el-col>
      </el-row>
      <div class="stats-note">统计基于当前筛选结果</div>

      <div class="filters">
        <el-select v-model="seasonId" placeholder="全部赛季" clearable style="width: 150px" @change="loadBosses">
          <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
        </el-select>
        <el-select v-model="status" placeholder="全部状态" clearable style="width: 140px" @change="loadBosses">
          <el-option label="draft" value="draft" />
          <el-option label="confirmed" value="confirmed" />
          <el-option label="disabled" value="disabled" />
        </el-select>
        <el-input v-model="keyword" placeholder="搜索规范名 / 别名" clearable style="width: 240px" @keyup.enter="loadBosses" />
        <el-button @click="loadBosses">搜索</el-button>
        <el-button text @click="resetFilters">重置</el-button>
      </div>

      <el-card shadow="never" class="preview">
        <div class="preview-head">
          <strong>匹配预览</strong>
          <span class="tip">输入一段 Boss 原文，确认别名是否够用（使用当前筛选赛季或默认活跃赛季）</span>
        </div>
        <div class="preview-body">
          <el-input v-model="previewName" placeholder="例如：优子（未翻车队伍速2）" style="max-width: 420px" @keyup.enter="runPreview" />
          <el-button type="primary" plain :loading="previewing" @click="runPreview">预览匹配</el-button>
        </div>
        <div v-if="previewResult" class="preview-result">
          <el-tag :type="previewResult.match_type === 'none' ? 'info' : 'success'" size="small">
            {{ previewResult.match_type || 'none' }}
          </el-tag>
          <span class="preview-name">{{ previewResult.canonical || '未匹配' }}</span>
          <span class="tip">score {{ previewResult.score ?? '—' }}</span>
          <span v-if="previewResult.note" class="tip">· {{ previewResult.note }}</span>
          <div v-if="(previewResult.draft_candidates || []).length" class="tip">
            draft 候选：{{ (previewResult.draft_candidates || []).map((d) => typeof d === 'string' ? d : (d.canonical_name || d.name || d.canonical)).join('、') }}
          </div>
        </div>
      </el-card>

      <el-table :data="rows" border size="small" max-height="620" @selection-change="onSelectionChange">
        <el-table-column type="selection" width="42" fixed />
        <el-table-column label="规范名" min-width="150" fixed>
          <template #default="{ row }">
            <div>{{ row.canonical_name }}</div>
            <el-tag v-if="row.alias_of" size="small" type="info" effect="plain">别名 → {{ row.alias_of }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="别名 / 原始写法" min-width="200">
          <template #default="{ row }">
            <el-tag v-for="a in row.aliases || []" :key="a" size="small" effect="plain" class="alias-tag">{{ a }}</el-tag>
            <span v-if="!(row.aliases || []).length" class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="出现过的赛季 / 轮次 / 层" min-width="240">
          <template #default="{ row }">
            <div v-for="o in row.occurrences || []" :key="`${o.season_code}-${o.week_key}`" class="occ">
              {{ o.season_code }} {{ o.week_key }} · L{{ (o.layers || []).join(',') }}
            </div>
            <span v-if="!(row.occurrences || []).length" class="muted">未在战报中出现</span>
          </template>
        </el-table-column>
        <el-table-column label="高消耗" width="110" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.is_high_cost" type="danger" size="small">高消耗</el-tag>
            <div v-if="row.is_high_cost" class="tip">{{ row.high_cost_status }}</div>
            <span v-else class="muted">否</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="来源" min-width="180" prop="source" show-overflow-tooltip />
        <el-table-column label="备注" min-width="140" prop="note" show-overflow-tooltip />
        <el-table-column label="操作" width="120" fixed="right" align="center">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" @click="removeRow(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!rows.length && !loading" class="empty-tip">没有符合条件的 Boss 记录。</div>
    </el-card>

    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑 Boss' : '新增 Boss'" width="560px">
      <el-form :model="form" label-width="110px">
        <el-form-item label="赛季" required>
          <el-select v-model="form.season_id" style="width: 100%">
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="规范名" required>
          <el-input v-model="form.canonical_name" maxlength="64" />
        </el-form-item>
        <el-form-item label="别名 / 写法">
          <el-input v-model="form.aliases" type="textarea" :rows="3" placeholder="逗号、分号或换行分隔" />
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="form.status" style="width: 100%">
            <el-option label="draft" value="draft" />
            <el-option label="confirmed" value="confirmed" />
            <el-option label="disabled" value="disabled" />
          </el-select>
        </el-form-item>
        <el-form-item label="高消耗">
          <el-switch v-model="form.is_high_cost" />
          <el-select v-model="form.high_cost_status" style="width: 130px; margin-left: 12px" :disabled="!form.is_high_cost">
            <el-option label="draft" value="draft" />
            <el-option label="confirmed" value="confirmed" />
            <el-option label="disabled" value="disabled" />
          </el-select>
        </el-form-item>
        <el-form-item label="别名归属">
          <el-input v-model="form.alias_of" placeholder="可选；本行是别名时填写指向的规范名" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.is_active" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.note" type="textarea" :rows="2" maxlength="255" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveForm">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiBatchConfirmSeasonBosses,
  apiCreateSeasonBoss,
  apiDeleteSeasonBoss,
  apiSeasonBossMatchPreview,
  apiSeasonBosses,
  apiSeasons,
  apiUpdateSeasonBoss,
} from '../../api'
import { useIdentityStore } from '../../stores/identity'

const identity = useIdentityStore()
const loading = ref(false)
const saving = ref(false)
const previewing = ref(false)
const seasons = ref([])
const rows = ref([])
const seasonId = ref(null)
const status = ref('')
const keyword = ref('')
const selectedRows = ref([])
const previewName = ref('')
const previewResult = ref(null)
const dialogVisible = ref(false)

const emptyForm = () => ({
  id: null,
  season_id: null,
  canonical_name: '',
  aliases: '',
  status: 'draft',
  alias_of: '',
  is_high_cost: false,
  high_cost_status: 'draft',
  is_active: true,
  note: '',
})
const form = reactive(emptyForm())

const selectedIds = computed(() => selectedRows.value.map((r) => r.id))
const stats = computed(() => ({
  confirmed: rows.value.filter((r) => r.status === 'confirmed').length,
  draft: rows.value.filter((r) => r.status === 'draft').length,
  disabled: rows.value.filter((r) => r.status === 'disabled').length,
}))

async function loadSeasons() {
  seasons.value = await apiSeasons()
  const active = seasons.value.find((s) => s.is_active) || seasons.value[0]
  if (active) form.season_id = active.id
}

async function loadBosses() {
  loading.value = true
  try {
    rows.value = await apiSeasonBosses({
      season_id: seasonId.value || undefined,
      status: status.value || undefined,
      keyword: keyword.value.trim() || undefined,
    })
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

function resetFilters() {
  seasonId.value = null
  status.value = ''
  keyword.value = ''
  loadBosses()
}

function onSelectionChange(selection) {
  selectedRows.value = selection
}

function statusType(value) {
  return { confirmed: 'success', draft: 'warning', disabled: 'info' }[value] || 'info'
}

function openCreate() {
  Object.assign(form, emptyForm())
  const active = seasons.value.find((s) => s.is_active) || seasons.value[0]
  form.season_id = seasonId.value || active?.id || null
  dialogVisible.value = true
}

function openEdit(row) {
  Object.assign(form, {
    ...emptyForm(),
    id: row.id,
    season_id: row.season_id,
    canonical_name: row.canonical_name,
    aliases: (row.aliases || []).join(', '),
    status: row.status,
    alias_of: row.alias_of || '',
    is_high_cost: !!row.is_high_cost,
    high_cost_status: row.high_cost_status || 'draft',
    is_active: row.is_active !== false,
    note: row.note || '',
  })
  dialogVisible.value = true
}

function splitAliases(value) {
  return String(value || '')
    .split(/[\n,，;；|]+/)
    .map((x) => x.trim())
    .filter(Boolean)
}

async function saveForm() {
  if (!form.season_id) return ElMessage.warning('请选择赛季')
  if (!form.canonical_name.trim()) return ElMessage.warning('规范名不能为空')
  saving.value = true
  try {
    const payload = {
      season_id: form.season_id,
      canonical_name: form.canonical_name.trim(),
      aliases: splitAliases(form.aliases),
      status: form.status,
      alias_of: form.alias_of.trim() || null,
      is_high_cost: form.is_high_cost,
      high_cost_status: form.high_cost_status,
      is_active: form.is_active,
      note: form.note || null,
      confirmed_by: identity.label || 'admin',
    }
    if (form.id) await apiUpdateSeasonBoss(form.id, payload)
    else await apiCreateSeasonBoss(payload)
    ElMessage.success('已保存')
    dialogVisible.value = false
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    saving.value = false
  }
}

async function removeRow(row) {
  try {
    await ElMessageBox.confirm(`删除 Boss「${row.canonical_name}」？`, '确认删除', { type: 'warning' })
  } catch {
    return
  }
  try {
    await apiDeleteSeasonBoss(row.id)
    ElMessage.success('已删除')
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function batchConfirm() {
  try {
    await apiBatchConfirmSeasonBosses({ ids: selectedIds.value, confirmed_by: identity.label || 'admin' })
    ElMessage.success('已批量确认')
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function batchDisable() {
  try {
    await ElMessageBox.confirm(`停用选中的 ${selectedIds.value.length} 条 Boss 记录？`, '确认停用', { type: 'warning' })
  } catch {
    return
  }
  try {
    for (const id of selectedIds.value) {
      await apiUpdateSeasonBoss(id, { status: 'disabled' })
    }
    ElMessage.success('已批量停用')
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function runPreview() {
  if (!previewName.value.trim()) return ElMessage.warning('请输入 Boss 原文')
  const active = seasons.value.find((s) => s.is_active) || seasons.value[0]
  const sid = seasonId.value || active?.id
  if (!sid) return ElMessage.warning('请先选择赛季')
  previewing.value = true
  try {
    previewResult.value = await apiSeasonBossMatchPreview(previewName.value.trim(), sid)
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    previewing.value = false
  }
}

onMounted(async () => {
  try {
    await loadSeasons()
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  }
})
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { margin: 0; }
.sub, .tip { color: #909399; font-size: 12px; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
.stats { margin-top: 12px; }
.stat { border-radius: 6px; padding: 12px; background: #f5f7fa; }
.stat .label { color: #909399; font-size: 12px; }
.stat .value { font-size: 24px; font-weight: 600; margin-top: 4px; }
.stat.confirmed .value { color: #67c23a; }
.stat.draft .value { color: #e6a23c; }
.stat.disabled .value { color: #909399; }
.stats-note { color: #c0c4cc; font-size: 12px; margin: 4px 0 12px; }
.filters { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }
.preview { margin-bottom: 12px; background: #fafafa; }
.preview-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.preview-body { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.preview-result { margin-top: 10px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.preview-name { font-weight: 600; }
.alias-tag { margin: 0 4px 4px 0; }
.occ { font-size: 12px; color: #606266; line-height: 1.7; }
.muted { color: #c0c4cc; font-size: 12px; }
.empty-tip { color: #909399; font-size: 13px; padding: 8px 0; }
</style>
