<template>
  <div class="layer-wrap" v-loading="loading">
    <div class="layer-tip">数据来源：丢符统计 · 深渊层信息（统一起始层 60，字段与口径一致）</div>
    <el-table
      :data="rows"
      border
      size="small"
      :header-cell-style="{ background: '#fff3cd' }"
      :row-class-name="rowClass"
      :cell-class-name="cellClass"
    >
      <el-table-column label="层数" prop="layer" width="70" align="center" />
      <el-table-column label="血量(万)" prop="hp" width="90" align="center" />
      <el-table-column label="Boss" prop="boss_name" width="160">
        <template #default="{ row }">{{ row.boss_name || '—' }}</template>
      </el-table-column>
      <el-table-column label="属性" prop="boss_attribute" width="100" align="center">
        <template #default="{ row }">{{ row.boss_attribute || '—' }}</template>
      </el-table-column>
      <el-table-column label="次数" prop="times" width="80" align="center" />
      <el-table-column label="丢符数" prop="lost_count" width="90" align="center" />
      <el-table-column label="剩余血量(万)" prop="remaining_hp" width="120" align="center" />
      <el-table-column label="人均血量" prop="avg_hp" width="100" align="center" />
    </el-table>
  </div>
</template>

<script setup>
defineProps({
  rows: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
})

function rowClass({ row }) {
  return row.__isSummary ? 'sum-row' : ''
}

function cellClass({ row, column }) {
  if (row.__isSummary) {
    return column.property === 'lost_count' ? 'sum-cell-red' : 'sum-cell'
  }
  return column.property === 'lost_count' && Number(row.lost_count) > 0 ? 'cell-red' : ''
}
</script>

<style scoped>
.layer-wrap { padding: 4px 12px 12px; }
.layer-tip { color: #909399; font-size: 12px; margin: 4px 0 8px; }
:deep(td.cell-red .cell) { color: #e64343; font-weight: bold; }
:deep(tr.sum-row td.el-table__cell) { background: #ffe0e0 !important; }
:deep(td.sum-cell .cell) { font-weight: bold; color: #303133; }
:deep(td.sum-cell-red .cell) { font-weight: bold; color: #e64343; }
</style>
