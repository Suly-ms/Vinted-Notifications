<script setup lang="ts">
import { ref } from 'vue'
import ConfirmModal from '@/components/ConfirmModal.vue'
import FormErrors from '@/components/FormErrors.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import PasswordInput from '@/components/PasswordInput.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api } from '@/lib/api'
import { session } from '@/lib/session'
import { useSubmit } from '@/lib/submit'
import type { Account } from '@/lib/types'
import { useLoader } from '@/lib/useLoader'

const { data, error, loading, reload } = useLoader(() => api.get<{ users: Account[] }>('/api/users'))

const newUser = ref({ username: '', password: '', is_admin: false })
const creating = useSubmit()
async function create() {
  if (await creating.submit(() => api.post('/api/users', newUser.value))) {
    newUser.value = { username: '', password: '', is_admin: false }
    await reload()
  }
}

const action = useSubmit()
const passwords = ref<Record<number, string>>({})
async function setPassword(user: Account) {
  if (await action.submit(() => api.put(`/api/users/${user.id}/password`, { password: passwords.value[user.id] ?? '' }))) {
    passwords.value[user.id] = ''
  }
}
async function toggleAdmin(user: Account) {
  if (await action.submit(() => api.put(`/api/users/${user.id}/admin`, { is_admin: !user.is_admin }))) await reload()
}

const deleting = ref<Account | null>(null)
const confirmDelete = ref(false)
function askDelete(user: Account) {
  deleting.value = user
  confirmDelete.value = true
}
async function remove() {
  if (deleting.value) await action.submit(() => api.delete(`/api/users/${deleting.value!.id}`))
  confirmDelete.value = false
  await reload()
}
</script>

<template>
  <PageHeader title="Users" icon="bi-people" subtitle="Each account has its own searches, items, allowlist, ntfy settings and eBay keys." />

  <SectionCard title="New account" icon="bi-person-plus" class="mb-6">
    <form class="grid items-end gap-x-4 md:grid-cols-[1fr_1fr_auto_auto]" @submit.prevent="create">
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Username</legend>
        <input
          v-model="newUser.username"
          type="text"
          class="input w-full"
          maxlength="32"
          pattern="[A-Za-z0-9._\-]{3,32}"
          autocomplete="off"
          required
        />
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Password (10+ characters)</legend>
        <PasswordInput v-model="newUser.password" minlength="10" maxlength="200" autocomplete="new-password" required />
      </fieldset>
      <label class="mb-3 flex cursor-pointer items-center gap-2">
        <input v-model="newUser.is_admin" type="checkbox" class="checkbox checkbox-warning checkbox-sm" /> Admin
      </label>
      <button type="submit" class="btn btn-primary mb-1" :disabled="creating.busy.value"><i class="bi bi-person-plus"></i> Create</button>
    </form>
    <FormErrors :errors="creating.errors.value" class="mt-3" />
    <p class="mt-2 text-xs text-base-content/60">Admins also manage users and system settings.</p>
  </SectionCard>

  <LoadState :loading="loading && !data" :error="error" @retry="reload" />
  <SectionCard v-if="data" title="Accounts" icon="bi-person-lines-fill" flush>
    <div class="overflow-x-auto">
      <table class="table">
        <thead>
          <tr>
            <th>Username</th>
            <th>Role</th>
            <th>Searches</th>
            <th>Created</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="user in data.users" :key="user.id">
            <td class="font-medium">
              {{ user.username }} <span v-if="user.id === session.user?.id" class="text-base-content/50">(you)</span>
            </td>
            <td>
              <span v-if="user.is_admin" class="badge badge-warning badge-sm">admin</span>
              <span v-else class="badge badge-ghost badge-sm">user</span>
            </td>
            <td>{{ user.queries }}</td>
            <td>{{ user.created_at }}</td>
            <td>
              <div v-if="user.id !== session.user?.id" class="flex flex-wrap items-center gap-2">
                <form class="join" @submit.prevent="setPassword(user)">
                  <PasswordInput
                    v-model="passwords[user.id]"
                    size="sm"
                    class="join-item w-48"
                    minlength="10"
                    maxlength="200"
                    placeholder="New password"
                    autocomplete="new-password"
                    required
                    :aria-label="`New password for ${user.username}`"
                  />
                  <button type="submit" class="btn btn-sm join-item" :disabled="action.busy.value">Set</button>
                </form>
                <button type="button" class="btn btn-sm btn-soft" :disabled="action.busy.value" @click="toggleAdmin(user)">
                  {{ user.is_admin ? 'Remove admin' : 'Make admin' }}
                </button>
                <button type="button" class="btn btn-sm btn-soft btn-error" @click="askDelete(user)"><i class="bi bi-trash"></i> Delete</button>
              </div>
              <RouterLink v-else to="/settings" class="btn btn-sm btn-ghost">My settings</RouterLink>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </SectionCard>

  <ConfirmModal v-model="confirmDelete" title="Delete this account?" confirm-label="Delete" :busy="action.busy.value" @confirm="remove">
    Delete <strong>{{ deleting?.username }}</strong> and all their searches, items and settings? This cannot be undone.
  </ConfirmModal>
</template>
