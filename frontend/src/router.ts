import { createRouter, createWebHistory } from 'vue-router'
import { loadSession, session } from '@/lib/session'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue'), meta: { public: true, title: 'Log in' } },
    { path: '/', name: 'dashboard', component: () => import('@/views/DashboardView.vue'), meta: { title: 'Dashboard' } },
    { path: '/queries', name: 'queries', component: () => import('@/views/QueriesView.vue'), meta: { title: 'Searches' } },
    { path: '/items', name: 'items', component: () => import('@/views/ItemsView.vue'), meta: { title: 'Items' } },
    { path: '/allowlist', name: 'allowlist', component: () => import('@/views/AllowlistView.vue'), meta: { title: 'Allowlist' } },
    { path: '/settings', name: 'settings', component: () => import('@/views/SettingsView.vue'), meta: { title: 'My settings' } },
    { path: '/users', name: 'users', component: () => import('@/views/UsersView.vue'), meta: { admin: true, title: 'Users' } },
    { path: '/system', name: 'system', component: () => import('@/views/SystemView.vue'), meta: { admin: true, title: 'System' } },
    { path: '/config', redirect: '/system' },
    { path: '/logs', name: 'logs', component: () => import('@/views/LogsView.vue'), meta: { admin: true, title: 'Logs' } },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('@/views/NotFoundView.vue'), meta: { title: 'Not found' } },
  ],
})

router.beforeEach(async (to) => {
  if (!session.loaded) {
    try {
      await loadSession()
    } catch {
      // Server unreachable: the views show the error when their own request fails.
    }
  }
  if (to.meta.public) {
    return to.name === 'login' && session.user ? safeNext(to.query.next) : true
  }
  if (!session.user) return { name: 'login', query: { next: to.fullPath } }
  if (to.meta.admin && !session.user.is_admin) return { name: 'dashboard' }
  return true
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · Deal Watcher` : 'Deal Watcher'
})

/** Only local paths: never go to another site after login. */
export function safeNext(next: unknown): string {
  return typeof next === 'string' && next.startsWith('/') && !next.startsWith('//') && !next.startsWith('/\\')
    ? next
    : '/'
}

declare module 'vue-router' {
  interface RouteMeta {
    public?: boolean
    admin?: boolean
    title?: string
  }
}

export default router
