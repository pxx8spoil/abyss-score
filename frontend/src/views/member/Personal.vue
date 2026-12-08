<template>
  <div>
    <el-card>
      <h2>个人成绩查询</h2>
      <el-form inline>
        <el-form-item label="UID">
          <el-input v-model="uid" placeholder="输入游戏UID" style="width: 200px" @keyup.enter="load" />
        </el-form-item>
        <el-form-item label="赛季">
          <el-select v-model="seasonId" clearable placeholder="全部赛季" style="width: 160px">
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load">查询</el-button>
        </el-form-item>
      </el-form>
      <el-alert v-if="!rows.length && searched" type="info" :closable="false" show-icon>未找到该 UID 的成绩记录。</el-alert>
      <el-table v-if="rows.length" :data="rows" border>
        <el-table-column label="日期" prop="round_date" width="120" />
        <el-table-column label="周次" prop="week_key" width="140" />
        <el-table-column label="昵称" prop="nickname" />
        <el-table-column label="小队" width="90">
          <template #default="{ row }">{{ row.squad_no != null ? `第${row.squad_no}队` : '未分配' }}</template>
        </el-table-column>
        <el-table-column label="原排名" prop="raw_rank" width="80" />
        <el-table-column label="去符名次" prop="net_rank" width="90" />
        <el-table-column label="原始伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.raw_damage) }}</template>
        </el-table-column>
        <el-table-column label="去符伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.net_damage) }}</template>
        </el-table-column>
        <el-table-column label="波动" width="80">
          <template #default="{ row }">
            <span :style="{color: row.rank_delta>0?'#67c23a':(row.rank_delta<0?'#f56c6c':'#909399')}">{{ row.rank_delta>0?'+':'' }}{{ row.rank_delta }}</span>
          </template>
        </el-table-column>
        <el-table-column label="后15" width="70">
          <template #default="{ row }"><el-tag v-if="row.is_bottom15" type="danger" size="small">后15</el-tag></template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { apiSeasons, apiPersonal } from '../../api'

const seasons = ref([])
const seasonId = ref(null)
const uid = ref('')
const rows = ref([])
const searched = ref(false)

function formatNum(n) { return Number(n).toLocaleString() }
async function loadSeasons() { seasons.value = await apiSeasons() }
async function load() {
  if (!uid.value) { ElMessage.warning('请输入UID'); return }
  try {
    rows.value = await apiPersonal(Number(uid.value), seasonId.value ?? undefined)
    searched.value = true
  } catch (e) { ElMessage.error(e.message); rows.value = []; searched.value = true }
}
onMounted(loadSeasons)
</script>
