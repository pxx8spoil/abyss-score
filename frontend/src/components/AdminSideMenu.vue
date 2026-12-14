<template>
  <el-menu
    ref="menuRef"
    :default-active="route.path"
    :default-openeds="initialOpenGroups"
    :collapse="collapsed"
    :collapse-transition="false"
    router
    class="admin-menu"
    background-color="#304156"
    text-color="#bfcbd9"
    active-text-color="#409eff"
    @open="onGroupOpen"
    @close="onGroupClose"
    @select="$emit('select')"
  >
    <template v-if="identity.role">
      <template v-for="g in visibleGroups" :key="g.key">
        <!-- 分组下只有一个可见子项时直接平铺，不再套一层 -->
        <el-menu-item v-if="g.children.length === 1" :index="g.children[0].path">
          <el-icon><component :is="g.children[0].icon" /></el-icon>
          <template #title>{{ g.children[0].label }}</template>
        </el-menu-item>
        <el-sub-menu v-else :index="g.key">
          <template #title>
            <el-icon><component :is="g.icon" /></el-icon>
            <span>{{ g.label }}</span>
          </template>
          <el-menu-item v-for="m in g.children" :key="m.path" :index="m.path">
            <el-icon><component :is="m.icon" /></el-icon>
            <template #title>{{ m.label }}</template>
          </el-menu-item>
        </el-sub-menu>
      </template>
    </template>
  </el-menu>
</template>

<script setup>
import { ref, computed, watch, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { useIdentityStore } from '../stores/identity'

const props = defineProps({
  collapsed: { type: Boolean, default: false },
})
defineEmits(['select'])

const OPEN_GROUPS_KEY = 'abyss_menu_open_groups'

// 菜单结构：一级分组（非页面），二级为原有路由页面
const menuGroups = [
  {
    key: 'people',
    label: '人员与小队',
    icon: 'UserFilled',
    children: [
      { path: '/admin/roster', icon: 'User', label: '成员管理', adminOnly: true },
      { path: '/admin/squads', icon: 'Setting', label: '小队管理', adminOnly: true },
    ],
  },
  {
    key: 'entry',
    label: '成绩录入',
    icon: 'EditPen',
    children: [
      { path: '/admin/upload', icon: 'Upload', label: '上传战报', adminOnly: true },
      { path: '/admin/loss', icon: 'Edit', label: '填写丢符层数', adminOnly: false },
    ],
  },
  {
    key: 'analytics',
    label: '数据与分析',
    icon: 'DataAnalysis',
    children: [
      { path: '/admin/loss-stats', icon: 'DataLine', label: '丢符统计', adminOnly: true },
      { path: '/admin/full', icon: 'Trophy', label: '完整成绩', adminOnly: false },
      { path: '/admin/table', icon: 'Grid', label: '深渊表', adminOnly: false },
      { path: '/admin/bottom15', icon: 'Warning', label: '后15名预警', adminOnly: true },
    ],
  },
  {
    key: 'forecast',
    label: '符数推断',
    icon: 'TrendCharts',
    children: [
      { path: '/admin/forecast', icon: 'Calendar', label: '本周推断', adminOnly: true },
      { path: '/admin/forecast/similar', icon: 'Search', label: '相似周查询', adminOnly: true },
      { path: '/admin/forecast/layers', icon: 'List', label: '逐层方案', adminOnly: true },
      { path: '/admin/forecast/settings', icon: 'Setting', label: '规则配置', adminOnly: true },
      { path: '/admin/forecast/bosses', icon: 'Avatar', label: '赛季 Boss 名单', adminOnly: true },
      { path: '/admin/forecast/attributes', icon: 'PriceTag', label: '属性配置', adminOnly: true },
      { path: '/admin/forecast/agent', icon: 'MagicStick', label: 'Agent 推断', adminOnly: true },
    ],
  },
]

const route = useRoute()
const identity = useIdentityStore()
const menuRef = ref()

const visibleGroups = computed(() =>
  menuGroups
    .map((g) => ({ ...g, children: g.children.filter((m) => !m.adminOnly || identity.isAdmin) }))
    .filter((g) => g.children.length > 0)
)

// 只有真正渲染成子菜单的分组才能调用 el-menu 的 open()
const submenuKeys = computed(() => new Set(visibleGroups.value.filter((g) => g.children.length > 1).map((g) => g.key)))

const activeGroupKey = computed(() => {
  const g = visibleGroups.value.find((grp) => grp.children.some((m) => m.path === route.path))
  return g ? g.key : ''
})

function loadOpenGroups() {
  try {
    const raw = JSON.parse(localStorage.getItem(OPEN_GROUPS_KEY) || '[]')
    return Array.isArray(raw) ? raw.filter((k) => typeof k === 'string') : []
  } catch {
    return []
  }
}

// 初始展开：记忆的分组 + 当前页面所属分组
const openGroups = ref([...new Set([...loadOpenGroups(), activeGroupKey.value].filter(Boolean))])
const initialOpenGroups = openGroups.value.slice()

function persistOpenGroups() {
  localStorage.setItem(OPEN_GROUPS_KEY, JSON.stringify(openGroups.value))
}

function onGroupOpen(index) {
  if (!openGroups.value.includes(index)) openGroups.value.push(index)
  persistOpenGroups()
}

function onGroupClose(index) {
  openGroups.value = openGroups.value.filter((k) => k !== index)
  persistOpenGroups()
}

// 路由变化 / 身份确定后，恢复记忆的分组并展开当前页所属分组
watch(
  () => [route.path, identity.role],
  async () => {
    await nextTick()
    openGroups.value.forEach((key) => {
      if (submenuKeys.value.has(key)) menuRef.value?.open(key)
    })
    const key = activeGroupKey.value
    if (key && submenuKeys.value.has(key)) menuRef.value?.open(key)
  }
)

// 从图标态切回展开态时，恢复记忆中的展开分组
watch(
  () => props.collapsed,
  async (val) => {
    if (val) return
    await nextTick()
    openGroups.value.forEach((key) => {
      if (submenuKeys.value.has(key)) menuRef.value?.open(key)
    })
  }
)
</script>

<style scoped>
.admin-menu {
  border-right: none;
  width: 100%;
}
.admin-menu:not(.el-menu--collapse) {
  width: 100%;
}
</style>
