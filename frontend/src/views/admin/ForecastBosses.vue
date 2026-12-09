<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>赛季 Boss 名单</h2>
          <div class="sub">
            按规范名归并展示；别名不单独占行。只有 confirmed 且启用的记录参与匹配。
            <el-tag v-if="groupedScope === 'all'" type="warning" size="small" style="margin-left: 8px">全量视图（跨赛季）</el-tag>
          </div>
        </div>
        <div class="actions">
          <AutoSaveStatus
            :status="auto.status.value"
            :error="auto.error.value"
            :saved-at="auto.savedAt.value"
            @retry="auto.flush()"
          />
          <el-button type="primary" @click="openCreate">新增 Boss</el-button>
          <el-button :disabled="!selectedIds.length" @click="batchConfirm">批量确认</el-button>
          <el-button :disabled="!selectedIds.length" @click="batchDisable">批量停用</el-button>
          <el-button :disabled="selectedRows.length < 2" @click="openMergeForSelection">合并选中</el-button>
          <el-button :loading="rematching" @click="rematchAll">全量重匹配</el-button>
          <el-button :loading="loading" @click="loadBosses">刷新（以线上为准）</el-button>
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
      <div class="stats-note">统计基于当前筛选结果（按规范名归并）</div>

      <el-alert
        v-if="duplicates.length"
        type="warning"
        show-icon
        :closable="false"
        class="dup-alert"
        :title="`检测到 ${duplicates.length} 处疑似重复`"
      >
        <div v-for="(d, idx) in duplicates" :key="idx" class="tip">
          {{ duplicateText(d) }}
        </div>
        <div class="tip">不会自动合并；请在表格中展开明细确认后手动执行合并。</div>
      </el-alert>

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
          <el-tag :type="previewResult.match_type === 'unknown' ? 'info' : 'success'" size="small">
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

      <el-table
        :data="rows"
        row-key="group_key"
        border
        size="small"
        max-height="680"
        @selection-change="onSelectionChange"
      >
        <el-table-column type="selection" width="42" fixed />
        <el-table-column type="expand" width="40">
          <template #default="{ row }">
            <div class="expand">
              <div class="expand-block">
                <strong>出现明细</strong>
                <el-table :data="row.occurrences || []" size="small" border max-height="260">
                  <el-table-column label="赛季" prop="season_code" width="80" />
                  <el-table-column label="周次" prop="week_key" width="100" />
                  <el-table-column label="层" prop="layer" width="70" align="center" />
                  <el-table-column label="原始写法" prop="raw_name" min-width="180" />
                  <el-table-column label="匹配类型" width="140">
                    <template #default="{ row: o }">{{ matchLabel(o.match_type) }}</template>
                  </el-table-column>
                </el-table>
                <div v-if="!(row.occurrences || []).length" class="muted">未在战报中出现</div>
              </div>
              <div class="expand-block">
                <strong>名单来源行</strong>
                <el-table :data="row.source_rows || []" size="small" border>
                  <el-table-column label="ID" prop="id" width="60" />
                  <el-table-column label="规范名" prop="canonical_name" min-width="120" />
                  <el-table-column label="归属" prop="alias_of" width="110" />
                  <el-table-column label="状态" width="120">
                    <template #default="{ row: r }">
                      <el-select
                        v-model="r.status"
                        size="small"
                        @change="saveInline({ source_rows: [r], season_id: row.season_id }, { status: r.status })"
                      >
                        <el-option label="draft" value="draft" />
                        <el-option label="confirmed" value="confirmed" />
                        <el-option label="disabled" value="disabled" />
                      </el-select>
                    </template>
                  </el-table-column>
                  <el-table-column label="别名" min-width="160">
                    <template #default="{ row: r }">
                      <el-tag v-for="a in r.aliases || []" :key="a" size="small" effect="plain" class="alias-tag">{{ a }}</el-tag>
                      <span v-if="!(r.aliases || []).length" class="muted">—</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="高消耗" width="80" align="center">
                    <template #default="{ row: r }">{{ r.is_high_cost ? '是' : '否' }}</template>
                  </el-table-column>
                  <el-table-column label="备注（失焦保存）" min-width="160">
                    <template #default="{ row: r }">
                      <el-input
                        v-model="r.note"
                        size="small"
                        placeholder="失焦即保存"
                        @blur="saveInline({ source_rows: [r], season_id: row.season_id }, { note: r.note })"
                      />
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="110" align="center">
                    <template #default="{ row: r }">
                      <el-button link type="primary" @click="openEditSource(r, row)">编辑</el-button>
                      <el-button link type="danger" @click="removeRow(r, row)">删除</el-button>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="规范名" min-width="170" fixed>
          <template #default="{ row }">
            <div class="name-line">
              <strong>{{ row.canonical_name }}</strong>
              <el-tag size="small" type="info" effect="plain">{{ row.season_code }}</el-tag>
              <el-tag v-if="row.duplicate" size="small" type="danger">疑似重复</el-tag>
              <el-button v-if="row.duplicate" link type="warning" @click="openMergeForGroup(row)">合并重复</el-button>
            </div>
            <div v-for="reason in row.duplicate_reasons || []" :key="reason" class="dup-reason">{{ reason }}</div>
          </template>
        </el-table-column>
        <el-table-column label="别名" min-width="190">
          <template #default="{ row }">
            <el-tag v-for="a in row.aliases || []" :key="a" size="small" effect="plain" class="alias-tag">{{ a }}</el-tag>
            <span v-if="!(row.aliases || []).length" class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="出现过的赛季 / 轮次 / 层" min-width="230">
          <template #default="{ row }">
            <div v-for="o in row.occurrence_summary || []" :key="`${o.season_code}-${o.week_key}`" class="occ">
              {{ o.season_code }} {{ o.week_key }} · L{{ (o.layers || []).join(',') }}
              <span class="muted">（{{ (o.raw_names || []).length }} 种写法）</span>
            </div>
            <span v-if="!(row.occurrence_summary || []).length" class="muted">未在战报中出现</span>
          </template>
        </el-table-column>
        <el-table-column label="高消耗" width="100" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.is_high_cost" type="danger" size="small">高消耗</el-tag>
            <div v-if="row.is_high_cost" class="tip">{{ row.high_cost_status }}</div>
            <span v-else class="muted">否</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="130" align="center">
          <template #default="{ row }">
            <el-select v-model="row.status" size="small" @change="saveInline(row, { status: row.status })">
              <el-option label="draft" value="draft" />
              <el-option label="confirmed" value="confirmed" />
              <el-option label="disabled" value="disabled" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="来源" min-width="170" prop="source" show-overflow-tooltip />
        <el-table-column label="备注（失焦保存）" min-width="180">
          <template #default="{ row }">
            <el-input
              v-model="row.note"
              size="small"
              placeholder="失焦即保存"
              @blur="saveInline(row, { note: row.note })"
            />
          </template>
        </el-table-column>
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

    <el-dialog v-model="mergeVisible" title="合并 Boss 记录" width="760px">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="合并不会删除数据：保留行合并别名与高消耗标记，其余行标为 disabled；历史出现记录会自动聚合到保留行。"
      />
      <el-radio-group v-model="mergeKeepId" class="merge-list">
        <div v-for="c in mergeCandidates" :key="c.id" class="merge-row">
          <el-radio :value="c.id" :disabled="!!c.alias_of">保留</el-radio>
          <span class="merge-name">{{ c.canonical_name }}</span>
          <el-tag :type="statusType(c.status)" size="small">{{ c.status }}</el-tag>
          <span class="tip">ID {{ c.id }} · {{ c.season_code }}</span>
          <el-tag v-for="a in c.aliases || []" :key="a" size="small" effect="plain" class="alias-tag">{{ a }}</el-tag>
        </div>
      </el-radio-group>
      <div class="tip" v-if="mergeCandidates.length > 1">
        将把其余 {{ mergeCandidates.length - 1 }} 条记录并入 ID {{ mergeKeepId }}。
      </div>
      <template #footer>
        <el-button @click="mergeVisible = false">取消</el-button>
        <el-button type="danger" :loading="merging" @click="confirmMerge">确认合并</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiBatchConfirmSeasonBosses,
  apiCreateSeasonBoss,
  apiDeleteSeasonBoss,
  apiMergeSeasonBosses,
  apiRematchSeasonBosses,
  apiSeasonBossMatchPreview,
  apiSeasonBossesGrouped,
  apiSeasons,
  apiUpdateSeasonBoss,
} from '../../api'
import { useIdentityStore } from '../../stores/identity'
import AutoSaveStatus from '../../components/AutoSaveStatus.vue'
import { useAutoSave } from '../../composables/useAutoSave'

const identity = useIdentityStore()
const loading = ref(false)
const saving = ref(false)
const merging = ref(false)
const rematching = ref(false)
const previewing = ref(false)
const seasons = ref([])
const rows = ref([])
const duplicates = ref([])
const groupedScope = ref('season')
const stats = ref({ confirmed: 0, draft: 0, disabled: 0, total: 0 })
const seasonId = ref(null)
const status = ref('')
const keyword = ref('')
const selectedRows = ref([])
const previewName = ref('')
const previewResult = ref(null)
const dialogVisible = ref(false)
const mergeVisible = ref(false)
const mergeKeepId = ref(null)
const mergeCandidates = ref([])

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

const selectedIds = computed(() => {
  const ids = new Set()
  for (const row of selectedRows.value) {
    for (const id of row.row_ids || []) ids.add(id)
  }
  return [...ids]
})

const MATCH_LABELS = {
  canonical: '规范名',
  alias: '别名',
  canonical_stripped: '规范名（去备注）',
  alias_stripped: '别名（去备注）',
  unmatched: '未识别',
}
function matchLabel(value) {
  return MATCH_LABELS[value] || value || '—'
}

function duplicateText(d) {
  if (d.type === 'same_canonical') {
    return `${d.season_code || ''} 规范名「${d.name}」存在多条记录（ID ${(d.row_ids || []).join(', ')}）`
  }
  return `别名「${d.name}」同时归属：${(d.canonicals || []).join('、')}`
}

async function loadSeasons() {
  seasons.value = await apiSeasons()
  const active = seasons.value.find((s) => s.is_active) || seasons.value[0]
  if (active) form.season_id = active.id
}

async function loadBosses() {
  loading.value = true
  try {
    const data = await apiSeasonBossesGrouped({
      season_id: seasonId.value || undefined,
      status: status.value || undefined,
      keyword: keyword.value.trim() || undefined,
    })
    rows.value = (data.rows || []).map((row, idx) => ({ ...row, group_key: `${row.season_id}-${row.canonical_name}-${idx}` }))
    duplicates.value = data.duplicates || []
    groupedScope.value = data.scope || (seasonId.value ? 'season' : 'all')
    stats.value = data.stats || { confirmed: 0, draft: 0, disabled: 0, total: rows.value.length }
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

function openEditSource(source, group) {
  openEdit({
    ...source,
    season_id: group.season_id,
    canonical_name: source.canonical_name,
    aliases: source.aliases || [],
  })
}

function splitAliases(value) {
  return String(value || '')
    .split(/[\n,，;；|]+/)
    .map((x) => x.trim())
    .filter(Boolean)
}

let pendingJobs = []
let retryJobs = []

const auto = useAutoSave(async () => {
  const jobs = retryJobs.length ? retryJobs : pendingJobs.splice(0)
  retryJobs = []
  try {
    for (const job of jobs) await applyInline(job)
  } catch (e) {
    retryJobs = jobs
    throw e
  }
  await loadBosses()
})

function buildInlinePayload(source, group, patch) {
  return {
    season_id: source.season_id ?? group.season_id,
    canonical_name: source.canonical_name,
    aliases: source.aliases || [],
    status: source.status,
    alias_of: source.alias_of || null,
    is_high_cost: !!source.is_high_cost,
    high_cost_status: source.high_cost_status || 'draft',
    is_active: source.is_active !== false,
    note: source.note ?? null,
    confirmed_by: identity.label || 'admin',
    ...patch,
  }
}

async function applyInline({ group, patch }) {
  const sources = (group.source_rows && group.source_rows.length) ? group.source_rows : [group]
  for (const source of sources) {
    await apiUpdateSeasonBoss(source.id, buildInlinePayload(source, group, patch))
  }
}

function saveInline(group, patch) {
  pendingJobs.push({ group, patch })
  auto.flush()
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
    let result
    if (form.id) result = await apiUpdateSeasonBoss(form.id, payload)
    else result = await apiCreateSeasonBoss(payload)
    if (result?.rematch) {
      ElMessage.success(`已保存，已重新匹配 ${result.rematch.matched} 条历史记录`)
    } else {
      ElMessage.success('已保存')
    }
    dialogVisible.value = false
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    saving.value = false
  }
}

async function removeRow(row, group = null) {
  const name = row.canonical_name
  try {
    await ElMessageBox.confirm(`删除 Boss「${name}」？`, '确认删除', { type: 'warning' })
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
    const result = await apiBatchConfirmSeasonBosses({ ids: selectedIds.value, confirmed_by: identity.label || 'admin' })
    const matched = result?.rematch?.matched
    ElMessage.success(matched ? `已批量确认，重新匹配 ${matched} 条历史记录` : '已批量确认')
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
      await apiUpdateSeasonBoss(id, { status: 'disabled', rematch: false })
    }
    const result = await apiRematchSeasonBosses({})
    ElMessage.success(`已批量停用，已重新匹配 ${result.matched ?? 0} 条历史记录`)
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

function buildCandidates(groups) {
  const seen = new Set()
  const out = []
  for (const group of groups) {
    const seasonCode = group.season_code
    for (const source of group.source_rows || []) {
      if (seen.has(source.id)) continue
      seen.add(source.id)
      out.push({ ...source, season_code: seasonCode })
    }
  }
  return out
}

function openMergeForGroup(row) {
  mergeCandidates.value = buildCandidates([row])
  if (mergeCandidates.value.length < 2) {
    ElMessage.warning('该分组下没有可合并的重复行')
    return
  }
  mergeKeepId.value = row.keep_id || mergeCandidates.value[0].id
  mergeVisible.value = true
}

function openMergeForSelection() {
  if (selectedRows.value.length < 2) return
  if (new Set(selectedRows.value.map((r) => r.season_id)).size > 1) {
    ElMessage.warning('只能合并同一赛季的记录')
    return
  }
  mergeCandidates.value = buildCandidates(selectedRows.value)
  if (mergeCandidates.value.length < 2) return ElMessage.warning('没有可合并的记录')
  mergeKeepId.value = selectedRows.value[0].keep_id || mergeCandidates.value[0].id
  mergeVisible.value = true
}

async function confirmMerge() {
  const ids = mergeCandidates.value.map((c) => c.id).filter((id) => id !== mergeKeepId.value)
  if (!ids.length) return ElMessage.warning('请选择保留行以外的记录')
  merging.value = true
  try {
    const result = await apiMergeSeasonBosses({
      keep_id: mergeKeepId.value,
      merge_ids: ids,
      changed_by: identity.label || 'admin',
    })
    const matched = result?.rematch?.matched
    ElMessage.success(matched ? `已合并，已重新匹配 ${matched} 条历史记录` : '已合并')
    mergeVisible.value = false
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    merging.value = false
  }
}

async function rematchAll() {
  try {
    await ElMessageBox.confirm('重新匹配全部赛季的历史 Boss 记录？', '全量重匹配', { type: 'warning' })
  } catch {
    return
  }
  rematching.value = true
  try {
    const result = await apiRematchSeasonBosses({})
    ElMessage.success(`已重新匹配 ${result.matched} 条历史记录，未识别 ${result.unknown} 条`)
    await loadBosses()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    rematching.value = false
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
onBeforeUnmount(() => auto.reset())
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
.dup-alert { margin-bottom: 12px; }
.filters { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }
.preview { margin-bottom: 12px; background: #fafafa; }
.preview-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.preview-body { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.preview-result { margin-top: 10px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.preview-name { font-weight: 600; }
.name-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.dup-reason { color: #f56c6c; font-size: 12px; margin-top: 4px; }
.alias-tag { margin: 0 4px 4px 0; }
.occ { font-size: 12px; color: #606266; line-height: 1.7; }
.muted { color: #c0c4cc; font-size: 12px; }
.empty-tip { color: #909399; font-size: 13px; padding: 8px 0; }
.expand { padding: 8px 16px 16px; }
.expand-block { margin-bottom: 14px; }
.expand-block strong { display: block; margin-bottom: 8px; font-size: 13px; }
.merge-list { display: flex; flex-direction: column; gap: 8px; margin-top: 14px; }
.merge-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px; border: 1px solid #ebeef5; border-radius: 6px; }
.merge-name { font-weight: 600; }
</style>
