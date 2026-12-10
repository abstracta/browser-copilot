<script lang="ts" setup>
import ToastMessage from './ToastMessage.vue'

defineProps<{ message: string, actionLabel: string }>()
const emit = defineEmits<{
  (e: 'action'): void
  (e: 'close-toast'): void
}>()

const onAction = () => {
  emit('action')
  emit('close-toast')
}
</script>

<template>
  <div class="flex flex-col gap-2">
    <ToastMessage :message="message" />
    <button class="self-start px-3 h-7 rounded-md text-white bg-violet-600 hover:bg-violet-800" @click.stop="onAction">
      {{ actionLabel }}
    </button>
  </div>
</template>
