<script setup lang="ts">
import { ref } from 'vue'
import ConfirmModal from '@/components/ConfirmModal.vue'
import FormErrors from '@/components/FormErrors.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import QueryBuilder from '@/components/QueryBuilder.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api } from '@/lib/api'
import { useSubmit } from '@/lib/submit'
import type { BuilderOptions, Query, QueryForm } from '@/lib/types'
import { useLoader } from '@/lib/useLoader'

const { data, error, loading, reload } = useLoader(async () => {
  const page = await api.get<{ queries: Query[]; builder: BuilderOptions }>('/api/queries')
  if (!newForm.value) newForm.value = clone(page.builder.new_form)
  return page
})

const clone = (form: QueryForm): QueryForm => JSON.parse(JSON.stringify(form)) as QueryForm

// New search
const newForm = ref<QueryForm | null>(null)
const showNew = ref(false)
const create = useSubmit()
async function add() {
  if (!newForm.value || !data.value) return
  if (await create.submit(() => api.post('/api/queries', newForm.value))) {
    newForm.value = clone(data.value.builder.new_form)
    showNew.value = false
    await reload()
  }
}

// Edit
const editing = ref<Query | null>(null)
const editForm = ref<QueryForm | null>(null)
const editDialog = ref<HTMLDialogElement | null>(null)
const update = useSubmit()
function startEdit(query: Query) {
  editing.value = query
  editForm.value = clone(query.form)
  update.errors.value = []
  editDialog.value?.showModal()
}
async function save() {
  if (!editing.value || !editForm.value) return
  if (await update.submit(() => api.put(`/api/queries/${editing.value!.query_id}`, editForm.value))) {
    editDialog.value?.close()
    await reload()
  }
}

// Remove
const removing = ref<Query | null>(null)
const confirmRemove = ref(false)
const confirmRemoveAll = ref(false)
const removal = useSubmit()
function askRemove(query: Query) {
  removing.value = query
  confirmRemove.value = true
}
async function remove() {
  if (removing.value) await removal.submit(() => api.delete(`/api/queries/${removing.value!.query_id}`))
  confirmRemove.value = false
  await reload()
}
async function removeAll() {
  await removal.submit(() => api.delete('/api/queries'))
  confirmRemoveAll.value = false
  await reload()
}
</script>

<template>
  <PageHeader title="Searches" icon="bi-search" subtitle="What Deal Watcher looks for on Vinted and eBay.">
    <button type="button" class="btn btn-primary" @click="showNew = !showNew">
      <i class="bi" :class="showNew ? 'bi-x-lg' : 'bi-plus-lg'"></i> {{ showNew ? 'Close' : 'New search' }}
    </button>
  </PageHeader>

  <LoadState :loading="loading && !data" :error="error" @retry="reload" />

  <template v-if="data">
    <Transition name="fade">
      <SectionCard v-if="showNew || !data.queries.length" title="New search" icon="bi-plus-circle" class="mb-6">
        <form v-if="newForm" class="space-y-4" @submit.prevent="add">
          <QueryBuilder v-model="newForm" :options="data.builder" prefix="new" />
          <FormErrors :errors="create.errors.value" />
          <div class="flex flex-wrap items-center gap-3">
            <button type="submit" class="btn btn-primary" :disabled="create.busy.value">
              <span v-if="create.busy.value" class="loading loading-spinner loading-sm"></span>
              <i v-else class="bi bi-plus-lg"></i> Add search
            </button>
            <span class="text-sm text-base-content/60">
              Matching listings already online appear in Items right away; you are notified of new ones only.
            </span>
          </div>
        </form>
      </SectionCard>
    </Transition>

    <SectionCard v-if="data.queries.length" title="Current searches" icon="bi-list-ul" flush>
      <template #actions>
        <span class="badge badge-ghost">{{ data.queries.length }}</span>
        <button type="button" class="btn btn-error btn-outline btn-sm" @click="confirmRemoveAll = true">
          <i class="bi bi-trash"></i> Remove all
        </button>
      </template>
      <ul class="divide-y divide-base-300">
        <li v-for="(query, index) in data.queries" :key="query.query_id" class="flex flex-wrap items-center gap-4 px-5 py-4">
          <span class="badge badge-primary badge-outline">{{ index + 1 }}</span>
          <div class="min-w-0 flex-1">
            <p class="font-semibold">{{ query.display }}</p>
            <p class="text-sm text-base-content/60">{{ query.summary }}</p>
            <p class="mt-1 text-xs text-base-content/50">
              <i class="bi bi-clock-history"></i> Last item: {{ query.last_found_item ?? 'never' }}
            </p>
          </div>
          <div class="flex flex-wrap gap-2">
            <RouterLink :to="{ path: '/items', query: { query: query.query_id } }" class="btn btn-sm btn-soft btn-primary">
              <i class="bi bi-box-seam"></i> Items
            </RouterLink>
            <button type="button" class="btn btn-sm btn-soft" @click="startEdit(query)"><i class="bi bi-pencil"></i> Edit</button>
            <button type="button" class="btn btn-sm btn-soft btn-error" @click="askRemove(query)">
              <i class="bi bi-trash"></i> Remove
            </button>
          </div>
        </li>
      </ul>
    </SectionCard>
  </template>

  <dialog ref="editDialog" class="modal" @close="editing = null">
    <div class="modal-box w-11/12 max-w-4xl">
      <form v-if="editing && editForm && data" class="space-y-4" @submit.prevent="save">
        <h3 class="text-lg font-bold">Edit “{{ editing.display }}”</h3>
        <QueryBuilder v-model="editForm" :options="data.builder" :prefix="`edit${editing.query_id}`" />
        <div v-if="editing.extra_filters.length" role="alert" class="alert alert-info alert-soft text-sm">
          <i class="bi bi-info-circle"></i>
          This search also has filters that can't be edited here ({{ editing.extra_filters.join(', ') }}). They are kept.
        </div>
        <p class="text-xs text-base-content/60">
          Changing the filters restarts the search: matching listings online at that moment are listed in Items, not notified.
        </p>
        <FormErrors :errors="update.errors.value" />
        <div class="modal-action">
          <button type="button" class="btn btn-ghost" @click="editDialog?.close()">Cancel</button>
          <button type="submit" class="btn btn-primary" :disabled="update.busy.value">
            <span v-if="update.busy.value" class="loading loading-spinner loading-sm"></span> Save changes
          </button>
        </div>
      </form>
    </div>
    <form method="dialog" class="modal-backdrop"><button aria-label="Close">close</button></form>
  </dialog>

  <ConfirmModal v-model="confirmRemove" title="Remove this search?" confirm-label="Remove" :busy="removal.busy.value" @confirm="remove">
    <strong>{{ removing?.display }}</strong> and the items it found will be removed.
  </ConfirmModal>
  <ConfirmModal v-model="confirmRemoveAll" title="Remove ALL searches?" confirm-label="Remove all" :busy="removal.busy.value" @confirm="removeAll">
    Every search and the items they found will be removed. This cannot be undone.
  </ConfirmModal>
</template>

<style scoped>
.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.2s ease;
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
