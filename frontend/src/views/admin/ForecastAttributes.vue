<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>属性配置</h2>
          <div class="sub">top1/top2 名单、别名写法、后缀归一、分值分档与同等级放宽；保存后下次推断立即生效。</div>
        </div>
        <div class="actions">
          <AutoSaveStatus
            :status="auto.status.value"
            :error="auto.error.value"
            :saved-at="auto.savedAt.value"
            @retry="auto.flush()"
          />
          <el-button :loading="loading" @click="load">重新加载</el-button>
          <el-button @click="fillDefaults">填入默认值</el-button>
          <el-button type="primary" :loading="saving" @click="save">保存配置</el-button>
        </div>
      </div>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="block"
        title="属性解析顺序"
      >
        <div>先按后缀规则去掉「强化 / ·强化 / 强化版」等写法，再查别名得到规范属性；分值制下按 top1=3 分、top2=1 分求和落档。</div>
        <div class="tip">规范名是参与匹配的标准写法，别名是历史数据里出现过的其它写法；任一别名命中即归到该规范名。</div>
      </el-alert>

      <h3>top1 属性</h3>
      <div class="tier-box">
        <div class="attr-head">
          <span class="name-col">规范名</span>
          <span class="alias-col">别名</span>
          <span class="op-col">操作</span>
        </div>
        <div v-for="(item, idx) in form.top1" :key="`top1-${idx}`" class="attr-row">
          <el-input v-model="item.name" placeholder="规范属性名，例如：愈战愈勇" class="name-input" />
          <div class="alias-box alias-input">
            <el-tag
              v-for="(alias, ai) in item.aliases"
              :key="alias"
              size="small"
              closable
              @close="removeAlias(item, ai)"
            >{{ alias }}</el-tag>
            <el-input
              v-model="item.aliasInput"
              size="small"
              class="alias-new"
              placeholder="输入别名，回车添加"
              @keydown.enter.prevent="commitAlias(item)"
              @blur="commitAlias(item)"
              @paste="onAliasPaste($event, item)"
            />
          </div>
          <el-button link type="danger" :disabled="form.top1.length <= 1" @click="removeAttr('top1', idx)">删除</el-button>
        </div>
        <el-button size="small" plain @click="addAttr('top1')">+ 添加 top1 属性</el-button>
      </div>

      <h3>top2 属性</h3>
      <div class="tier-box">
        <div class="attr-head">
          <span class="name-col">规范名</span>
          <span class="alias-col">别名</span>
          <span class="op-col">操作</span>
        </div>
        <div v-for="(item, idx) in form.top2" :key="`top2-${idx}`" class="attr-row">
          <el-input v-model="item.name" placeholder="规范属性名，例如：雷系" class="name-input" />
          <div class="alias-box alias-input">
            <el-tag
              v-for="(alias, ai) in item.aliases"
              :key="alias"
              size="small"
              closable
              @close="removeAlias(item, ai)"
            >{{ alias }}</el-tag>
            <el-input
              v-model="item.aliasInput"
              size="small"
              class="alias-new"
              placeholder="输入别名，回车添加"
              @keydown.enter.prevent="commitAlias(item)"
              @blur="commitAlias(item)"
              @paste="onAliasPaste($event, item)"
            />
          </div>
          <el-button link type="danger" :disabled="form.top2.length <= 1" @click="removeAttr('top2', idx)">删除</el-button>
        </div>
        <el-button size="small" plain @click="addAttr('top2')">+ 添加 top2 属性</el-button>
      </div>

      <h3>后缀归一规则</h3>
      <el-form label-width="160px" class="form">
        <el-form-item label="后缀列表">
          <el-input v-model="form.suffix_rules" placeholder="强化, ·强化, 强化版" />
          <div class="tip">逗号分隔；命中后缀会去掉后再查别名，例如「风系强化」→「风系」。</div>
        </el-form-item>
      </el-form>

      <h3>等级方案</h3>
      <el-form label-width="160px" class="form">
        <el-form-item label="等级方案">
          <el-select v-model="form.level_scheme" style="width: 260px" @change="auto.flush()">
            <el-option label="旧方案（三档：top1 / top2 / other）" value="legacy" />
            <el-option label="分值制（SS+ / SS / S / A / B / C / D）" value="multi_tier" />
          </el-select>
          <div class="tip">旧方案仅有三档；分值制按 top1 / top2 数量加权求和，任意组件组合都能落档；游戏最多 3 个属性，分值上限 7。</div>
        </el-form-item>
        <el-form-item label="top2 折算 top1">
          <el-switch v-model="form.fold_top2_enabled" active-text="启用" inactive-text="关闭" @change="auto.flush()" />
          <el-select v-model="form.threshold" style="width: 220px; margin-left: 12px" :disabled="!form.fold_top2_enabled" @change="auto.flush()">
            <el-option label="3 个及以上 top2 → top1" :value="3" />
            <el-option label="2 个及以上 top2 → top1" :value="2" />
            <el-option label="1 个 top2 → top1" :value="1" />
          </el-select>
          <div class="tip">旧规则仅对旧方案生效，默认关闭；分值制已把「3 个 top2」表达为 A 档，不需要折算。</div>
        </el-form-item>
        <el-form-item label="分值权重">
          <span class="tip">1 个 top1 =</span>
          <el-input-number v-model="form.top1_score" :min="1" :max="10" size="small" style="margin: 0 6px" />
          <span class="tip">分；1 个 top2 =</span>
          <el-input-number v-model="form.top2_score" :min="1" :max="10" size="small" style="margin: 0 6px" />
          <span class="tip">分；其它属性 0 分。</span>
        </el-form-item>
        <el-form-item label="同等级最小样本数">
          <el-input-number v-model="form.min_samples_per_tier" :min="1" :max="100" />
          <div class="tip">窗口内样本仍不足时按 rank 继续逐档放宽，并把放宽档数写入推断结果与警告。</div>
        </el-form-item>
        <el-form-item label="样本池窗口">
          <el-select v-model="form.level_window_default" style="width: 260px" @change="auto.flush()">
            <el-option label="0：严格同档" :value="0" />
            <el-option label="1：上下各一档（默认）" :value="1" />
            <el-option label="2：上下各两档" :value="2" />
          </el-select>
          <div class="tip">分值制默认纳入目标档 ±N 档；样本等权，不额外按距离加权。legacy 方案恒为严格同档。</div>
        </el-form-item>
      </el-form>

      <h3>分档规则（按分值区间）</h3>
      <el-table :data="form.tier_rules" border size="small" class="tier-table">
        <el-table-column label="等级名称" width="150">
          <template #default="{ row }">
            <el-input v-model="row.name" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="rank" width="110">
          <template #default="{ row }">
            <el-input-number v-model="row.rank" :min="0" :max="99" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="分值下限" width="130">
          <template #default="{ row }">
            <el-input-number v-model="row.score_min" :min="0" :max="99" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="分值上限" width="130">
          <template #default="{ row }">
            <el-input-number v-model="row.score_max" :min="0" :max="999" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="兜底档" width="90" align="center">
          <template #default="{ row }">
            <el-switch v-model="row.fallback" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="220">
          <template #default="{ row }">{{ ruleHint(row) }}</template>
        </el-table-column>
      </el-table>
      <div class="tip" style="margin-top: 6px">
        默认分档：SS+ ≥6 分（2 top1，或 2 top1 + 1 top2）；SS=5；S=4；A=3；B=2；C=1；D=0（兜底）。
      </div>

      <h3>试算</h3>
      <el-card shadow="never" class="trial">
        <div class="trial-body">
          <el-input
            v-model="trialRaw"
            placeholder="例如：雷+水+风 或 风系强化 水系强化"
            style="max-width: 460px"
            @keyup.enter="runTrial"
          />
          <el-button type="primary" plain :loading="trialing" @click="runTrial">试算</el-button>
        </div>
        <div v-if="trialResult" class="trial-result">
          <div><span class="tip">原文：</span>{{ trialResult.raw }}</div>
          <div><span class="tip">规范属性：</span><strong>{{ trialResult.canonical }}</strong></div>
          <div>
            <span class="tip">当前方案：</span>
            <span>{{ trialResult.level_scheme === 'legacy' ? '旧方案（三档）' : '分值制' }} →</span>
            <el-tag :type="levelType(trialResult.level)" size="small" style="margin-left: 4px">{{ trialResult.level }}</el-tag>
            <span class="tip">分值：</span>{{ trialResult.score ?? '—' }} 分
            <span v-if="trialResult.note" class="fold-note">{{ trialResult.note }}</span>
          </div>
          <div>
            <span class="tip">分值制：</span>
            <el-tag type="info" effect="plain" size="small">{{ trialResult.level_scored || '—' }}</el-tag>
            <span class="tip">（{{ trialResult.scored_score ?? '—' }} 分）</span>
            <span class="tip">旧方案：{{ trialResult.level_legacy || '—' }}</span>
          </div>
          <div v-if="trialResult.components?.length">
            <span class="tip">拆分：</span>
            <el-tag v-for="c in trialResult.components" :key="c" size="small" effect="plain" class="chip">{{ c }}</el-tag>
          </div>
          <div v-if="trialResult.overflow" class="unrecognized">
            超出上限：{{ trialResult.overflow_message }}
          </div>
          <div v-if="trialResult.unrecognized?.length" class="unrecognized">
            无法识别：{{ trialResult.unrecognized.join('、') }}
          </div>
          <div v-if="trialResult.level_scheme === 'multi_tier'" class="tip">
            样本池窗口 ±{{ trialResult.level_window_default }}
            <span v-if="(trialResult.window_levels || []).length">
              （纳入 {{ trialResult.window_levels.join('、') }}，共 {{ trialResult.window_sample_count }} 条）
            </span>
            · 严格同档 {{ trialResult.same_level_sample_count }} 条
          </div>
          <div v-if="trialResult.will_relax" class="fold-note">
            窗口内样本少于 {{ trialResult.min_samples_per_tier }} 条，推断时会按 rank 继续放宽。
          </div>
        </div>
      </el-card>

      <h3>最近操作日志</h3>
      <el-table :data="logs" border size="small" max-height="320">
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatTime(row.changed_at) }}</template>
        </el-table-column>
        <el-table-column label="操作人" prop="changed_by" width="110" />
        <el-table-column label="变更" min-width="320">
          <template #default="{ row }">
            <div v-for="(item, idx) in changeLines(row.changes)" :key="idx">{{ item }}</div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  apiForecastAttributes,
  apiPreviewForecastAttribute,
  apiUpdateForecastAttributes,
} from '../../api'
import { useIdentityStore } from '../../stores/identity'
import AutoSaveStatus from '../../components/AutoSaveStatus.vue'
import { useAutoSave } from '../../composables/useAutoSave'

const identity = useIdentityStore()
const loading = ref(false)
const saving = ref(false)
const trialing = ref(false)
const logs = ref([])
const defaults = ref({})
const trialRaw = ref('雷+水+风')
const trialResult = ref(null)

const form = reactive({
  top1: [],
  top2: [],
  suffix_rules: '',
  fold_top2_enabled: false,
  threshold: 3,
  level_scheme: 'legacy',
  top1_score: 3,
  top2_score: 1,
  min_samples_per_tier: 8,
  level_window_default: 1,
  tier_rules: [],
})

const LABELS = {
  top1_names: 'top1 名单',
  top2_names: 'top2 名单',
  aliases: '别名',
  suffix_rules: '后缀规则',
  fold_top2_enabled: 'top2 折算开关',
  top2_to_top1_threshold: '折算阈值',
  level_scheme: '等级方案',
  top1_score: 'top1 分值',
  top2_score: 'top2 分值',
  tier_rules: '分档规则',
  min_samples_per_tier: '同等级最小样本数',
  level_window_default: '样本池窗口',
}

function splitList(value) {
  return String(value || '')
    .split(/[\n,，、;；|]+/)
    .map((x) => x.trim())
    .filter(Boolean)
}

const hydrating = ref(false)

function applyConfig(config) {
  hydrating.value = true
  const aliases = config.aliases || {}
  form.top1 = (config.top1_names || []).map((name) => ({
    name,
    aliases: (aliases[name] || []).filter((x) => x !== name),
    aliasInput: '',
  }))
  form.top2 = (config.top2_names || []).map((name) => ({
    name,
    aliases: (aliases[name] || []).filter((x) => x !== name),
    aliasInput: '',
  }))
  form.suffix_rules = (config.suffix_rules || []).join(', ')
  form.fold_top2_enabled = !!config.fold_top2_enabled
  form.threshold = Number(config.top2_to_top1_threshold || 3)
  form.level_scheme = config.level_scheme || 'legacy'
  form.top1_score = Number(config.top1_score || 3)
  form.top2_score = Number(config.top2_score || 1)
  form.min_samples_per_tier = Number(config.min_samples_per_tier || 8)
  form.level_window_default = Number(config.level_window_default ?? 1)
  form.tier_rules = (config.tier_rules || []).map((rule, idx) => ({
    name: rule.name || '',
    rank: Number(rule.rank ?? idx),
    score_min: Number(rule.score_min || 0),
    score_max: Number(rule.score_max ?? 999),
    fallback: !!rule.fallback,
  }))
  nextTick(() => {
    hydrating.value = false
  })
}

const auto = useAutoSave(async () => {
  const payload = buildPayload()
  const result = await apiUpdateForecastAttributes({
    ...payload,
    updated_by: identity.label || 'admin',
  })
  // 自动保存不回填表单，避免覆盖用户正在输入的内容
  logs.value = result.logs || []
}, { delay: 600, snapshot: () => JSON.stringify(form) })

watch(form, () => {
  if (hydrating.value) return
  auto.schedule()
}, { deep: true })

function buildPayload() {
  const aliases = {}
  const names = new Set()
  const aliasOwner = new Map()
  for (const item of [...form.top1, ...form.top2]) {
    const name = String(item.name || '').trim()
    if (!name) throw new Error('属性名不能为空')
    if (names.has(name)) throw new Error(`属性名重复：${name}`)
    names.add(name)
    const list = []
    for (const raw of item.aliases || []) {
      const alias = String(raw || '').trim()
      if (!alias || alias === name || list.includes(alias)) continue
      const owner = aliasOwner.get(alias)
      if (owner && owner !== name) {
        throw new Error(`别名「${alias}」同时归属「${owner}」和「${name}」，请只保留一处`)
      }
      aliasOwner.set(alias, name)
      list.push(alias)
    }
    aliases[name] = list
  }
  return {
    top1_names: form.top1.map((x) => x.name.trim()),
    top2_names: form.top2.map((x) => x.name.trim()),
    aliases,
    suffix_rules: splitList(form.suffix_rules),
    fold_top2_enabled: !!form.fold_top2_enabled,
    top2_to_top1_threshold: Number(form.threshold),
    level_scheme: form.level_scheme,
    top1_score: Number(form.top1_score),
    top2_score: Number(form.top2_score),
    min_samples_per_tier: Number(form.min_samples_per_tier),
    level_window_default: Number(form.level_window_default),
    tier_rules: form.tier_rules.map((rule) => ({
      name: String(rule.name || '').trim(),
      rank: Number(rule.rank),
      score_min: Number(rule.score_min),
      score_max: Number(rule.score_max),
      fallback: !!rule.fallback,
    })),
  }
}

async function load() {
  loading.value = true
  try {
    const payload = await apiForecastAttributes()
    defaults.value = payload.defaults || {}
    logs.value = payload.logs || []
    applyConfig(payload.config || {})
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

function fillDefaults() {
  applyConfig(defaults.value)
  ElMessage.info('已填入默认值，将自动保存')
}

async function save() {
  try {
    buildPayload()
  } catch (e) {
    ElMessage.error(e.message)
    return
  }
  saving.value = true
  try {
    await auto.flush()
    if (auto.status.value === 'error') {
      ElMessage.error(auto.error.value)
    } else {
      ElMessage.success('配置已保存，下次推断生效')
    }
  } finally {
    saving.value = false
  }
}

async function runTrial() {
  if (!trialRaw.value.trim()) return ElMessage.warning('请输入属性原文')
  let config
  try {
    config = buildPayload()
  } catch (e) {
    ElMessage.error(e.message)
    return
  }
  trialing.value = true
  try {
    trialResult.value = await apiPreviewForecastAttribute({ raw: trialRaw.value.trim(), config })
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    trialing.value = false
  }
}

function addAttr(tier) {
  form[tier].push({ name: '', aliases: [], aliasInput: '' })
}

function removeAttr(tier, idx) {
  if (form[tier].length > 1) form[tier].splice(idx, 1)
}

function addAliases(item, values) {
  const name = String(item.name || '').trim()
  for (const raw of values) {
    const alias = String(raw || '').trim()
    if (alias && alias !== name && !item.aliases.includes(alias)) item.aliases.push(alias)
  }
}

function commitAlias(item) {
  const values = splitList(item.aliasInput)
  if (!values.length) return
  addAliases(item, values)
  item.aliasInput = ''
}

function removeAlias(item, idx) {
  item.aliases.splice(idx, 1)
}

function onAliasPaste(event, item) {
  const text = (event.clipboardData || window.clipboardData)?.getData('text') || ''
  if (!text) return
  event.preventDefault()
  addAliases(item, splitList(text))
}

function levelType(level) {
  return {
    'SS+': 'danger',
    SS: 'danger',
    S: 'warning',
    A: 'success',
    B: 'info',
    C: 'info',
    D: 'info',
    // 旧方案三档
    top1: 'warning',
    top2: 'success',
    other: 'info',
  }[level] || 'info'
}

function ruleHint(rule) {
  if (rule.fallback) return '兜底：未命中其它区间时使用'
  return `${rule.score_min} ~ ${rule.score_max} 分`
}

function formatTime(v) {
  if (!v) return '—'
  return String(v).replace('T', ' ').slice(0, 19)
}

function changeLines(changes) {
  const lines = []
  for (const [key, v] of Object.entries(changes || {})) {
    if (key === 'alias_changes') {
      lines.push(...(v.items || []).map((item) => `别名：${item}`))
      continue
    }
    if (key === 'aliases' && changes.alias_changes) continue
    const before = typeof v.before === 'object' ? JSON.stringify(v.before) : v.before
    const after = typeof v.after === 'object' ? JSON.stringify(v.after) : v.after
    lines.push(`${LABELS[key] || key}: ${before} → ${after}`)
  }
  return lines
}

onMounted(load)
onBeforeUnmount(() => auto.reset())
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { margin: 0; }
.sub, .tip { color: #909399; font-size: 12px; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
.block { margin: 12px 0; }
h3 { margin: 20px 0 10px; font-size: 15px; }
.tier-box { border: 1px solid #ebeef5; border-radius: 6px; padding: 12px; }
.attr-head { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; color: #909399; font-size: 12px; }
.name-col { width: 200px; }
.alias-col { flex: 1; min-width: 260px; }
.op-col { width: 48px; }
.attr-row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; flex-wrap: wrap; }
.name-input { width: 200px; }
.alias-input { flex: 1; min-width: 260px; }
.alias-box { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; min-height: 32px; padding: 3px 8px; border: 1px solid #dcdfe6; border-radius: 4px; background: #fff; }
.alias-new { width: 150px; }
.alias-new :deep(.el-input__wrapper) { box-shadow: none; padding: 0; }
.form { max-width: 760px; }
.tier-table { max-width: 980px; }
.trial { background: #fafafa; }
.trial-body { display: flex; gap: 8px; flex-wrap: wrap; }
.trial-result { margin-top: 12px; line-height: 1.9; font-size: 13px; }
.fold-note { margin-left: 8px; color: #e6a23c; font-size: 12px; }
.chip { margin-right: 6px; }
.unrecognized { color: #f56c6c; font-size: 12px; }
</style>
