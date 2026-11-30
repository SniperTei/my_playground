<script setup>
// T9/F8 自然语言查库：NL → 只读 SQL → 表格 + 说明
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const question = ref('')
const loading = ref(false)
const result = ref(null)   // {sql, explain, columns, rows}

const samples = [
  '张三今年一共进了几个球？',
  '11月进球最多的球员是谁？',
  '我们对闪电队的战绩如何？',
  '最近5场比赛的比分',
]

const run = async () => {
  const q = question.value.trim()
  if (!q || loading.value) return
  loading.value = true
  result.value = null
  try {
    result.value = await api('/api/nl2sql', { question: q })
  } catch (e) {
    ElMessage.warning(e.message)
  }
  loading.value = false
}

const runSample = (q) => { question.value = q; run() }
</script>

<template>
  <div class="page">
    <el-card class="card-block" shadow="never">
      <template #header>自然语言查库 <span class="muted">（只读，写操作会被拒绝）</span></template>

      <div class="input-row">
        <el-input v-model="question" size="large" placeholder="用自然语言问数据，如：查询张三在3月的进球数"
                  :disabled="loading" @keyup.enter="run" clearable />
        <el-button type="primary" size="large" :loading="loading" @click="run">查询</el-button>
      </div>
      <div class="samples">
        <el-tag v-for="s in samples" :key="s" class="sample" @click="runSample(s)">{{ s }}</el-tag>
      </div>

      <template v-if="result">
        <el-alert :title="result.explain || '查询结果'" type="info" :closable="false" class="explain" />
        <el-table v-if="result.rows.length"
                  :data="result.rows.map(r => Object.fromEntries(result.columns.map((c, i) => [i, r[i]])))"
                  size="small" stripe border max-height="420">
          <el-table-column v-for="(c, i) in result.columns" :key="i" :prop="String(i)" :label="String(c)" />
        </el-table>
        <el-empty v-else description="查询没有返回数据" :image-size="60" />
        <div class="sql-line muted">SQL：{{ result.sql }}</div>
      </template>
    </el-card>
  </div>
</template>

<style scoped>
.input-row { display: flex; gap: 10px; }
.samples { margin: 12px 0 4px; display: flex; gap: 8px; flex-wrap: wrap; }
.sample { cursor: pointer; }
.explain { margin: 12px 0; }
.sql-line { margin-top: 10px; word-break: break-all; }
</style>
