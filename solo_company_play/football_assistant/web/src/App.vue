<script setup>
import { ref } from 'vue'
import { Calendar, ChatDotRound, DataAnalysis, MagicStick } from '@element-plus/icons-vue'
import RecordView from './views/RecordView.vue'
import ChatView from './views/ChatView.vue'
import StatsView from './views/StatsView.vue'
import NLQueryView from './views/NLQueryView.vue'

const active = ref('chat')
const views = { chat: ChatView, record: RecordView, stats: StatsView, nl: NLQueryView }
</script>

<template>
  <el-container style="min-height: 100vh">
    <el-header class="topbar">
      <div class="brand">⚽ 球队数据助手</div>
      <el-menu mode="horizontal" :default-active="active" class="topmenu"
               :ellipsis="false" @select="k => (active = k)">
        <el-menu-item index="chat"><el-icon><ChatDotRound /></el-icon>对话</el-menu-item>
        <el-menu-item index="record"><el-icon><Calendar /></el-icon>录入比赛</el-menu-item>
        <el-menu-item index="stats"><el-icon><DataAnalysis /></el-icon>统计查询</el-menu-item>
        <el-menu-item index="nl"><el-icon><MagicStick /></el-icon>自然语言查库</el-menu-item>
      </el-menu>
      <div class="topbar-right muted">本地部署 · SQLite · 单队长使用</div>
    </el-header>

    <el-main>
      <component :is="views[active]" />
    </el-main>
  </el-container>
</template>

<style scoped>
.topbar {
  display: flex; align-items: center; gap: 24px;
  background: #fff; border-bottom: 1px solid #e4eaf1;
  position: sticky; top: 0; z-index: 10;
}
.brand { font-size: 18px; font-weight: 700; white-space: nowrap; color: #1d4ed8; }
.topmenu { flex: 1; border-bottom: none; }
.topbar-right { white-space: nowrap; }
</style>
