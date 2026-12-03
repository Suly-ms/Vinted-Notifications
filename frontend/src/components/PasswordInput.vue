<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useAttrs } from 'vue'

// A password field with a show/hide button. The value is masked again when its form is submitted.
defineOptions({ inheritAttrs: false })
const model = defineModel<string>({ default: '' })
withDefaults(defineProps<{ size?: 'sm' | 'md' }>(), { size: 'md' })
const visible = ref(false)
// `class` styles the frame (label); every other attribute goes to the <input>.
const attrs = useAttrs()
const inputAttrs = computed(() => {
  const { class: _class, ...rest } = attrs
  return rest
})
const input = ref<HTMLInputElement | null>(null)

function toggle() {
  visible.value = !visible.value
  input.value?.focus()
}
const hide = () => (visible.value = false)
let form: HTMLFormElement | null = null
onMounted(() => {
  form = input.value?.form ?? null
  form?.addEventListener('submit', hide)
})
onBeforeUnmount(() => form?.removeEventListener('submit', hide))
</script>

<template>
  <label class="input w-full" :class="[size === 'sm' ? 'input-sm' : '', $attrs.class]">
    <i class="bi bi-key opacity-50"></i>
    <input
      ref="input"
      v-model="model"
      v-bind="inputAttrs"
      :type="visible ? 'text' : 'password'"
      class="grow"
    />
    <button
      type="button"
      class="btn btn-ghost btn-xs btn-circle"
      :aria-label="visible ? 'Hide password' : 'Show password'"
      :aria-pressed="visible"
      :title="visible ? 'Hide password' : 'Show password'"
      @click="toggle"
    >
      <i class="bi" :class="visible ? 'bi-eye-slash' : 'bi-eye'"></i>
    </button>
  </label>
</template>
