<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/lib/api'
import { session, setSession } from '@/lib/session'
import { themeMode, toggleTheme } from '@/lib/theme'
import { notify } from '@/lib/toast'

const router = useRouter()
const drawerOpen = ref(false)

const MAIN = [
  { to: '/', icon: 'bi-speedometer2', label: 'Dashboard' },
  { to: '/queries', icon: 'bi-search', label: 'Searches' },
  { to: '/items', icon: 'bi-box-seam', label: 'Items' },
  { to: '/allowlist', icon: 'bi-globe2', label: 'Allowlist' },
  { to: '/settings', icon: 'bi-person-gear', label: 'My settings' },
]
const ADMIN = [
  { to: '/users', icon: 'bi-people', label: 'Users' },
  { to: '/system', icon: 'bi-gear', label: 'System' },
  { to: '/logs', icon: 'bi-journal-text', label: 'Logs' },
]

const version = computed(() => session.version)
const year = new Date().getFullYear()

async function logout() {
  try {
    const reply = await api.post<{ csrf_token: string }>('/api/logout')
    setSession(null, reply.csrf_token)
  } catch {
    setSession(null, '')
  }
  notify('Logged out.')
  await router.push({ name: 'login' })
}
</script>

<template>
  <div class="drawer lg:drawer-open">
    <input id="nav-drawer" v-model="drawerOpen" type="checkbox" class="drawer-toggle" />
    <div class="drawer-content flex min-h-screen flex-col bg-base-200">
      <header class="navbar brand-gradient sticky top-0 z-30 gap-2 px-3 shadow-md">
        <label for="nav-drawer" class="btn btn-square btn-ghost lg:hidden" aria-label="Open the menu">
          <i class="bi bi-list text-xl"></i>
        </label>
        <RouterLink to="/" class="flex items-center gap-2 text-lg font-bold tracking-wide lg:hidden">
          <i class="bi bi-bell-fill"></i> Deal Watcher
        </RouterLink>
        <div class="flex-1"></div>
        <template v-if="version">
          <span
            v-if="version.up_to_date"
            class="badge badge-ghost hidden border-white/30 bg-black/15 text-inherit md:inline-flex"
          >
            <i class="bi bi-check-circle-fill"></i> v{{ version.current }}
          </span>
          <a
            v-else-if="version.github_url"
            :href="`${version.github_url}/releases`"
            target="_blank"
            rel="noopener"
            class="badge badge-warning hidden md:inline-flex"
          >
            <i class="bi bi-arrow-up-circle-fill"></i> Update: {{ version.latest }}
          </a>
        </template>
        <button
          type="button"
          class="btn btn-ghost btn-sm btn-circle"
          :aria-label="themeMode === 'dark' ? 'Use the light theme' : 'Use the dark theme'"
          :title="themeMode === 'dark' ? 'Light theme' : 'Dark theme'"
          @click="toggleTheme"
        >
          <i class="bi" :class="themeMode === 'dark' ? 'bi-sun-fill' : 'bi-moon-stars-fill'"></i>
        </button>
        <div v-if="session.user" class="dropdown dropdown-end">
          <div tabindex="0" role="button" class="btn btn-ghost btn-sm gap-1 normal-case">
            <i class="bi bi-person-circle text-base"></i>
            <span class="hidden sm:inline">{{ session.user.username }}</span>
            <span v-if="session.user.is_admin" class="badge badge-warning badge-xs">admin</span>
            <i class="bi bi-chevron-down text-xs"></i>
          </div>
          <ul tabindex="0" class="menu dropdown-content z-40 mt-2 w-48 rounded-box bg-base-100 p-2 text-base-content shadow-lg">
            <li><RouterLink to="/settings"><i class="bi bi-person-gear"></i> My settings</RouterLink></li>
            <li><button type="button" @click="logout"><i class="bi bi-box-arrow-right"></i> Log out</button></li>
          </ul>
        </div>
      </header>

      <main class="mx-auto w-full max-w-7xl flex-1 p-4 md:p-6">
        <slot />
      </main>

      <footer class="footer footer-center gap-2 border-t border-base-300 bg-base-100 p-4 text-sm text-base-content/70 sm:footer-horizontal">
        <aside class="flex items-center gap-2">
          <i class="bi bi-bell-fill text-primary"></i>
          <span class="font-semibold text-primary">Deal Watcher</span>
          <span v-if="version" class="badge badge-neutral badge-sm">v{{ version.current }}</span>
          <span>© {{ year }}</span>
        </aside>
        <nav v-if="version?.github_url" class="flex gap-4">
          <a :href="`${version.github_url}#readme`" target="_blank" rel="noopener" class="link link-hover">
            <i class="bi bi-book"></i> Documentation
          </a>
          <a :href="`${version.github_url}/issues`" target="_blank" rel="noopener" class="link link-hover">
            <i class="bi bi-bug"></i> Report an issue
          </a>
          <a :href="version.github_url" target="_blank" rel="noopener" class="link link-hover">
            <i class="bi bi-github"></i> GitHub
          </a>
        </nav>
      </footer>
    </div>

    <div class="drawer-side z-40">
      <label for="nav-drawer" aria-label="Close the menu" class="drawer-overlay"></label>
      <aside class="flex min-h-full w-64 flex-col border-r border-base-300 bg-base-100">
        <RouterLink
          to="/"
          class="brand-gradient flex h-16 items-center gap-2 px-5 text-lg font-bold tracking-wide"
          @click="drawerOpen = false"
        >
          <i class="bi bi-bell-fill"></i> Deal Watcher
        </RouterLink>
        <ul class="menu w-full gap-1 p-3">
          <li v-for="link in MAIN" :key="link.to">
            <RouterLink :to="link.to" active-class="menu-active" exact-active-class="menu-active" @click="drawerOpen = false">
              <i class="bi" :class="link.icon"></i> {{ link.label }}
            </RouterLink>
          </li>
          <template v-if="session.user?.is_admin">
            <li class="menu-title mt-4">Admin</li>
            <li v-for="link in ADMIN" :key="link.to">
              <RouterLink :to="link.to" active-class="menu-active" @click="drawerOpen = false">
                <i class="bi" :class="link.icon"></i> {{ link.label }}
              </RouterLink>
            </li>
          </template>
        </ul>
      </aside>
    </div>
  </div>
</template>
