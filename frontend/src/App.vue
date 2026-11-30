<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">非遗工坊传承平台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">非遗传承人、大师和学员在工坊传承平台中管理谱系关系、技艺步骤与授徒考核，确保手工技艺按代际脉络完整传承。</span>
      </header>
      <RouterView :key="$route.path" />
    </main>
  </div>
</template>

<script setup lang="ts">
import { MODULES } from '@/data/modules'
const navItems = [{ label: "运营概览", path: "/" }, ...MODULES.map((item) => ({ label: item.name, path: `/${item.key}` }))]
</script>
