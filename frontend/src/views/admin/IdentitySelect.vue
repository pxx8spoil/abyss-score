<template>
  <div class="wrap">
    <el-card>
      <h2>选择身份</h2>
      <p class="tip">无登录，仅前端记忆身份。管理端需输入密码，请保密。</p>
      <el-form label-width="100px">
        <el-form-item label="身份">
          <el-radio-group v-model="form.role">
            <el-radio value="admin">管理</el-radio>
            <el-radio value="captain">队长</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.role === 'admin'" label="管理密码">
          <el-input v-model="form.password" type="password" show-password placeholder="请输入管理密码" style="width: 240px" @keyup.enter="onEnter" />
        </el-form-item>
        <el-form-item v-if="form.role === 'captain'" label="小队编号">
          <el-select v-model="form.squadNo" placeholder="选择小队" style="width: 200px">
            <el-option v-for="n in 10" :key="n" :label="`第${n-1}队`" :value="n-1" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" @click="onEnter">进入</el-button>
          <el-button @click="goHome">返回首页</el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useIdentityStore } from '../../stores/identity'
import { apiVerifyPassword } from '../../api'

const router = useRouter()
const identity = useIdentityStore()
const form = reactive({
  role: identity.role || 'admin',
  squadNo: identity.squadNo >= 0 ? identity.squadNo : 0,
  password: '',
})
const loading = ref(false)

async function onEnter() {
  if (form.role === 'admin') {
    if (!form.password) {
      ElMessage.warning('请输入管理密码')
      return
    }
    loading.value = true
    try {
      const r = await apiVerifyPassword(form.password)
      if (!r.ok) {
        ElMessage.error('密码错误')
        return
      }
      identity.setAdmin()
      router.push('/admin/upload')
    } catch (e) {
      ElMessage.error(e.message)
    } finally {
      loading.value = false
    }
  } else {
    if (form.squadNo == null) return
    identity.setCaptain(form.squadNo)
    router.push('/admin/loss')
  }
}
const goHome = () => router.push('/')
</script>

<style scoped>
.wrap { max-width: 560px; margin: 40px auto; padding: 0 12px; box-sizing: border-box; }
h2 { margin-top: 0; }
.tip { color: #909399; font-size: 13px; }
@media (max-width: 768px) {
  .wrap { margin: 16px auto; }
}
</style>
