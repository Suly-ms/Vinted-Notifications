<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PasswordInput from '@/components/PasswordInput.vue'
import { api, errorMessage } from '@/lib/api'
import { setSession } from '@/lib/session'
import { themeMode, toggleTheme } from '@/lib/theme'
import type { User } from '@/lib/types'
import { safeNext } from '@/router'

const route = useRoute()
const router = useRouter()
const username = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

async function submit() {
  busy.value = true
  error.value = ''
  try {
    const reply = await api.post<{ user: User; csrf_token: string }>('/api/login', {
      username: username.value,
      password: password.value,
    })
    setSession(reply.user, reply.csrf_token)
    await router.replace(safeNext(route.query.next))
  } catch (e) {
    error.value = errorMessage(e)
    password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="relative flex min-h-screen items-center justify-center bg-base-200 p-4">
    <button
      type="button"
      class="btn btn-ghost btn-circle absolute top-4 right-4"
      :aria-label="themeMode === 'dark' ? 'Use the light theme' : 'Use the dark theme'"
      @click="toggleTheme"
    >
      <i class="bi" :class="themeMode === 'dark' ? 'bi-sun-fill' : 'bi-moon-stars-fill'"></i>
    </button>
    <div class="card w-full max-w-sm overflow-hidden bg-base-100 shadow-xl">
      <div class="brand-gradient px-6 py-8 text-center">
        <i class="bi bi-bell-fill text-4xl"></i>
        <h1 class="mt-2 text-2xl font-bold tracking-wide">Deal Watcher</h1>
        <p class="text-sm opacity-80">Second-hand deals, as soon as they are listed</p>
      </div>
      <form class="card-body gap-4" @submit.prevent="submit">
        <div v-if="error" role="alert" class="alert alert-error alert-soft py-2 text-sm">
          <i class="bi bi-x-circle-fill"></i> {{ error }}
        </div>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Username</legend>
          <label class="input w-full">
            <i class="bi bi-person opacity-50"></i>
            <input v-model="username" type="text" maxlength="32" autocomplete="username" autofocus required class="grow" />
          </label>
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Password</legend>
          <PasswordInput v-model="password" maxlength="200" autocomplete="current-password" required />
        </fieldset>
        <button type="submit" class="btn btn-primary w-full" :disabled="busy">
          <span v-if="busy" class="loading loading-spinner loading-sm"></span> Log in
        </button>
        <p class="text-center text-xs text-base-content/60">Accounts are created by an administrator.</p>
      </form>
    </div>
  </div>
</template>
