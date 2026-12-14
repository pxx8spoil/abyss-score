import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  {
    path: '/',
    component: () => import('../layouts/MemberLayout.vue'),
    children: [
      { path: '', redirect: '/table' },
      { path: 'results', name: 'member_results', component: () => import('../views/member/MemberResults.vue') },
      { path: 'table', name: 'member_table', component: () => import('../views/member/MemberAbyssTable.vue') },
      { path: 'personal', name: 'member_personal', component: () => import('../views/member/Personal.vue') },
    ],
  },
  {
    path: '/admin',
    component: () => import('../layouts/AdminLayout.vue'),
    children: [
      { path: '', redirect: '/admin/select' },
      { path: 'select', name: 'admin_select', component: () => import('../views/admin/IdentitySelect.vue') },
      { path: 'roster', name: 'admin_roster', component: () => import('../views/admin/RosterManage.vue') },
      { path: 'squads', name: 'admin_squads', component: () => import('../views/admin/SquadManage.vue') },
      { path: 'upload', name: 'admin_upload', component: () => import('../views/admin/BattleUpload.vue') },
      { path: 'loss', name: 'admin_loss', component: () => import('../views/admin/TalismanLoss.vue') },
      { path: 'loss-stats', name: 'admin_loss_stats', component: () => import('../views/admin/LossStats.vue') },
      { path: 'full', name: 'admin_full', component: () => import('../views/admin/FullResults.vue') },
      { path: 'table', name: 'admin_table', component: () => import('../views/admin/AbyssTable.vue') },
      { path: 'bottom15', name: 'admin_bottom15', component: () => import('../views/admin/Bottom15.vue') },
      { path: 'forecast', name: 'admin_forecast', component: () => import('../views/admin/ForecastCurrent.vue') },
      { path: 'forecast/similar', name: 'admin_forecast_similar', component: () => import('../views/admin/SimilarWeeks.vue') },
      { path: 'forecast/layers', name: 'admin_forecast_layers', component: () => import('../views/admin/ForecastLayers.vue') },
      { path: 'forecast/settings', name: 'admin_forecast_settings', component: () => import('../views/admin/ForecastSettings.vue') },
      { path: 'forecast/bosses', name: 'admin_forecast_bosses', component: () => import('../views/admin/ForecastBosses.vue') },
      { path: 'forecast/attributes', name: 'admin_forecast_attributes', component: () => import('../views/admin/ForecastAttributes.vue') },
      { path: 'forecast/agent', name: 'admin_forecast_agent', component: () => import('../views/admin/AgentForecast.vue') },
    ],
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

// 管理端路由守卫：未选身份时重定向到身份选择页；丢符统计仅管理员可访问
router.beforeEach((to) => {
  if (to.path.startsWith('/admin') && to.path !== '/admin/select') {
    const role = localStorage.getItem('abyss_role')
    if (!role) {
      return { path: '/admin/select' }
    }
    if (to.path === '/admin/loss-stats' && role !== 'admin') {
      return { path: '/admin/loss' }
    }
    // 符数推断仅管理员可用
    if (to.path.startsWith('/admin/forecast') && role !== 'admin') {
      return { path: '/admin/loss' }
    }
  }
  return true
})

export default router
