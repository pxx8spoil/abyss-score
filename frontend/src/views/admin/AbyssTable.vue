<template>
  <div>
    <el-card>
      <h2>深渊表（管理版）</h2>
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
        <el-form-item>
          <el-button @click="exportUrl">导出CSV</el-button>
          <el-button type="primary" @click="exportImage">导出高清图片</el-button>
        </el-form-item>
      </el-form>
      <div v-if="table">
        <h3 style="margin:8px 0">
          {{ table.round_date }} ({{ table.week_key }})
          <el-tag v-if="table.is_locked" type="warning" effect="dark" style="margin-left:8px">已结算锁定</el-tag>
          <span v-if="snapshotInfo" style="margin-left:8px;font-size:12px;color:#909399">{{ snapshotInfo }}</span>
        </h3>
        <el-alert v-if="table.pending_squads && table.pending_squads.length > 0" type="warning" :closable="false" show-icon style="margin-bottom: 12px">
          <template #title>
            <span>还有 {{ table.pending_squads.length }} 个小队没填写丢符层数：
              <el-tag v-for="sn in table.pending_squads" :key="sn" size="small" style="margin-left:4px">第{{ sn }}队</el-tag>
            </span>
          </template>
        </el-alert>
        <el-row :gutter="12" class="stack-cols">
          <el-col v-for="sq in table.squads" :key="String(sq.squad_no)" :span="12" style="margin-bottom:12px">
            <el-card shadow="hover">
              <div class="squad-head">
                <span class="squad-name">{{ sq.squad_no == null ? '未分配小队' : `第${sq.squad_no}队` }}</span>
                <span class="squad-stat">平均排名 <b>{{ sq.avg_rank }}</b> · {{ sq.member_count }}人 · 后15名 {{ sq.bottom15_count }}人</span>
              </div>
              <el-table :data="sq.members" size="small" border :row-class-name="rowClass">
                <el-table-column label="名次" width="60">
                  <template #default="{ row }">
                    <span :class="{ 'b15': row.red_bottom15 }">{{ row.net_rank }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="原" prop="raw_rank" width="50" />
                <el-table-column label="昵称">
                  <template #default="{ row }">
                    <span v-if="row.is_captain" style="color:#e6a23c;font-weight:bold;">★ </span>
                    <span :class="{ 'b15': row.red_bottom15 }">{{ row.nickname }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="丢符" prop="lost_layer" width="60" />
                <el-table-column label="去符伤害" width="110">
                  <template #default="{ row }">{{ formatNum(row.net_damage) }}</template>
                </el-table-column>
                <el-table-column label="波动" width="60">
                  <template #default="{ row }">
                    <span :style="{color: row.rank_delta>0?'#67c23a':(row.rank_delta<0?'#f56c6c':'#909399')}">{{ row.rank_delta>0?'+':'' }}{{ row.rank_delta }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </el-card>
          </el-col>
        </el-row>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { apiSeasons, apiRounds, apiAdminAbyssTable, apiExportAbyssTableUrl } from '../../api'
import { snapshotTimeText } from '../../utils/snapshotTime'

const seasons = ref([])
const seasonId = ref(null)
const rounds = ref([])
const roundId = ref(null)
const table = ref(null)
const snapshotInfo = computed(() => snapshotTimeText(table.value))

function formatNum(n) { return Number(n).toLocaleString() }
function rowClass({ row }) { return row.red_bottom15 ? 'row-bottom15' : '' }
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
  table.value = await apiAdminAbyssTable(roundId.value)
}
function exportUrl() { if (roundId.value) window.open(apiExportAbyssTableUrl(roundId.value), '_blank') }
function exportImage() { if (roundId.value) window.open(`/api/admin/export/abyss-table-image?round_id=${roundId.value}`, '_blank') }
onMounted(loadSeasons)
</script>

<style scoped>
.squad-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.squad-name { font-size: 16px; font-weight: bold; color: #303133; }
.squad-stat { color: #909399; font-size: 13px; }
:deep(.el-table .row-bottom15 td) {
  background-color: #fef0f0 !important;
  color: #e63d3d !important;
  font-weight: bold !important;
}
:deep(.el-table .row-bottom15 td .cell) {
  color: #e63d3d !important;
  font-weight: bold !important;
}
</style>
