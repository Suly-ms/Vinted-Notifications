<script setup lang="ts">
import { ref } from 'vue'
import FormErrors from '@/components/FormErrors.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import PasswordInput from '@/components/PasswordInput.vue'
import SectionCard from '@/components/SectionCard.vue'
import TagInput from '@/components/TagInput.vue'
import { api } from '@/lib/api'
import { useSubmit } from '@/lib/submit'
import type { Reply, Settings } from '@/lib/types'
import { useLoader } from '@/lib/useLoader'

// Secrets are never sent back: the form only says whether one is saved, and an empty field keeps it.
interface SettingsForm extends Settings {
  ntfy_token: string
  ntfy_token_clear: boolean
  ebay_client_secret: string
  ebay_client_secret_clear: boolean
}

const form = ref<SettingsForm | null>(null)
function fill(settings: Settings) {
  form.value = { ...settings, ntfy_token: '', ntfy_token_clear: false, ebay_client_secret: '', ebay_client_secret_clear: false }
}
const { error, loading, reload } = useLoader(async () => {
  const settings = await api.get<Settings>('/api/settings')
  fill(settings)
  return settings
})

const PRIORITIES = [
  ['1', 'Min'],
  ['2', 'Low'],
  ['3', 'Default'],
  ['4', 'High'],
  ['5', 'Max'],
]
const VARIABLES = ['title', 'price', 'total', 'costs', 'fee', 'shipping', 'source', 'brand', 'size', 'url', 'image']

const saving = useSubmit()
async function save() {
  if (!form.value) return
  const reply = await saving.submit(() => api.put<Reply & { settings: Settings }>('/api/settings', form.value))
  if (reply) fill(reply.settings)
}

const testing = useSubmit()
const test = (what: 'ntfy' | 'ebay') => testing.submit(() => api.post(`/api/${what}/test`))

const password = ref({ current_password: '', new_password: '', confirm_password: '' })
const changing = useSubmit()
async function changePassword() {
  if (await changing.submit(() => api.post('/api/settings/password', password.value))) {
    password.value = { current_password: '', new_password: '', confirm_password: '' }
  }
}
</script>

<template>
  <PageHeader title="My settings" icon="bi-person-gear" subtitle="Notifications, eBay keys and filters of your account." />
  <LoadState :loading="loading && !form" :error="error" @retry="reload" />

  <form v-if="form" class="space-y-6" @submit.prevent="save">
    <SectionCard title="Notifications (ntfy)" icon="bi-bell">
      <template #actions>
        <button type="button" class="btn btn-sm btn-soft" :disabled="testing.busy.value" @click="test('ntfy')">
          <i class="bi bi-send"></i> Send a test (saved settings)
        </button>
      </template>
      <label class="mb-2 flex cursor-pointer items-center gap-3">
        <input v-model="form.notifications_enabled" type="checkbox" class="toggle toggle-success" />
        <span class="font-medium">Send me notifications</span>
      </label>
      <div class="grid gap-x-6 md:grid-cols-2">
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Server URL</legend>
          <input v-model="form.ntfy_url" type="url" class="input w-full" required />
          <p class="label">https://ntfy.sh or your self-hosted server</p>
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Topic</legend>
          <input v-model="form.ntfy_topic" type="text" class="input w-full" pattern="[A-Za-z0-9_\-]{1,64}" required />
          <p class="label whitespace-normal">
            Subscribe to this topic in the ntfy app. On a public server anyone who knows the topic can read it: keep it long and random.
          </p>
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Access token (optional)</legend>
          <PasswordInput
            v-model="form.ntfy_token"
            autocomplete="new-password"
            :placeholder="form.has_ntfy_token ? '•••••••• (unchanged)' : 'tk_...'"
            :disabled="form.ntfy_token_clear"
          />
          <label v-if="form.has_ntfy_token" class="label cursor-pointer gap-2">
            <input v-model="form.ntfy_token_clear" type="checkbox" class="checkbox checkbox-xs" /> Remove the saved token
          </label>
          <p class="label">Leave empty to keep the current token.</p>
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Priority</legend>
          <select v-model="form.ntfy_priority" class="select w-full">
            <option v-for="[value, label] in PRIORITIES" :key="value" :value="value">{{ label }}</option>
          </select>
        </fieldset>
      </div>
    </SectionCard>

    <SectionCard title="eBay" icon="bi-bag">
      <template #actions>
        <button type="button" class="btn btn-sm btn-soft" :disabled="testing.busy.value" @click="test('ebay')">
          <i class="bi bi-plug"></i> Test the connection (saved settings)
        </button>
      </template>
      <p class="mb-2 text-sm text-base-content/70">
        Searches ticked “eBay” use the official eBay Browse API with <strong>your own</strong> keys. Create a free
        account on developer.ebay.com, create an application and copy its <strong>Production</strong> keyset here.
      </p>
      <div class="grid gap-x-6 md:grid-cols-2">
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Client ID (App ID)</legend>
          <input v-model="form.ebay_client_id" type="text" class="input w-full" maxlength="200" autocomplete="off" />
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Client Secret (Cert ID)</legend>
          <PasswordInput
            v-model="form.ebay_client_secret"
            maxlength="200"
            autocomplete="new-password"
            :placeholder="form.has_ebay_secret ? '•••••••• (unchanged)' : 'PRD-...'"
            :disabled="form.ebay_client_secret_clear"
          />
          <label v-if="form.has_ebay_secret" class="label cursor-pointer gap-2">
            <input v-model="form.ebay_client_secret_clear" type="checkbox" class="checkbox checkbox-xs" /> Remove the saved secret
          </label>
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Search interval per query (seconds)</legend>
          <input v-model="form.ebay_min_interval" type="number" class="input w-full" min="60" max="86400" />
          <p class="label whitespace-normal">eBay allows 5,000 calls a day per keyset by default: 300 s covers about 17 eBay searches.</p>
        </fieldset>
      </div>
    </SectionCard>

    <SectionCard title="Filters and message" icon="bi-funnel">
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Banwords (all my searches)</legend>
        <TagInput v-model="form.banwords" input-id="banword" placeholder="Enter a word to ban" />
        <p class="label">Listings whose title contains one of these words are ignored.</p>
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Notification message template</legend>
        <textarea v-model="form.message_template" class="textarea h-32 w-full font-mono text-sm"></textarea>
        <p class="label whitespace-normal">
          Body of each notification (the item title is the notification title). {total} is what the max price applies
          to, {costs} reads like “+ 0.95 EUR protection, shipping extra”, {fee} is Vinted's buyer protection.
        </p>
        <div class="flex flex-wrap gap-1">
          <code v-for="name in VARIABLES" :key="name" class="badge badge-ghost badge-sm font-mono">{{ '{' + name + '}' }}</code>
        </div>
      </fieldset>
    </SectionCard>

    <FormErrors :errors="saving.errors.value" />
    <div class="sticky bottom-4 z-10 flex justify-end">
      <button type="submit" class="btn btn-primary shadow-lg" :disabled="saving.busy.value">
        <span v-if="saving.busy.value" class="loading loading-spinner loading-sm"></span>
        <i v-else class="bi bi-floppy"></i> Save settings
      </button>
    </div>
  </form>

  <SectionCard title="Password" icon="bi-key" class="mt-6">
    <form class="grid items-end gap-x-4 md:grid-cols-[1fr_1fr_1fr_auto]" @submit.prevent="changePassword">
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Current password</legend>
        <PasswordInput v-model="password.current_password" autocomplete="current-password" required />
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">New password (10+ characters)</legend>
        <PasswordInput v-model="password.new_password" minlength="10" maxlength="200" autocomplete="new-password" required />
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Repeat</legend>
        <PasswordInput v-model="password.confirm_password" minlength="10" maxlength="200" autocomplete="new-password" required />
      </fieldset>
      <button type="submit" class="btn btn-primary btn-outline mb-1" :disabled="changing.busy.value">Change</button>
    </form>
    <FormErrors :errors="changing.errors.value" class="mt-3" />
  </SectionCard>
</template>
