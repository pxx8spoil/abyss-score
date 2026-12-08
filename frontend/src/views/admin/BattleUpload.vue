<template>
  <div>
    <el-card>
      <h2>上传官方战报</h2>
      <p class="tip">上传官方深渊战报 xlsx。自动解析标题日期、双匹配成员（UID+昵称）、计算去符后成绩。</p>
      <el-form label-width="100px" inline>
        <el-form-item label="赛季ID">
          <el-input v-model="form.seasonId" placeholder="留空用活跃赛季" style="width: 160px" />
        </el-form-item>
        <el-form-item label="周次">
          <el-input v-model="form.weekKey" placeholder="如 S16-W03，留空自动" style="width: 200px" />
        </el-form-item>
      </el-form>
      <el-upload
        drag
        accept=".xlsx"
        :auto-upload="false"
        :on-change="onChange"
        :show-file-list="false"
      >
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div class="el-upload__text">拖拽 xlsx 到此处 或 <em>点击选择</em></div>
      </el-upload>
      <div v-if="file" style="margin-top: 12px">
        已选择：{{ file.name }}
        <el-button type="primary" :loading="loading" @click="doUpload" style="margin-left: 12px">开始上传</el-button>
      </div>
    </el-card>

    <el-card v-if="result" style="margin-top: 16px">
      <h3>上传结果</h3>
      <el-descriptions :column="2" border>
        <el-descriptions-item label="轮次ID">{{ result.round_id }}</el-descriptions-item>
        <el-descriptions-item label="日期">{{ result.round_date }}</el-descriptions-item>
        <el-descriptions-item label="周次">{{ result.week_key }}</el-descriptions-item>
        <el-descriptions-item label="总行数">{{ result.total_rows }}</el-descriptions-item>
        <el-descriptions-item label="匹配成员数">{{ result.matched_members }}</el-descriptions-item>
        <el-descriptions-item label="新建成员数">{{ result.new_members_auto_created }}</el-descriptions-item>
        <el-descriptions-item label="昵称不一致数">{{ result.nickname_mismatches }}</el-descriptions-item>
        <el-descriptions-item label="计算结果数">{{ result.computed_results }}</el-descriptions-item>
      </el-descriptions>
      <div v-if="result.unassigned_uids?.length" style="margin-top: 12px">
        <el-alert type="warning" :closable="false" show-icon>
          未分配小队的 UID 共 {{ result.unassigned_uids.length }} 个，请到「小队/成员管理」分配。
        </el-alert>
      </div>
      <div v-if="result.mismatches_detail?.length" style="margin-top: 12px">
        <el-alert type="info" :closable="false" show-icon title="昵称不一致明细（需管理确认）">
          <div v-for="(m, i) in result.mismatches_detail.slice(0,10)" :key="i" style="font-size: 12px">
            UID {{ m.uid }}：战报「{{ m.nickname_in_report }}」 vs 当前「{{ m.current_nickname || '(新)' }}」({{ m.reason }})
          </div>
        </el-alert>
      </div>
      <div style="margin-top: 12px">
        <el-button type="primary" @click="$router.push('/admin/full')">查看完整成绩</el-button>
        <el-button @click="$router.push('/admin/table')">查看深渊表</el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, reactive } from 'vue'
import { ElMessage } from 'element-plus'
import { apiUploadReport } from '../../api'

const form = reactive({ seasonId: '', weekKey: '' })
const file = ref(null)
const loading = ref(false)
const result = ref(null)

function onChange(uploadFile) {
  file.value = uploadFile.raw
}
async function doUpload() {
  if (!file.value) return
  loading.value = true
  try {
    const payload = {}
    if (form.seasonId) payload.seasonId = Number(form.seasonId)
    if (form.weekKey) payload.weekKey = form.weekKey
    result.value = await apiUploadReport(file.value, payload)
    ElMessage.success('上传并计算完成')
  } catch (e) {
    ElMessage.error('上传失败：' + e.message)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.tip { color: #909399; font-size: 13px; }
</style>
