<template>
  <el-container class="admin-shell">
    <el-aside :width="collapsed ? '64px' : '210px'" class="side-desktop">
      <div class="logo" :class="{ mini: collapsed }">{{ collapsed ? '深渊' : '深渊管理端' }}</div>
      <AdminSideMenu :collapsed="collapsed" />
    </el-aside>

    <!-- 手机端抽屉菜单 -->
    <el-drawer v-model="sidebarOpen" direction="ltr" :size="220" :with-header="false" class="side-drawer">
      <div class="logo">深渊管理端</div>
      <AdminSideMenu @select="closeSidebar" />
    </el-drawer>

    <el-container>
      <el-header class="topbar">
        <div class="topbar-left">
          <el-button class="menu-toggle" circle size="default" @click="sidebarOpen = true">
            <el-icon><Expand /></el-icon>
          </el-button>
          <el-button class="collapse-toggle" circle size="default" :title="collapsed ? '展开侧栏' : '收起侧栏'" @click="toggleCollapsed">
            <el-icon><Expand v-if="collapsed" /><Fold v-else /></el-icon>
          </el-button>
          <div class="field">赛季：
            <el-select v-if="season.seasons.length" v-model="season.currentSeasonId" @change="onSeasonChange" size="default" class="season-select">
              <el-option v-for="s in season.seasons" :key="s.id" :label="s.season_code" :value="s.id" />
            </el-select>
            <el-tooltip v-if="identity.isAdmin" content="赛季管理（新增/改名）" placement="top">
              <el-button circle size="small" style="margin-left: 8px" @click="openSeasonDlg">
                <el-icon><Setting /></el-icon>
              </el-button>
            </el-tooltip>
          </div>
          <div class="field">轮次：
            <el-select v-if="season.rounds.length" v-model="season.currentRoundId" @change="season.setRound" size="default" class="round-select">
              <el-option v-for="r in season.rounds" :key="r.id" :label="`${r.round_date} (${r.week_key})`" :value="r.id" />
            </el-select>
            <span v-else style="color:#c0c4cc;font-size:13px">该赛季暂无战报</span>
          </div>
        </div>
        <div class="topbar-right">
          <div>身份：<el-tag :type="identity.role ? 'success' : 'info'">{{ identity.label || '未选择' }}</el-tag></div>
          <el-button v-if="identity.role" link type="danger" @click="onLogout">切换身份</el-button>
        </div>
      </el-header>
      <el-main>
        <router-view />
      </el-main>
    </el-container>

    <!-- 赛季管理：新增 / 改名 / 切换当前赛季（仅管理员） -->
    <el-dialog v-model="seasonDlgVisible" title="赛季管理" width="460px" append-to-body>
      <el-form label-width="92px" @submit.prevent>
        <el-form-item label="新增赛季">
          <el-input v-model="newSeasonCode" placeholder="如 S17" maxlength="16" style="width: 170px" @keyup.enter="addSeason" />
          <el-checkbox v-model="newSeasonActive" style="margin-left: 12px">设为当前赛季</el-checkbox>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="seasonSaving" @click="addSeason">新增</el-button>
        </el-form-item>
      </el-form>
      <el-divider style="margin: 6px 0 14px" />
      <el-table :data="season.seasons" size="small" border style="width: 100%">
        <el-table-column label="赛季名称">
          <template #default="{ row }">
            <el-input v-if="editingId === row.id" v-model="editingCode" size="small" maxlength="16" @keyup.enter="saveRename(row)" />
            <span v-else>{{ row.season_code }}</span>
          </template>
        </el-table-column>
        <el-table-column label="当前赛季" width="84" align="center">
          <template #default="{ row }">
            <el-switch :model-value="!!row.is_active" :loading="seasonSaving" @change="(v) => toggleActive(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110" align="center">
          <template #default="{ row }">
            <template v-if="editingId === row.id">
              <el-button link type="primary" size="small" @click="saveRename(row)">保存</el-button>
              <el-button link size="small" @click="editingId = 0">取消</el-button>
            </template>
            <el-button v-else link type="primary" size="small" @click="startRename(row)">改名</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>
  </el-container>
</template>

<script setup>
import { ref, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useIdentityStore } from '../stores/identity'
import { useSeasonStore } from '../stores/season'
import { useRouter, useRoute } from 'vue-router'
import { apiCreateSeason, apiUpdateSeason } from '../api'
import AdminSideMenu from '../components/AdminSideMenu.vue'
const identity = useIdentityStore()
const season = useSeasonStore()
const router = useRouter()
const route = useRoute()

// 手机端抽屉菜单
const sidebarOpen = ref(false)

function closeSidebar() {
  sidebarOpen.value = false
}

// 路由变化（点击菜单、前进/后退）时收起抽屉，避免残留遮挡页面
watch(
  () => route.fullPath,
  () => closeSidebar()
)

// 侧栏图标态（localStorage 记忆；首次访问时窄屏默认收起）
const COLLAPSE_KEY = 'abyss_sidebar_collapsed'
const storedCollapse = localStorage.getItem(COLLAPSE_KEY)
const collapsed = ref(storedCollapse != null ? storedCollapse === '1' : window.innerWidth <= 1024)

function toggleCollapsed() {
  collapsed.value = !collapsed.value
  localStorage.setItem(COLLAPSE_KEY, collapsed.value ? '1' : '0')
}

// 赛季管理对话框
const seasonDlgVisible = ref(false)
const seasonSaving = ref(false)
const newSeasonCode = ref('')
const newSeasonActive = ref(true)
const editingId = ref(0)
const editingCode = ref('')

async function onSeasonChange(id) {
  await season.setSeason(id)
}

function openSeasonDlg() {
  editingId.value = 0
  newSeasonCode.value = ''
  newSeasonActive.value = true
  seasonDlgVisible.value = true
}

async function addSeason() {
  const code = newSeasonCode.value.trim()
  if (!code) {
    ElMessage.warning('请输入赛季名称，如 S17')
    return
  }
  seasonSaving.value = true
  try {
    const res = await apiCreateSeason({ season_code: code, is_active: newSeasonActive.value })
    ElMessage.success(`已新增赛季 ${code}`)
    newSeasonCode.value = ''
    await season.loadSeasons()
    if (res.is_active) await season.setSeason(res.id)
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    seasonSaving.value = false
  }
}

function startRename(row) {
  editingId.value = row.id
  editingCode.value = row.season_code
}

async function saveRename(row) {
  const code = editingCode.value.trim()
  if (!code) {
    ElMessage.warning('赛季名称不能为空')
    return
  }
  if (code === row.season_code) {
    editingId.value = 0
    return
  }
  seasonSaving.value = true
  try {
    await apiUpdateSeason(row.id, { season_code: code })
    ElMessage.success('已修改赛季名称')
    editingId.value = 0
    await season.loadSeasons()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    seasonSaving.value = false
  }
}

async function toggleActive(row, value) {
  seasonSaving.value = true
  try {
    const res = await apiUpdateSeason(row.id, { is_active: value })
    ElMessage.success(value ? `已切换当前赛季为 ${row.season_code}` : `已取消 ${row.season_code} 的当前赛季标记`)
    await season.loadSeasons()
    if (res.is_active) await season.setSeason(row.id)
  } catch (e) {
    ElMessage.error(e.message)
    await season.loadSeasons()  // 失败时回滚开关状态
  } finally {
    seasonSaving.value = false
  }
}

function onLogout() {
  identity.clear()
  router.push('/admin/select')
}

onMounted(async () => {
  await season.loadSeasons()
})
</script>

<style scoped>
.admin-shell { height: 100vh; }
.side-desktop { background: #304156; transition: width .2s; overflow-x: hidden; }
.logo { color: #fff; font-size: 18px; font-weight: bold; padding: 20px 16px; text-align: center; border-bottom: 1px solid #3a4a5e; white-space: nowrap; overflow: hidden; }
.logo.mini { font-size: 15px; padding: 20px 4px; }

.topbar {
  background: #fff;
  border-bottom: 1px solid #e6e6e6;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.topbar-left { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
.topbar-right { display: flex; align-items: center; gap: 12px; white-space: nowrap; }
.menu-toggle { display: none; }
.collapse-toggle { display: inline-flex; }
.season-select { width: 120px; }
.round-select { width: 220px; }

/* 抽屉内深色菜单 */
.side-drawer :deep(.el-drawer) { background: #304156; }
.side-drawer :deep(.el-drawer__body) { padding: 0; overflow-y: auto; }
.side-drawer .logo { background: #304156; }

/* 手机适配 */
@media (max-width: 768px) {
  .side-desktop { display: none; }
  .menu-toggle { display: inline-flex; }
  .collapse-toggle { display: none; }
  .topbar {
    height: auto;
    min-height: 50px;
    padding: 8px 12px;
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
  }
  .topbar-left { gap: 8px 12px; width: 100%; }
  .topbar-right { width: 100%; justify-content: flex-end; }
  .field { display: inline-flex; align-items: center; font-size: 14px; }
  .season-select { width: 104px; }
  .round-select { width: 196px; max-width: calc(100vw - 110px); }
}
</style>
