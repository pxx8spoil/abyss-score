import axios from 'axios'

const TOKEN_KEY = 'abyss_admin_token'

export const getAdminToken = () => localStorage.getItem(TOKEN_KEY)
export const setAdminToken = (token) => {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

const http = axios.create({
  baseURL: '/api',
  timeout: 60000,
})

// 管理端请求自动带 token；队员端接口不需要
http.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token && (config.url || '').startsWith('/admin/')) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

http.interceptors.response.use(
  (r) => r.data,
  (err) => {
    const url = err.config?.url || ''
    const isLogin = /\/admin\/(login|verify-password)/.test(url)
    if (err.response?.status === 401 && !isLogin) {
      localStorage.removeItem(TOKEN_KEY)
      if (window.location.pathname !== '/admin/select') {
        window.location.assign('/admin/select')
      }
    }
    const msg = err.response?.data?.detail || err.message
    return Promise.reject(new Error(typeof msg === 'string' ? msg : JSON.stringify(msg)))
  }
)

// common
export const apiSeasons = () => http.get('/common/seasons')
export const apiActiveSeason = () => http.get('/common/seasons/active')
export const apiRounds = (seasonId) => http.get('/common/rounds', { params: { season_id: seasonId } })

// admin
export const apiIdentityInfo = () => http.get('/admin/identity/info')
export const apiAdminLogin = (password) => http.post('/admin/login', { password })
export const apiVerifyPassword = (password) => http.post('/admin/verify-password', { password })
export const apiCreateSeason = (payload) => http.post('/admin/seasons', payload)
export const apiUpdateSeason = (id, payload) => http.put(`/admin/seasons/${id}`, payload)
export const apiListSquads = () => http.get('/admin/squads')
export const apiUpsertSquad = (squadNo, payload) => http.put(`/admin/squads/${squadNo}`, payload)
export const apiListMembers = (squadNo) => http.get('/admin/members', { params: { squad_no: squadNo } })
export const apiCreateMember = (payload) => http.post('/admin/members', payload)
export const apiUpdateMember = (id, payload) => http.put(`/admin/members/${id}`, payload)
export const apiDeleteMember = (id) => http.delete(`/admin/members/${id}`)
export const apiRemoveFromSquad = (id) => http.put(`/admin/members/${id}/remove-from-squad`)
export const apiSetCaptain = (id) => http.put(`/admin/members/${id}/set-captain`)
export const apiUnsetCaptain = (id) => http.put(`/admin/members/${id}/unset-captain`)
export const apiAssignSquad = (id, squadNo) => http.put(`/admin/members/${id}/assign-squad/${squadNo}`)
export const apiConfirmNickname = (id, nickname) => http.put(`/admin/members/${id}/confirm-nickname`, { current_nickname: nickname })
export const apiImportMembers = (payload) => http.post('/admin/members/import', payload)
export const apiSyncRoster = (file) => {
  const fd = new FormData()
  fd.append('file', file)
  return http.post('/admin/roster/sync-upload', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
}
export const apiUploadReport = (file, { seasonId, weekKey } = {}) => {
  const fd = new FormData()
  fd.append('file', file)
  const params = {}
  if (seasonId != null) params.season_id = seasonId
  if (weekKey) params.week_key = weekKey
  return http.post('/admin/battle-reports/upload', fd, { params, headers: { 'Content-Type': 'multipart/form-data' } })
}
export const apiGetBattleReports = (roundId) => http.get('/admin/battle-reports', { params: { round_id: roundId } })
export const apiSubmitLoss = (payload) => http.post('/admin/talisman-loss', payload)
export const apiGetLoss = (roundId, squadNo) => http.get('/admin/talisman-loss', { params: { round_id: roundId, squad_no: squadNo } })
export const apiRoundRoster = (roundId, squadNo) => http.get('/admin/round-roster', { params: { round_id: roundId, squad_no: squadNo } })
export const apiImportLossTable = (file, roundId, confirmHistoricalEdit = false, operator) => {
  const fd = new FormData()
  fd.append('file', file)
  const params = { round_id: roundId, confirm_historical_edit: !!confirmHistoricalEdit }
  if (operator) params.operator = operator
  return http.post('/admin/talisman-loss/import-upload', fd, { params, headers: { 'Content-Type': 'multipart/form-data' } })
}
export const apiFullResults = (roundId) => http.get('/admin/results/full', { params: { round_id: roundId } })
export const apiAdminAbyssTable = (roundId) => http.get('/admin/results/abyss-table', { params: { round_id: roundId } })
export const apiBottom15 = (seasonId, minCount = 1) => http.get('/admin/results/bottom15', { params: { season_id: seasonId, min_count: minCount } })
export const apiRecompute = (roundId, confirmHistoricalEdit = false, operator) =>
  http.post('/admin/results/recompute', null, {
    params: {
      round_id: roundId,
      confirm_historical_edit: !!confirmHistoricalEdit,
      ...(operator ? { operator } : {}),
    },
  })

// 下载类链接无法带 header，用 query token 兜底
function withToken(url) {
  const token = localStorage.getItem(TOKEN_KEY)
  if (!token) return url
  return `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}

export const apiExportAbyssTableUrl = (roundId) => withToken(`/api/admin/export/abyss-table?round_id=${roundId}`)
export const apiAdvanceRound = (seasonId, currentRoundId) => http.post('/admin/advance-round', { season_id: seasonId, current_round_id: currentRoundId })

// 每周小队名单快照
export const apiSaveSquadRoster = (roundId) => http.post('/admin/squad-roster/save', { round_id: roundId })
export const apiSquadRosterStatus = (roundId) => http.get('/admin/squad-roster/status', { params: { round_id: roundId } })

// 导出
export const apiExportSquadsCsvUrl = () => withToken(`/api/admin/export/squads-csv`)
export const apiExportSquadImageUrl = (roundId) => withToken(`/api/admin/export/squad-table-image${roundId ? `?round_id=${roundId}` : ''}`)
export const apiExportTalismanLossCsvUrl = (roundId) => withToken(`/api/admin/export/talisman-loss-csv?round_id=${roundId}`)
export const apiExportLossStatsCsvUrl = (roundId) => withToken(`/api/admin/export/loss-stats-csv?round_id=${roundId}`)
export const apiExportLossStatsImageUrl = (roundId) => withToken(`/api/admin/export/loss-stats-image?round_id=${roundId}`)

// 丢符统计
export const apiLossStatsMatrix = (roundId) => http.get('/admin/loss-stats/matrix', { params: { round_id: roundId } })
export const apiLossStatsLayerInfo = (roundId) => http.get('/admin/loss-stats/layer-info', { params: { round_id: roundId } })
export const apiSaveLossStatsRoundInfo = (payload) => http.put('/admin/loss-stats/round-info', payload)

// 层配置（每层 Boss 血量 + 伤害比例，按轮次生效）
export const apiLayerConfigs = (roundId, seasonId) =>
  http.get('/admin/layer-configs', { params: { round_id: roundId, season_id: seasonId } })
export const apiSaveLayerConfigs = (layers, roundIds, seasonId, confirmHistoricalEdit = false, operator) =>
  http.put('/admin/layer-configs', {
    layers,
    round_ids: roundIds,
    season_id: seasonId,
    confirm_historical_edit: !!confirmHistoricalEdit,
    ...(operator ? { operator } : {}),
  })
export const apiRecomputeRound = (roundId, confirmHistoricalEdit = false, operator) =>
  http.post('/admin/results/recompute', null, {
    params: {
      round_id: roundId,
      confirm_historical_edit: !!confirmHistoricalEdit,
      ...(operator ? { operator } : {}),
    },
  })
export const apiSettleRound = (roundId, operator) =>
  http.post(`/admin/rounds/${roundId}/settle`, null, { params: operator ? { operator } : {} })
export const apiRoundSnapshot = (roundId) => http.get(`/admin/rounds/${roundId}/snapshot`)

// 符数推断
export const apiEnsureCurrentForecastRound = (createdBy) =>
  http.post('/admin/forecast/rounds/ensure-current', null, { params: { created_by: createdBy } })
export const apiForecastCurrent = (roundId) => http.get('/admin/forecast/current', { params: { round_id: roundId } })
export const apiForecastLayers = (roundId) => http.get('/admin/forecast/current/layers', { params: { round_id: roundId } })
export const apiForecastRun = (roundId, createdBy, options = {}) =>
  http.post('/admin/forecast/run', null, { params: { round_id: roundId, created_by: createdBy, ...options } })
export const apiForecastRecords = (params) => http.get('/admin/forecast/records', { params })
export const apiSimilarWeeks = (payload) => http.post('/admin/forecast/similar-weeks', payload)
export const apiForecastSettings = () => http.get('/admin/forecast/settings')
export const apiUpdateForecastSettings = (payload) => http.put('/admin/forecast/settings', payload)

// 赛季 Boss 名单（复用现有接口）
export const apiSeasonBossFieldSpec = () => http.get('/admin/season-bosses/field-spec')
export const apiSeasonBosses = (params) => http.get('/admin/season-bosses', { params })
export const apiSeasonBossesGrouped = (params) => http.get('/admin/season-bosses/grouped', { params })
export const apiMergeSeasonBosses = (payload) => http.post('/admin/season-bosses/merge', payload)
export const apiRematchSeasonBosses = (payload) => http.post('/admin/season-bosses/rematch', payload)
export const apiCreateSeasonBoss = (payload) => http.post('/admin/season-bosses', payload)
export const apiUpdateSeasonBoss = (id, payload) => http.put(`/admin/season-bosses/${id}`, payload)
export const apiDeleteSeasonBoss = (id) => http.delete(`/admin/season-bosses/${id}`)
export const apiBatchConfirmSeasonBosses = (payload) => http.post('/admin/season-bosses/batch-confirm', payload)
export const apiSeasonBossMatchPreview = (name, seasonId) =>
  http.get('/admin/season-bosses/match-preview', { params: { name, season_id: seasonId } })

// 属性等级 / 别名配置
export const apiForecastAttributes = () => http.get('/admin/forecast/attributes')
export const apiUpdateForecastAttributes = (payload) => http.put('/admin/forecast/attributes', payload)
export const apiPreviewForecastAttribute = (payload) => http.post('/admin/forecast/attributes/preview', payload)

// Agent 推断（大模型）
export const apiAgentModels = () => http.get('/admin/forecast/agent/models')
export const apiAgentUpdateModel = (modelId, payload) => http.patch(`/admin/forecast/agent/models/${modelId}`, payload)
export const apiAgentRun = (payload) => http.post('/admin/forecast/agent/run', payload)
export const apiAgentRunSync = (payload) => http.post('/admin/forecast/agent/run-sync', payload, { timeout: 240000 })
export const apiAgentTask = (taskId) => http.get(`/admin/forecast/agent/task/${taskId}`)
export const apiAgentLatestTask = () => http.get('/admin/forecast/agent/task/latest')
export const apiAgentHistory = (params) => http.get('/admin/forecast/agent/history', { params })
export const apiAgentPrompt = () => http.get('/admin/forecast/agent/prompt')
export const apiSaveAgentPrompt = (payload) => http.put('/admin/forecast/agent/prompt', payload)

// member
export const apiPublicResults = (roundId) => http.get('/member/results/public', { params: { round_id: roundId } })
export const apiMemberAbyssTable = (roundId) => http.get('/member/abyss-table', { params: { round_id: roundId } })
export const apiPersonal = (uid, seasonId) => http.get('/member/personal', { params: { uid, season_id: seasonId } })
