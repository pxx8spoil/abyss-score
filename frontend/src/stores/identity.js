import { defineStore } from 'pinia'

/**
 * 身份状态（无登录，仅前端记忆）
 * role: 'admin' | 'captain'
 * captain 时 squadNo 为小队编号 0-9
 */
export const useIdentityStore = defineStore('identity', {
  state: () => ({
    role: localStorage.getItem('abyss_role') || '',
    squadNo: Number(localStorage.getItem('abyss_squad_no') || -1),
  }),
  getters: {
    isAdmin: (s) => s.role === 'admin',
    isCaptain: (s) => s.role === 'captain',
    label: (s) => s.role === 'admin' ? '管理' : (s.role === 'captain' ? `第${s.squadNo}队队长` : ''),
  },
  actions: {
    setAdmin() {
      this.role = 'admin'
      this.squadNo = -1
      localStorage.setItem('abyss_role', 'admin')
      localStorage.removeItem('abyss_squad_no')
    },
    setCaptain(squadNo) {
      this.role = 'captain'
      this.squadNo = squadNo
      localStorage.setItem('abyss_role', 'captain')
      localStorage.setItem('abyss_squad_no', String(squadNo))
    },
    clear() {
      this.role = ''
      this.squadNo = -1
      localStorage.removeItem('abyss_role')
      localStorage.removeItem('abyss_squad_no')
      localStorage.removeItem('abyss_admin_token')
    },
  },
})
