<template>
  <router-view />
</template>

<script setup>
</script>

<style>
html, body, #app { margin: 0; padding: 0; height: 100%; }
body { font-family: -apple-system, "Microsoft YaHei", sans-serif; background: #f5f7fa; }

/* ===== 手机适配（≤768px）===== */
@media (max-width: 768px) {
  /* 主区域留白收紧 */
  .el-main { padding: 10px !important; }

  /* 卡片内边距收紧 */
  .el-card { border-radius: 6px; }
  .el-card__body { padding: 12px !important; }
  h2 { font-size: 17px; margin: 0 0 10px; }

  /* 行内表单改为逐项换行，select 不再挤在一行 */
  .el-form--inline .el-form-item {
    display: flex;
    margin-right: 0;
    margin-bottom: 12px;
    width: 100%;
  }
  .el-form--inline .el-form-item__content {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .el-form--inline .el-form-item__content .el-select,
  .el-form--inline .el-form-item__content .el-input {
    width: 100% !important;
    max-width: 260px;
  }

  /* 按钮组允许换行 */
  .el-form--inline .el-form-item:last-child .el-form-item__content { gap: 8px; }

  /* 宽对话框按屏宽收窄 */
  .el-dialog { width: 92% !important; margin-top: 6vh !important; }
  .el-dialog__body { padding: 12px 16px; }

  /* 表格紧凑字号，超出宽度由表格自身横向滚动 */
  .el-table { font-size: 12px; width: 100% !important; }
  .el-table .cell { padding-left: 6px; padding-right: 6px; }

  /* 标记了 stack-cols 的栅格行：小屏全部单列堆叠 */
  .stack-cols > .el-col {
    max-width: 100%;
    flex: 0 0 100%;
    margin-bottom: 10px;
  }

  /* 分页紧凑 */
  .el-pagination { flex-wrap: wrap; justify-content: center; row-gap: 6px; }

  /* 描述列表超宽时横向滚动 */
  .el-descriptions { overflow-x: auto; }

  /* 页签头可横向滚动 */
  .el-tabs__nav-wrap { overflow-x: auto; }
}
</style>
