<script setup lang="ts">
import { ref, watch } from 'vue'

// A confirmation dialog: open it with v-model, listen to @confirm.
const open = defineModel<boolean>({ default: false })
withDefaults(
  defineProps<{ title: string; confirmLabel?: string; danger?: boolean; busy?: boolean }>(),
  { confirmLabel: 'Confirm', danger: true, busy: false },
)
const emit = defineEmits<{ confirm: [] }>()
const dialog = ref<HTMLDialogElement | null>(null)

watch(open, (value) => {
  if (value && !dialog.value?.open) dialog.value?.showModal()
  if (!value && dialog.value?.open) dialog.value.close()
})
</script>

<template>
  <dialog ref="dialog" class="modal" @close="open = false">
    <div class="modal-box">
      <h3 class="text-lg font-bold">{{ title }}</h3>
      <div class="py-4"><slot /></div>
      <div class="modal-action">
        <button type="button" class="btn btn-ghost" @click="open = false">Cancel</button>
        <button
          type="button"
          class="btn"
          :class="danger ? 'btn-error' : 'btn-primary'"
          :disabled="busy"
          @click="emit('confirm')"
        >
          <span v-if="busy" class="loading loading-spinner loading-sm"></span>
          {{ confirmLabel }}
        </button>
      </div>
    </div>
    <form method="dialog" class="modal-backdrop"><button aria-label="Close">close</button></form>
  </dialog>
</template>
