import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useAppStore = defineStore('app', () => {
  const apiReady = ref(false)
  const phase = ref('P0')

  function setApiReady(value: boolean) {
    apiReady.value = value
  }

  return { apiReady, phase, setApiReady }
})