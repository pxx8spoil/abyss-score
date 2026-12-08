<template>
  <div>
    <el-card>
      <h2>总成绩排名（去符后）</h2>
      <el-form inline>
        <el-form-item label="赛季">
          <el-select v-model="seasonId" @change="loadRounds" style="width: 160px">
            <el-option v-for="s in seasons" :key="s.id" :label="s.season_code" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="轮次">
          <el-select v-model="roundId" @change="load" style="width: 240px">
            <el-option v-for="r in rounds" :key="r.id" :label="`${r.round_date} (${r.week_key})`" :value="r.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <el-table :data="rows" border height="600">
        <el-table-column label="名次" prop="net_rank" width="80" />
        <el-table-column label="原排名" prop="raw_rank" width="80" />
        <el-table-column label="UID" prop="uid" width="130" />
        <el-table-column label="昵称" prop="nickname" />
        <el-table-column label="小队" width="90">
          <template #default="{ row }">{{ row.squad_no != null ? `第${row.squad_no}队` : '未分配' }}</template>
        </el-table-column>
        <el-table-column label="原始伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.raw_damage) }}</template>
        </el-table-column>
        <el-table-column label="去符后伤害" width="120">
          <template #default="{ row }">{{ formatNum(row.net_damage) }}</template>
        </el-table-column>
        <el-table-column label="波动" width="80">
          <template #default="{ row }">
            <span :style="{color: row.rank_delta>0?'#67c23a':(row.rank_delta<0?'#f56c6c':'#909399')}">{{ row.rank_delta>0?'+':'' }}{{ row.rank_delta }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { apiSeasons, apiRounds, apiPublicResults } from '../../api'

const seasons = ref([])
const seasonId = ref(null)
const rounds = ref([])
const roundId = ref(null)
const rows = ref([])

function formatNum(n) { return Number(n).toLocaleString() }
async function loadSeasons() {
  seasons.value = await apiSeasons()
  if (seasons.value.length) { seasonId.value = seasons.value[0].id; loadRounds() }
}
async function loadRounds() {
  if (!seasonId.value) return
  rounds.value = await apiRounds(seasonId.value)
  if (rounds.value.length) { roundId.value = rounds.value[0].id; load() }
}
async function load() {
  if (!roundId.value) return
  rows.value = await apiPublicResults(roundId.value)
}
onMounted(loadSeasons)
</script>
