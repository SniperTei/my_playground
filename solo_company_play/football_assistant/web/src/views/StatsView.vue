<script setup>
// T8/F7 统计查询页：四类查询表单 → 自然语言 + 表格
import { reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const form = reactive({ kind: 'player', player: '', opponent: '', start: '', end: '' })
const loading = ref(false)
const result = ref(null)  // {title, sentence, columns, rows}

const kinds = [
  { value: 'player', label: '球员进球/助攻' },
  { value: 'top_goals', label: '最佳射手' },
  { value: 'top_assists', label: '最佳助攻' },
  { value: 'win_rate', label: '球队胜率' },
  { value: 'win_rate_vs', label: '对特定对手胜率' },
]

const query = async () => {
  loading.value = true
  result.value = null
  const { start, end } = form
  try {
    let r
    if (form.kind === 'player') {
      if (!form.player.trim()) { ElMessage.warning('请输入球员姓名'); return }
      r = await api(`/api/stats/player?player=${encodeURIComponent(form.player.trim())}&start=${start || ''}&end=${end || ''}`)
    } else if (form.kind === 'top_goals' || form.kind === 'top_assists') {
      r = await api(`/api/stats/top?kind=${form.kind === 'top_goals' ? 'goals' : 'assists'}&start=${start || ''}&end=${end || ''}`)
    } else if (form.kind === 'win_rate') {
      r = await api(`/api/stats/win_rate?start=${start || ''}&end=${end || ''}`)
    } else {
      if (!form.opponent.trim()) { ElMessage.warning('请输入对手队名'); return }
      r = await api(`/api/stats/win_rate?opponent=${encodeURIComponent(form.opponent.trim())}&start=${start || ''}&end=${end || ''}`)
    }
    result.value = r
  } catch (e) {
    ElMessage.error(e.message)
  }
  loading.value = false
}
</script>

<template>
  <div class="page">
    <el-card class="card-block" shadow="never">
      <template #header>统计查询</template>
      <el-form inline>
        <el-form-item label="类型">
          <el-select v-model="form.kind" style="width: 180px">
            <el-option v-for="k in kinds" :key="k.value" :label="k.label" :value="k.value" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.kind === 'player'" label="球员">
          <el-input v-model="form.player" placeholder="姓名" style="width: 140px" />
        </el-form-item>
        <el-form-item v-if="form.kind === 'win_rate_vs'" label="对手">
          <el-input v-model="form.opponent" placeholder="队名" style="width: 140px" />
        </el-form-item>
        <el-form-item label="时间段">
          <el-date-picker v-model="form.start" type="date" value-format="YYYY-MM-DD"
                          placeholder="开始" style="width: 140px" />
          <span style="margin: 0 4px">—</span>
          <el-date-picker v-model="form.end" type="date" value-format="YYYY-MM-DD"
                          placeholder="结束" style="width: 140px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" @click="query">查询</el-button>
        </el-form-item>
      </el-form>

      <template v-if="result">
        <el-alert :title="result.sentence" type="success" :closable="false" show-icon class="sentence" />
        <el-table v-if="result.rows.length" :data="result.rows.map(r => Object.fromEntries(result.columns.map((c, i) => [i, r[i]])))"
                  size="small" stripe class="result-table">
          <el-table-column v-for="(c, i) in result.columns" :key="i" :prop="String(i)" :label="c" />
        </el-table>
        <el-empty v-else description="该条件下没有数据" :image-size="60" />
      </template>
    </el-card>
  </div>
</template>

<style scoped>
.sentence { margin: 8px 0 14px; font-size: 14px; }
</style>
