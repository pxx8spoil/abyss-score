<template>
  <div>
    <el-card>
      <h2>后15名劝退预警</h2>
      <p class="tip">长期处于后15名的成员需管理关注/劝退。统计当前赛季内累计后15名次数。</p>
      <el-form inline>
        <el-form-item label="赛季">
          <el-select v-model="seasonId" @change="load" style="width: 160px" clearable>
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="最少次数">
          <el-input-number v-model="minCount" :min="1" :max="20" @change="load" />
        </el-form-item>
      </el-form>
      <el-table :data="rows" border>
        <el-table-column label="UID" prop="uid" width="140" />
        <el-table-column label="昵称" prop="nickname" />
        <el-table-column label="小队" width="100">
          <template #default="{ row }">{{ row.squad_no != null ? `第${row.squad_no}队` : '未分配' }}</template>
        </el-table-column>
        <el-table-column label="后15名次数" prop="bottom15_count" width="120" sortable />
        <el-table-column label="总轮数" prop="total_rounds" width="100" />
        <el-table-column label="占比" width="100">
          <template #default="{ row }">{{ ((row.bottom15_count / row.total_rounds) * 100).toFixed(0) }}%</template>
        </el-table-column>
        <el-table-column label="后15名轮次">
          <template #default="{ row }">
            <el-tag v-for="w in row.bottom15_rounds" :key="w" size="small" style="margin: 2px">{{ w }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { apiSeasons, apiBottom15 } from '../../api'

const seasons = ref([])
const seasonId = ref(null)
const minCount = ref(1)
const rows = ref([])

async function loadSeasons() {
  seasons.value = await apiSeasons()
  if (seasons.value.length) { seasonId.value = seasons.value[0].id; load() }
}
async function load() {
  rows.value = await apiBottom15(seasonId.value ?? undefined, minCount.value)
}
onMounted(loadSeasons)
</script>

<style scoped>
.tip { color: #909399; font-size: 13px; }
</style>
