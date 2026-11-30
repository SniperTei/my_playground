<script setup>
// T7/F1/F2 模拟对话页：与未来微信通道共用 /api/chat 路由，先调通录入/查询全流程
import { nextTick, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'
import { mdTableToHtml } from '../mdtable'

const input = ref('')
const sending = ref(false)
const messages = ref([])  // {role: 'user'|'bot', text, table_html, confirm}
const listEl = ref(null)

const scrollToBottom = () => nextTick(() => listEl.value?.scrollTo({ top: 1e9, behavior: 'smooth' }))

const push = (m) => { messages.value.push(m); scrollToBottom() }

const send = async () => {
  const text = input.value.trim()
  if (!text || sending.value) return
  input.value = ''
  push({ role: 'user', text })
  sending.value = true
  try {
    const r = await api('/api/chat', { text })
    const bot = { role: 'bot', text: r.text, table_html: r.table_md ? mdTableToHtml(r.table_md) : null }
    if (r.action === 'record_confirm') bot.confirm = r.pending_id
    push(bot)
  } catch (e) {
    push({ role: 'bot', text: `出错了：${e.message}` })
  }
  sending.value = false
}

const confirmPending = async (pid, yes) => {
  sending.value = true
  try {
    const r = await api('/api/chat/confirm', { pending_id: pid, yes })
    push({ role: 'bot', text: r.text, table_html: r.table_md ? mdTableToHtml(r.table_md) : null })
  } catch (e) {
    push({ role: 'bot', text: `出错了：${e.message}` })
  }
  sending.value = false
}
</script>

<template>
  <div class="page">
    <el-card class="card-block" shadow="never">
      <template #header>对话录入与查询 <span class="muted">（微信通道的模拟环境，共享同一数据库）</span></template>

      <div ref="listEl" class="chat-list">
        <div v-if="!messages.length" class="muted chat-hint">
          试试：「11月29号对闪电队3比1，张三进2球助攻1次，李四1球」<br>
          或查询：「张三这个月进了几个球」「11月球队胜率」「对闪电队胜率」「导出CSV」
        </div>
        <div v-for="(m, i) in messages" :key="i" :class="['bubble', m.role]">
          <div class="text">{{ m.text }}</div>
          <div v-if="m.table_html" class="table-wrap" v-html="m.table_html"></div>
          <div v-if="m.confirm" class="confirm-btns">
            <el-button type="primary" size="small" :disabled="sending" @click="confirmPending(m.confirm, true)">确认写入</el-button>
            <el-button size="small" :disabled="sending" @click="confirmPending(m.confirm, false)">取消</el-button>
          </div>
        </div>
      </div>

      <div class="input-row">
        <el-input v-model="input" placeholder="像发微信一样输入…" size="large"
                  :disabled="sending" @keyup.enter="send" clearable />
        <el-button type="primary" size="large" :loading="sending" @click="send">发送</el-button>
      </div>
      <div class="muted" style="margin-top: 6px">解析有歧义时会先跟你确认，确认后才会写入。</div>
    </el-card>
  </div>
</template>

<style scoped>
.chat-list {
  height: 420px; overflow-y: auto; padding: 8px;
  background: #f7f9fc; border-radius: 8px; margin-bottom: 14px;
}
.chat-hint { padding: 24px; line-height: 2; }
.bubble { max-width: 78%; margin: 10px 0; padding: 10px 14px; border-radius: 10px; font-size: 14px; line-height: 1.7; }
.bubble.user { background: #1d4ed8; color: #fff; margin-left: auto; white-space: pre-wrap; }
.bubble.bot { background: #fff; border: 1px solid #e4eaf1; white-space: pre-wrap; }
.confirm-btns { margin-top: 8px; }
.table-wrap :deep(table) { border-collapse: collapse; margin: 8px 0; font-size: 13px; background: #fff; }
.table-wrap :deep(th), .table-wrap :deep(td) { border: 1px solid #d8e0ea; padding: 4px 12px; }
.table-wrap :deep(th) { background: #eef3fa; }
.input-row { display: flex; gap: 10px; }
</style>
