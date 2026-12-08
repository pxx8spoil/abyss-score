import { defineStore } from 'pinia'
import { apiSeasons, apiRounds } from '../api'

/**
 * 当前选中的赛季（管理/队长端全局状态）。
 * 赛季切换后，所有页面应按新 season_id 拉取数据。
 */
export const useSeasonStore = defineStore('season', {
  state: () => ({
    seasons: [],
    currentSeasonId: Number(localStorage.getItem('abyss_season_id') || 0),
    rounds: [],
    currentRoundId: Number(localStorage.getItem('abyss_round_id') || 0),
  }),
  getters: {
    currentSeason: (s) => s.seasons.find(x => x.id === s.currentSeasonId),
    currentRound: (s) => s.rounds.find(x => x.id === s.currentRoundId),
  },
  actions: {
    async loadSeasons() {
      this.seasons = await apiSeasons()
      // 如果没设置过，选第一个活跃赛季
      if (!this.currentSeasonId) {
        const active = this.seasons.find(s => s.is_active) || this.seasons[0]
        if (active) this.setSeason(active.id)
      }
    },
    async setSeason(id) {
      this.currentSeasonId = id
      localStorage.setItem('abyss_season_id', String(id))
      // 自动加载该赛季的轮次
      this.rounds = await apiRounds(id)
      // 默认选最近一场
      if (this.rounds.length) {
        this.currentRoundId = this.rounds[0].id
        localStorage.setItem('abyss_round_id', String(this.currentRoundId))
      } else {
        this.currentRoundId = 0
        localStorage.removeItem('abyss_round_id')
      }
    },
    setRound(id) {
      this.currentRoundId = id
      localStorage.setItem('abyss_round_id', String(id))
    },
  },
})
