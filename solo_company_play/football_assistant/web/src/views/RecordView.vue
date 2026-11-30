<script setup>
// T5/F7 表单录入：字段直录，不走 LLM；提交后展示最近比赛列表
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const form = reactive({
  match_date: '',
  opponent: '',
  score_for: 0,
  score_against: 0,
})
const players = ref([{ player: '', goals: 0, assists: 0 }])
const submitting = ref(false)
const recent = ref([])

const addPlayer = () => players.value.push({ player: '', goals: 0, assists: 0 })
const removePlayer = (i) => players.value.splice(i, 1)

const loadRecent = () => api('/api/matches?limit=20').then(d => (recent.value = d))

const submit = async () => {
  if (!form.match_date || !form.opponent.trim()) {
    ElMessage.warning('请填写比赛日期和对手')
    return
  }
  submitting.value = true
  try {
    const aps = players.value.filter(p => p.player.trim())
    await api('/api/matches', {
      match_date: form.match_date,
      opponent: form.opponent.trim(),
      score_for: Number(form.score_for) || 0,
      score_against: Number(form.score_against) || 0,
      appearances: aps.map(p => ({ player: p.player.trim(), goals: Number(p.goals) || 0, assists: Number(p.assists) || 0 })),
    })
    ElMessage.success('已录入')
    form.match_date = ''
    form.opponent = ''
    form.score_for = 0
    form.score_against = 0
    players.value = [{ player: '', goals: 0, assists: 0 }]
    loadRecent()
  } catch (e) {
    ElMessage.error(e.message)
  }
  submitting.value = false
}

const fmt = (d) => new Date(d).toLocaleDateString('zh-CN')

onMounted(loadRecent)
</script>

<template>
  <div class="page">
    <el-card class="card-block" shadow="never">
      <template #header>录入比赛</template>
      <el-form label-width="90px" style="max-width: 640px">
        <el-form-item label="比赛日期" required>
          <el-date-picker v-model="form.match_date" type="date" value-format="YYYY-MM-DD"
                          placeholder="选择日期" style="width: 200px" />
        </el-form-item>
        <el-form-item label="对手" required>
          <el-input v-model="form.opponent" placeholder="对手队名" style="width: 240px" />
        </el-form-item>
        <el-form-item label="比分">
          <el-input-number v-model="form.score_for" :min="0" /> <span class="vs">:</span>
          <el-input-number v-model="form.score_against" :min="0" />
        </el-form-item>
      </el-form>

      <el-divider content-position="left">出场球员（进球 / 助攻）</el-divider>
      <div v-for="(p, i) in players" :key="i" class="player-row">
        <el-input v-model="p.player" placeholder="球员姓名" style="width: 200px" />
        <el-input-number v-model="p.goals" :min="0" placeholder="进球" />
        <span class="muted">球</span>
        <el-input-number v-model="p.assists" :min="0" />
        <span class="muted">助攻</span>
        <el-button text type="danger" :disabled="players.length <= 1" @click="removePlayer(i)">删除</el-button>
      </div>
      <el-button text type="primary" @click="addPlayer">+ 添加球员</el-button>

      <div style="margin-top: 18px">
        <el-button type="primary" size="large" :loading="submitting" @click="submit">保存比赛</el-button>
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>最近比赛</template>
      <el-table :data="recent" size="small" stripe>
        <el-table-column prop="match_date" label="日期" width="120" />
        <el-table-column prop="opponent" label="对手" />
        <el-table-column label="比分" width="100">
          <template #default="{ row }">{{ row.score_for }} : {{ row.score_against }}</template>
        </el-table-column>
        <el-table-column prop="id" label="编号" width="80" />
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.player-row { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.vs { margin: 0 10px; font-size: 18px; font-weight: 700; }
</style>
