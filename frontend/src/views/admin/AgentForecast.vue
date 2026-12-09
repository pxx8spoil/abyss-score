<template>
  <div>
    <el-card v-loading="loading">
      <div class="head">
        <div>
          <h2>Agent 推断</h2>
          <div class="sub" v-if="roundInfo">
            {{ roundInfo.season_code }} · {{ roundInfo.week_key }} · {{ roundInfo.round_date }}
            <el-tag size="small" type="info" style="margin-left: 6px">与规则引擎并排对比</el-tag>
          </div>
          <div class="sub" v-else>未定位到当前轮次</div>
        </div>
        <div class="actions">
          <el-button :loading="loading" @click="loadAll">重新加载</el-button>
        </div>
      </div>

      <div class="attr-bar">
        <span class="attr-label">本周属性</span>
        <el-input
          v-model="attribute"
          placeholder="例如：雷+水+风"
          clearable
          style="max-width: 320px"
        />
        <span class="attr-label">模型</span>
        <el-select v-model="modelId" style="width: 190px" :loading="modelsLoading" placeholder="选择模型">
          <el-option v-for="m in models" :key="m.id" :label="m.display_name" :value="m.id">
            <span>{{ m.display_name }}</span>
            <span class="model-id">{{ m.model_id }}</span>
          </el-option>
        </el-select>
        <span class="attr-label">内部思考</span>
        <el-switch
          :model-value="!!selectedModel?.params?.enable_thinking"
          :loading="thinkingSaving"
          :disabled="!selectedModel || running"
          inline-prompt
          active-text="开"
          inactive-text="关"
          @change="toggleThinking"
        />
        <el-button
          type="primary"
          :loading="running"
          :disabled="!attribute.trim() || !modelId || !hasKey || running"
          @click="run"
        >{{ running ? `推断中…（已用 ${elapsed}s）` : '开始推断' }}</el-button>
        <span v-if="!hasKey && models.length" class="warn-text">
          当前模型未配置 {{ selectedModel?.api_key_env || 'API Key' }}，无法调用
        </span>
      </div>

      <el-alert
        v-if="running"
        type="info"
        :closable="false"
        show-icon
        class="block"
        :title="taskStatus === 'pending' ? '任务排队中' : '模型推断中'"
        :description="`任务 #${activeTaskId} 已用 ${elapsed} 秒，每 2 秒自动刷新；离开页面后任务仍会继续。`"
      />

      <el-alert
        v-if="!modelsLoading && !models.length"
        type="warning"
        :closable="false"
        show-icon
        class="block"
        title="没有可用模型"
        description="请检查 agent_model_config 表中是否有 enabled=1 的模型。"
      />

      <template v-if="lastError">
        <el-alert
          type="error"
          :closable="false"
          show-icon
          class="block"
          :title="taskStatus === 'interrupted' ? '任务已中断' : '本次推断失败'"
          :description="lastError"
        />
        <el-button size="small" type="primary" plain :loading="running" @click="run">重试</el-button>
        <div v-if="errorMetaText" class="error-meta">{{ errorMetaText }}</div>
      </template>

      <template v-if="result">
        <el-row :gutter="12" class="compare">
          <el-col :xs="24" :md="8">
            <el-card shadow="never" class="panel agent">
              <template #header><strong>模型结论</strong></template>
              <div class="metric"><span class="label">最高层</span><span class="value">{{ result.result?.top_layer }}</span></div>
              <div class="metric"><span class="label">总符</span><span class="value">{{ result.result?.total_talismans }}</span></div>
              <div class="metric"><span class="label">耗时</span><span class="value">{{ result.result?.total_time_minutes }} 分</span></div>
              <div class="metric"><span class="label">失败次数</span><span class="value">{{ result.result?.failures_used }}</span></div>
              <div class="reason">{{ result.result?.reason }}</div>
            </el-card>
          </el-col>
          <el-col :xs="24" :md="8">
            <el-card shadow="never" class="panel diff">
              <template #header><strong>差异（模型 − 规则）</strong></template>
              <div class="metric"><span class="label">最高层</span><span :class="diffClass(result.diff?.top_layer)">{{ signed(result.diff?.top_layer) }}</span></div>
              <div class="metric"><span class="label">总符</span><span :class="diffClass(result.diff?.total_talismans)">{{ signed(result.diff?.total_talismans) }}</span></div>
              <div class="metric"><span class="label">耗时</span><span :class="diffClass(result.diff?.total_time_minutes)">{{ signed(result.diff?.total_time_minutes) }} 分</span></div>
              <div class="metric"><span class="label">失败次数</span><span :class="diffClass(result.diff?.failures_used)">{{ signed(result.diff?.failures_used) }}</span></div>
              <div class="tip">差异为正表示模型比规则引擎更高/更多。</div>
            </el-card>
          </el-col>
          <el-col :xs="24" :md="8">
            <el-card shadow="never" class="panel rule">
              <template #header><strong>规则引擎结论</strong></template>
              <div class="metric"><span class="label">最高层</span><span class="value">{{ result.rule?.top_layer }}</span></div>
              <div class="metric"><span class="label">总符</span><span class="value">{{ result.rule?.total_talismans }}</span></div>
              <div class="metric"><span class="label">耗时</span><span class="value">{{ result.rule?.total_time_minutes }} 分</span></div>
              <div class="metric"><span class="label">失败次数</span><span class="value">{{ result.rule?.failures_used }}</span></div>
              <div class="metric"><span class="label">置信度</span><span class="value">{{ result.rule?.confidence || '—' }}</span></div>
              <div v-if="(result.rule?.warnings || []).length" class="reason warn">
                {{ result.rule.warnings.join('；') }}
              </div>
            </el-card>
          </el-col>
        </el-row>

        <el-descriptions :column="4" border size="small" class="block">
          <el-descriptions-item label="模型">{{ result.model?.display_name }}（{{ result.model?.model_id }}）</el-descriptions-item>
          <el-descriptions-item label="提示词版本">v{{ result.prompt_version }}</el-descriptions-item>
          <el-descriptions-item label="耗时">{{ result.latency_ms ?? '—' }} ms</el-descriptions-item>
          <el-descriptions-item label="Token">
            输入 {{ result.tokens_in ?? '—' }} / 输出 {{ result.tokens_out ?? '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="属性">{{ result.attribute?.raw }} → {{ result.attribute?.canonical }}（{{ result.attribute?.level }}）</el-descriptions-item>
          <el-descriptions-item label="历史样本">{{ result.historical_samples?.length ?? 0 }} 个历史周</el-descriptions-item>
          <el-descriptions-item label="裁剪说明" :span="2">{{ result.clipping_note }}</el-descriptions-item>
          <el-descriptions-item label="重试次数">{{ result.retry_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="思考/自洽重试">{{ result.retry_thinking ?? 0 }} / {{ result.retry_consistency ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="finish_reason">{{ result.finish_reason || '—' }}</el-descriptions-item>
          <el-descriptions-item label="推理 Token">{{ result.reasoning_tokens ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="max_tokens">{{ result.max_tokens ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="解析容错">
            {{ result.parse_fallback || '无' }}
            <span v-if="(result.derived_fields || []).length">（推断：{{ result.derived_fields.join('、') }}）</span>
          </el-descriptions-item>
        </el-descriptions>

        <el-alert
          v-if="result.totals_corrected"
          type="warning"
          :closable="false"
          show-icon
          class="block"
          :title="result.totals_warning || `总数已按逐层修正（原 ${result.totals_original} → ${result.result?.total_talismans}）`"
        />

        <div class="layers-head">
          <h3>逐层方案对比</h3>
          <div class="layers-tools">
            <span class="layer-legend">补符差异：<span class="more">红=模型多给</span>，<span class="less">绿=模型少给</span></span>
            <el-radio-group v-model="layerOrder" size="small">
              <el-radio-button label="asc">正序</el-radio-button>
              <el-radio-button label="desc">倒序</el-radio-button>
            </el-radio-group>
          </div>
        </div>
        <el-alert
          v-if="result.layers_check && result.layers_check.talismans_diff !== 0"
          type="warning"
          :closable="false"
          show-icon
          class="block"
          :title="`逐层合计 ${result.layers_check.talismans_sum}，与总符 ${result.layers_check.total_talismans} 相差 ${result.layers_check.talismans_diff}（在 ±1 容差内）`"
        />
        <el-row :gutter="12">
          <el-col :xs="24" :lg="12">
            <el-card shadow="never" class="panel agent">
              <template #header><strong>模型逐层方案（{{ modelLayers.length }} 层）</strong></template>
              <el-table
                :data="modelLayers"
                border
                size="small"
                max-height="520"
                show-summary
                :summary-method="modelSummary"
              >
                <el-table-column label="层号" prop="layer" width="70" />
                <el-table-column label="打法" prop="attempts" width="80" />
                <el-table-column label="补符数" width="90" align="center">
                  <template #default="{ row }">
                    <span :class="talismanDiffClass(row)">{{ row.talismans }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="剩余血量" prop="hp_remaining" width="110" align="right" />
                <el-table-column label="备注" prop="note" min-width="140" show-overflow-tooltip />
              </el-table>
            </el-card>
          </el-col>
          <el-col :xs="24" :lg="12">
            <el-card shadow="never" class="panel rule">
              <template #header><strong>规则引擎逐层方案（{{ ruleRows.length }} 层）</strong></template>
              <el-table
                :data="ruleRows"
                border
                size="small"
                max-height="520"
                show-summary
                :summary-method="ruleSummary"
              >
                <el-table-column label="层号" prop="layer" width="70" />
                <el-table-column label="打法" prop="attempts" width="80" />
                <el-table-column label="补符数" prop="talismans" width="90" align="center" />
                <el-table-column label="剩余血量" prop="hp_remaining" width="110" align="right" />
                <el-table-column label="备注" prop="note" min-width="140" show-overflow-tooltip />
              </el-table>
            </el-card>
          </el-col>
        </el-row>

        <el-collapse class="block">
          <el-collapse-item title="模型原始输出">
            <pre class="raw">{{ result.raw_response }}</pre>
          </el-collapse-item>
          <el-collapse-item title="系统预计算 layer_metrics">
            <pre class="raw">{{ pretty(result.layer_metrics) }}</pre>
          </el-collapse-item>
          <el-collapse-item title="发送给模型的历史样本（结构化）">
            <pre class="raw">{{ pretty(result.historical_samples) }}</pre>
          </el-collapse-item>
        </el-collapse>
      </template>

      <h3>提示词模板</h3>
      <el-form label-width="100px" class="prompt-form">
        <el-form-item label="系统提示词">
          <el-input v-model="promptForm.system_prompt" type="textarea" :rows="12" />
        </el-form-item>
        <el-form-item label="数据说明">
          <el-input v-model="promptForm.data_note" type="textarea" :rows="4" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="savingPrompt" @click="savePrompt">保存为新版本</el-button>
          <el-button @click="fillPromptDefaults">填入默认内容</el-button>
          <el-button @click="openVersions">历史版本</el-button>
          <span class="tip" v-if="promptActive">当前生效 v{{ promptActive.version }} · 更新人 {{ promptActive.updated_by || '—' }}</span>
        </el-form-item>
      </el-form>

      <h3>历史记录</h3>
      <el-table :data="history.items" border size="small" row-key="id">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand">
              <div v-if="row.error" class="warn-text">
                错误{{ row.error_type ? `（${row.error_type}）` : '' }}：{{ row.error }}
              </div>
              <el-alert
                v-if="row.totals_corrected"
                type="warning"
                :closable="false"
                show-icon
                class="block"
                :title="row.totals_warning || `总数已按逐层修正（原 ${row.totals_original} → ${row.total_talismans}）`"
              />
              <div v-if="row.status === 'success'" class="error-meta">
                重试 {{ row.retry_count ?? 0 }} 次（思考 {{ row.retry_thinking ?? 0 }} / 自洽 {{ row.retry_consistency ?? 0 }}）· 解析容错 {{ row.parse_fallback || '无' }} · finish_reason={{ row.finish_reason || '—' }} · 推理 Token {{ row.reasoning_tokens ?? '—' }}
              </div>
              <div class="expand-title">原始响应</div>
              <pre class="raw">{{ row.raw_response || '—' }}</pre>
              <div class="expand-title">逐层方案</div>
              <div v-if="historyHasModelLayers(row) || historyHasRuleLayers(row)" class="layers-tools expand-tools">
                <span class="layer-legend">补符差异：<span class="more">红=模型多给</span>，<span class="less">绿=模型少给</span></span>
                <el-radio-group v-model="historyOrders[row.id]" size="small">
                  <el-radio-button label="asc">正序</el-radio-button>
                  <el-radio-button label="desc">倒序</el-radio-button>
                </el-radio-group>
              </div>
              <el-alert
                v-if="!historyHasModelLayers(row)"
                type="info"
                :closable="false"
                show-icon
                class="block"
                title="该次记录没有逐层方案"
                description="parsed_layers 为空、不是数组或字段不完整，可在下方查看原始 JSON。"
              />
              <el-row v-if="historyHasModelLayers(row) || historyHasRuleLayers(row)" :gutter="12">
                <el-col v-if="historyHasModelLayers(row)" :xs="24" :lg="historyHasRuleLayers(row) ? 12 : 24">
                  <el-card shadow="never" class="panel agent">
                    <template #header><strong>模型逐层方案（{{ historyModelRows(row).length }} 层）</strong></template>
                    <el-table
                      :data="historyModelRows(row)"
                      border
                      size="small"
                      max-height="360"
                      show-summary
                      :summary-method="modelSummary"
                    >
                      <el-table-column label="层号" prop="layer" width="70" />
                      <el-table-column label="打法" prop="attempts" width="80" />
                      <el-table-column label="补符数" width="90" align="center">
                        <template #default="{ row: layerRow }">
                          <span :class="diffClassWithMap(layerRow, historyRuleMap(row))">{{ layerRow.talismans }}</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="剩余血量" prop="hp_remaining" width="110" align="right" />
                      <el-table-column label="备注" prop="note" min-width="140" show-overflow-tooltip />
                    </el-table>
                  </el-card>
                </el-col>
                <el-col v-if="historyHasRuleLayers(row)" :xs="24" :lg="historyHasModelLayers(row) ? 12 : 24">
                  <el-card shadow="never" class="panel rule">
                    <template #header><strong>规则引擎逐层方案（{{ historyRuleRows(row).length }} 层）</strong></template>
                    <el-table
                      :data="historyRuleRows(row)"
                      border
                      size="small"
                      max-height="360"
                      show-summary
                      :summary-method="ruleSummary"
                    >
                      <el-table-column label="层号" prop="layer" width="70" />
                      <el-table-column label="打法" prop="attempts" width="80" />
                      <el-table-column label="补符数" prop="talismans" width="90" align="center" />
                      <el-table-column label="剩余血量" prop="hp_remaining" width="110" align="right" />
                      <el-table-column label="备注" prop="note" min-width="140" show-overflow-tooltip />
                    </el-table>
                  </el-card>
                </el-col>
              </el-row>
              <el-collapse class="block">
                <el-collapse-item title="查看原始 JSON（parsed_layers）">
                  <pre class="raw">{{ pretty(row.layers) }}</pre>
                </el-collapse-item>
                <el-collapse-item v-if="row.rule_result" title="规则引擎原始数据">
                  <pre class="raw">{{ pretty(row.rule_result) }}</pre>
                </el-collapse-item>
              </el-collapse>
              <div class="expand-title">请求（已脱敏）</div>
              <pre class="raw">{{ pretty(row.request_payload) }}</pre>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="周次" prop="week_key" width="105" />
        <el-table-column label="属性" prop="attribute_raw" min-width="120" show-overflow-tooltip />
        <el-table-column label="模型" width="150">
          <template #default="{ row }">
            <div>{{ row.model_display_name || row.model_id }}</div>
            <div class="tip">{{ row.model_id }}</div>
          </template>
        </el-table-column>
        <el-table-column label="提示词" width="80" align="center">
          <template #default="{ row }">v{{ row.prompt_version ?? '—' }}</template>
        </el-table-column>
        <el-table-column label="最高层" width="80" align="center" prop="top_layer" />
        <el-table-column label="总符" width="100" align="center">
          <template #default="{ row }">
            {{ row.total_talismans ?? '—' }}
            <el-tag v-if="row.totals_corrected" type="warning" size="small">已修正</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="逐层摘要" width="120" align="center">
          <template #default="{ row }">{{ layerSummary(row) }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="90" align="center">
          <template #default="{ row }">{{ row.total_time_minutes ?? '—' }}</template>
        </el-table-column>
        <el-table-column label="失败" width="70" align="center" prop="failures_used" />
        <el-table-column label="状态" width="80" align="center">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="Token" width="110" align="center">
          <template #default="{ row }">{{ row.tokens_in ?? '—' }} / {{ row.tokens_out ?? '—' }}</template>
        </el-table-column>
      </el-table>
      <el-pagination
        class="pager"
        layout="total, prev, pager, next"
        :current-page="history.page"
        :page-size="history.page_size"
        :total="history.total"
        @current-change="onHistoryPage"
      />

      <el-dialog v-model="versionsVisible" title="提示词历史版本" width="680px" append-to-body>
        <el-table :data="promptVersions" border size="small" max-height="420">
          <el-table-column label="版本" prop="version" width="70" />
          <el-table-column label="更新人" prop="updated_by" width="110" />
          <el-table-column label="时间" width="160">
            <template #default="{ row }">{{ formatTime(row.updated_at || row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="80">
            <template #default="{ row }">
              <el-tag v-if="row.is_active" type="success" size="small">生效中</el-tag>
              <span v-else class="tip">历史</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="150" align="center">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="loadVersion(row)">载入编辑</el-button>
              <el-button v-if="!row.is_active" link type="warning" size="small" @click="rollback(row)">回滚</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-dialog>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  apiAgentHistory,
  apiAgentLatestTask,
  apiAgentModels,
  apiAgentPrompt,
  apiAgentRun,
  apiAgentTask,
  apiAgentUpdateModel,
  apiForecastCurrent,
  apiSaveAgentPrompt,
} from '../../api'
import { useSeasonStore } from '../../stores/season'
import { useIdentityStore } from '../../stores/identity'

const season = useSeasonStore()
const identity = useIdentityStore()
const route = useRoute()
const router = useRouter()

const loading = ref(false)
const modelsLoading = ref(false)
const savingPrompt = ref(false)
const models = ref([])
const modelId = ref(null)
const attribute = ref('')
const roundInfo = ref(null)
const result = ref(null)
const lastError = ref('')
const lastErrorMeta = ref({})
const activeTaskId = ref(null)
const taskStatus = ref('')
const elapsed = ref(0)
const layerOrder = ref('asc')
let pollTimer = null
let elapsedTimer = null
let runStartedAt = 0
let polling = false

const running = computed(() => ['pending', 'running'].includes(taskStatus.value))
const errorMetaText = computed(() => {
  const m = lastErrorMeta.value || {}
  const parts = []
  if (m.finish_reason) parts.push(`finish_reason=${m.finish_reason}`)
  if (m.completion_tokens !== null && m.completion_tokens !== undefined) parts.push(`completion_tokens=${m.completion_tokens}`)
  if (m.reasoning_tokens !== null && m.reasoning_tokens !== undefined) parts.push(`reasoning_tokens=${m.reasoning_tokens}`)
  if (m.retry_count !== null && m.retry_count !== undefined) parts.push(`retry_count=${m.retry_count}`)
  if (m.retry_thinking !== null && m.retry_thinking !== undefined) parts.push(`retry_thinking=${m.retry_thinking}`)
  if (m.retry_consistency !== null && m.retry_consistency !== undefined) parts.push(`retry_consistency=${m.retry_consistency}`)
  if (m.parse_fallback) parts.push(`parse_fallback=${m.parse_fallback}`)
  if (m.max_tokens !== null && m.max_tokens !== undefined) parts.push(`max_tokens=${m.max_tokens}`)
  return parts.join(' · ')
})

const promptActive = ref(null)
const promptVersions = ref([])
const promptDefaults = reactive({ system_prompt: '', data_note: '' })
const promptForm = reactive({ system_prompt: '', data_note: '' })
const versionsVisible = ref(false)

const history = reactive({ items: [], total: 0, page: 1, page_size: 10 })

const selectedModel = computed(() => models.value.find((m) => m.id === modelId.value) || null)
const hasKey = computed(() => !!selectedModel.value?.has_key)
const thinkingSaving = ref(false)

async function toggleThinking(value) {
  if (!selectedModel.value) return
  thinkingSaving.value = true
  try {
    const updated = await apiAgentUpdateModel(selectedModel.value.id, { enable_thinking: !!value })
    const index = models.value.findIndex((m) => m.id === updated.id)
    if (index >= 0) models.value[index] = updated
    ElMessage.success(value ? '已开启内部思考' : '已关闭内部思考')
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    thinkingSaving.value = false
  }
}

const ruleLayerMap = computed(() => {
  const map = {}
  for (const layer of result.value?.rule?.layers || []) map[layer.layer] = layer
  return map
})

function normalizeLayers(value) {
  if (!Array.isArray(value)) return []
  return value.filter((item) => item && typeof item === 'object')
}

function isUsableLayers(value) {
  const rows = normalizeLayers(value)
  return rows.length > 0 && rows.every((row) => row.layer !== null && row.layer !== undefined && row.attempts && row.talismans !== null && row.talismans !== undefined)
}

function sortLayers(layers, order = layerOrder.value) {
  const rows = normalizeLayers(layers)
  rows.sort((a, b) => (order === 'asc' ? Number(a.layer) - Number(b.layer) : Number(b.layer) - Number(a.layer)))
  return rows
}

function modelRowsFrom(layers, order) {
  return sortLayers(layers, order).map((layer) => ({
    ...layer,
    attempts: layer.attempts ?? '—',
    talismans: layer.talismans ?? 0,
    hp_remaining: layer.hp_remaining ?? '—',
    note: layer.note || '—',
  }))
}

function ruleRowsFrom(layers, order) {
  return sortLayers(layers, order).map((layer) => ({
    ...layer,
    hp_remaining: layer.hp_remaining ?? '—',
    note: layer.note || `耗时 ${layer.time_minutes ?? '—'} 分 / 额外失败 ${layer.failure_cost ?? '—'}`,
  }))
}

const modelLayers = computed(() => modelRowsFrom(result.value?.result?.layers, layerOrder.value))

const ruleRows = computed(() => ruleRowsFrom(result.value?.rule?.layers, layerOrder.value))

const historyOrders = reactive({})

function ensureHistoryOrders(items) {
  for (const item of items || []) {
    if (!historyOrders[item.id]) historyOrders[item.id] = 'asc'
  }
}

function historyOrder(row) {
  return historyOrders[row.id] || 'asc'
}

function historyHasModelLayers(row) {
  return isUsableLayers(row.layers)
}

function historyHasRuleLayers(row) {
  return normalizeLayers(row.rule_result?.layers).length > 0
}

function historyModelRows(row) {
  return modelRowsFrom(row.layers, historyOrder(row))
}

function historyRuleRows(row) {
  return ruleRowsFrom(row.rule_result?.layers, historyOrder(row))
}

function historyRuleMap(row) {
  const map = {}
  for (const layer of normalizeLayers(row.rule_result?.layers)) map[layer.layer] = layer
  return map
}

function layerSummary(row) {
  const count = normalizeLayers(row.layers).length
  const total = row.total_talismans
  if (!count && (total === null || total === undefined)) return '—'
  return `${count || '—'} 层 / ${total ?? '—'} 符`
}

function diffClassWithMap(row, map) {
  const rule = map[row.layer]
  if (!rule || rule.talismans === null || rule.talismans === undefined) return ''
  if (row.talismans > rule.talismans) return 'more'
  if (row.talismans < rule.talismans) return 'less'
  return ''
}

function talismanDiffClass(row) {
  return diffClassWithMap(row, ruleLayerMap.value)
}

function summaryRows(columns, data, totalLabel) {
  return columns.map((column, index) => {
    if (index === 0) return `${totalLabel}（${data.length} 层）`
    if (column.label === '补符数') return data.reduce((sum, row) => sum + Number(row.talismans || 0), 0)
    return ''
  })
}

function modelSummary(params) {
  return summaryRows(params.columns, params.data, '合计')
}

function ruleSummary(params) {
  return summaryRows(params.columns, params.data, '合计')
}

async function loadModels() {
  modelsLoading.value = true
  try {
    const payload = await apiAgentModels()
    models.value = payload.models || []
    if (!models.value.some((m) => m.id === modelId.value)) {
      modelId.value = payload.default_model_id || models.value[0]?.id || null
    }
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    modelsLoading.value = false
  }
}

async function loadRound() {
  try {
    const payload = await apiForecastCurrent(season.currentRoundId || undefined)
    roundInfo.value = payload.round || null
    const current = (payload.round?.element || '').trim()
    if (!attribute.value) attribute.value = current
  } catch (e) {
    ElMessage.warning(`轮次信息加载失败：${e.message}`)
  }
}

async function loadPrompt() {
  try {
    const payload = await apiAgentPrompt()
    promptActive.value = payload.active || null
    promptVersions.value = payload.versions || []
    promptDefaults.system_prompt = payload.defaults?.system_prompt || ''
    promptDefaults.data_note = payload.defaults?.data_note || ''
    promptForm.system_prompt = promptActive.value?.system_prompt || promptDefaults.system_prompt
    promptForm.data_note = promptActive.value?.data_note || promptDefaults.data_note
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function loadHistory(page = history.page) {
  try {
    const payload = await apiAgentHistory({ page, page_size: history.page_size })
    history.items = payload.items || []
    history.total = payload.total || 0
    history.page = payload.page || page
    history.page_size = payload.page_size || history.page_size
    ensureHistoryOrders(history.items)
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function loadAll() {
  loading.value = true
  try {
    await Promise.all([loadModels(), loadRound(), loadPrompt(), loadHistory(1)])
  } finally {
    loading.value = false
  }
  await restoreActiveTask()
}

function stopTimers() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (elapsedTimer) {
    clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

function clearTaskQuery() {
  if (route.query.task_id === undefined) return
  const query = { ...route.query }
  delete query.task_id
  router.replace({ query })
}

function startTimers(taskId, status, createdAt) {
  stopTimers()
  activeTaskId.value = taskId
  taskStatus.value = status || 'pending'
  runStartedAt = createdAt ? new Date(createdAt).getTime() : Date.now()
  elapsed.value = Math.max(0, Math.floor((Date.now() - runStartedAt) / 1000))
  if (route.query.task_id !== String(taskId)) {
    router.replace({ query: { ...route.query, task_id: String(taskId) } })
  }
  elapsedTimer = setInterval(() => {
    elapsed.value = Math.max(0, Math.floor((Date.now() - runStartedAt) / 1000))
  }, 1000)
  pollTimer = setInterval(pollTask, 2000)
  pollTask()
}

async function pollTask() {
  if (!activeTaskId.value || polling) return
  polling = true
  try {
    const task = await apiAgentTask(activeTaskId.value)
    taskStatus.value = task.status
    if (task.created_at && ['pending', 'running'].includes(task.status)) {
      runStartedAt = new Date(task.created_at).getTime()
    }
    if (task.status === 'success') {
      result.value = task
      lastError.value = ''
      lastErrorMeta.value = {}
      stopTimers()
      clearTaskQuery()
      ElMessage.success(`任务 #${task.task_id} 推断完成`)
      await loadHistory(1)
    } else if (task.status === 'error' || task.status === 'interrupted') {
      result.value = null
      lastError.value = task.error_type ? `${task.error_type}: ${task.error || ''}` : (task.error || '推断失败，请重试')
      lastErrorMeta.value = {
        finish_reason: task.finish_reason,
        completion_tokens: task.tokens_out,
        reasoning_tokens: task.reasoning_tokens,
        retry_count: task.retry_count,
        retry_thinking: task.retry_thinking,
        retry_consistency: task.retry_consistency,
        parse_fallback: task.parse_fallback,
        max_tokens: task.max_tokens,
      }
      stopTimers()
      clearTaskQuery()
      await loadHistory(1)
    }
  } catch (e) {
    lastError.value = e.message
    stopTimers()
    clearTaskQuery()
    ElMessage.error(e.message)
  } finally {
    polling = false
  }
}

async function restoreActiveTask() {
  const queryTaskId = Number(route.query.task_id)
  if (queryTaskId) {
    startTimers(queryTaskId, 'pending')
    return
  }
  try {
    const payload = await apiAgentLatestTask()
    const task = payload.task
    if (task && ['pending', 'running'].includes(task.status)) {
      startTimers(task.task_id, task.status, task.created_at)
    }
  } catch {
    // 没有未完成任务时忽略
  }
}

async function run() {
  if (!attribute.value.trim()) {
    ElMessage.warning('请先填写本周属性')
    return
  }
  lastError.value = ''
  lastErrorMeta.value = {}
  result.value = null
  try {
    const task = await apiAgentRun({
      round_id: roundInfo.value?.round_id || season.currentRoundId,
      attribute_raw: attribute.value.trim(),
      model_id: modelId.value,
      created_by: identity.label || 'admin',
    })
    ElMessage.success(`任务已提交（#${task.task_id}）`)
    startTimers(task.task_id, task.status || 'pending', task.created_at)
  } catch (e) {
    lastError.value = e.message
    taskStatus.value = 'error'
    ElMessage.error(e.message)
  }
}

async function savePrompt() {
  if (!promptForm.system_prompt.trim()) {
    ElMessage.warning('系统提示词不能为空')
    return
  }
  savingPrompt.value = true
  try {
    await apiSaveAgentPrompt({
      system_prompt: promptForm.system_prompt,
      data_note: promptForm.data_note,
      updated_by: identity.label || 'admin',
    })
    ElMessage.success('已保存为新版本')
    await loadPrompt()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    savingPrompt.value = false
  }
}

function fillPromptDefaults() {
  promptForm.system_prompt = promptDefaults.system_prompt
  promptForm.data_note = promptDefaults.data_note
  ElMessage.info('已填入默认内容，保存后才会生效')
}

function openVersions() {
  versionsVisible.value = true
}

function loadVersion(row) {
  promptForm.system_prompt = row.system_prompt || ''
  promptForm.data_note = row.data_note || ''
  versionsVisible.value = false
  ElMessage.info(`已载入 v${row.version}，保存后才会生效`)
}

async function rollback(row) {
  try {
    await ElMessageBox.confirm(`将把 v${row.version} 的内容复制为新版本并生效，确定？`, '回滚提示词', {
      type: 'warning',
      confirmButtonText: '确认回滚',
    })
  } catch {
    return
  }
  try {
    await apiSaveAgentPrompt({
      rollback_version: row.version,
      updated_by: identity.label || 'admin',
    })
    ElMessage.success(`已回滚到 v${row.version} 的内容（生成新版本）`)
    versionsVisible.value = false
    await loadPrompt()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

function onHistoryPage(page) {
  loadHistory(page)
}

function signed(value) {
  if (value === null || value === undefined) return '—'
  const num = Number(value)
  if (num === 0) return '0'
  return `${num > 0 ? '+' : ''}${num}`
}

function diffClass(value) {
  if (value === null || value === undefined || Number(value) === 0) return 'diff-zero'
  return Number(value) > 0 ? 'diff-up' : 'diff-down'
}

function pretty(value) {
  if (value === null || value === undefined) return '—'
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function statusType(status) {
  if (status === 'success') return 'success'
  if (status === 'running') return 'warning'
  if (status === 'pending') return 'info'
  if (status === 'interrupted') return 'info'
  return 'danger'
}

function formatTime(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 19)
}

onMounted(loadAll)
onUnmounted(stopTimers)
</script>

<style scoped>
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { margin: 0; }
.sub { color: #909399; font-size: 13px; margin-top: 6px; }
.actions { display: flex; gap: 8px; }
.attr-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 12px 0; }
.attr-label { font-weight: 600; }
.model-id { margin-left: 8px; color: #a8abb2; font-size: 12px; }
.block { margin: 12px 0; }
.warn-text { color: #f56c6c; }
.error-meta { margin-top: 6px; color: #909399; font-size: 12px; line-height: 1.6; }
.tip { color: #909399; font-size: 12px; }
.compare { margin: 8px 0; }
.layers-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin: 18px 0 8px; }
.layers-head h3 { margin: 0; }
.layers-tools { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.layer-legend { color: #909399; font-size: 12px; }
.layer-legend .more { color: #f56c6c; font-weight: 600; }
.layer-legend .less { color: #67c23a; font-weight: 600; }
.more { color: #f56c6c; font-weight: 600; }
.less { color: #67c23a; font-weight: 600; }
.panel { height: 100%; }
.panel.agent { border-top: 3px solid #409eff; }
.panel.diff { border-top: 3px solid #e6a23c; }
.panel.rule { border-top: 3px solid #67c23a; }
.metric { display: flex; justify-content: space-between; padding: 5px 0; border-bottom: 1px dashed #ebeef5; }
.metric .label { color: #909399; }
.metric .value, .diff-up, .diff-down, .diff-zero { font-weight: 600; }
.diff-up { color: #e6a23c; }
.diff-down { color: #409eff; }
.diff-zero { color: #909399; }
.reason { margin-top: 10px; font-size: 13px; line-height: 1.7; color: #303133; }
.reason.warn { color: #e6a23c; }
.raw { background: #f5f7fa; border-radius: 6px; padding: 10px; font-size: 12px; white-space: pre-wrap; word-break: break-all; max-height: 360px; overflow: auto; }
.prompt-form { max-width: 1000px; }
.pager { margin-top: 10px; justify-content: flex-end; }
.expand { padding: 4px 12px; }
.expand-title { font-weight: 600; margin: 8px 0 4px; }
h3 { margin: 20px 0 10px; font-size: 15px; }
</style>
