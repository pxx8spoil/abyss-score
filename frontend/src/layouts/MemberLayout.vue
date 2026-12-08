<template>
  <el-container class="member-shell">
    <el-header class="m-header">
      <div class="m-title">深渊成绩 · 队员端</div>
      <el-menu :default-active="$route.path" mode="horizontal" router background-color="#409eff" text-color="#fff" active-text-color="#ffd04b" class="m-menu">
        <el-menu-item index="/table">深渊表</el-menu-item>
        <el-menu-item index="/results">总成绩</el-menu-item>
        <el-menu-item index="/personal">个人成绩</el-menu-item>
      </el-menu>
      <span class="m-brand">魔娜丽鲨࿐ོ 深渊成绩</span>
    </el-header>
    <el-main>
      <router-view />
    </el-main>
  </el-container>
</template>

<script setup>
</script>

<style scoped>
.member-shell { height: 100vh; }
.m-header {
  background: #409eff;
  color: #fff;
  display: flex;
  align-items: center;
  gap: 24px;
}
.m-title { font-size: 18px; font-weight: bold; white-space: nowrap; }
.m-menu { flex: 1; min-width: 0; border-bottom: none; }
.m-brand { color: #fff; opacity: .7; font-size: 13px; white-space: nowrap; }

@media (max-width: 768px) {
  .m-header {
    height: auto;
    min-height: 50px;
    padding: 8px 10px;
    flex-wrap: wrap;
    gap: 6px 12px;
  }
  .m-title { font-size: 16px; }
  .m-menu {
    order: 3;
    flex: 0 0 100%;
    display: flex;
    flex-wrap: nowrap;
    overflow-x: auto;
    overflow-y: hidden;
  }
  .m-menu :deep(.el-menu-item) { float: none; flex: 0 0 auto; padding: 0 16px; }
  .m-brand { margin-left: auto; }
}
</style>
