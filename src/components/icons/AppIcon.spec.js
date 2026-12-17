import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { useThemeStore } from '@/store/theme'
import AppIcon from './AppIcon.vue'

describe('сезонные иконки', () => {
  it('показывает зимний набор и сохраняет состояние избранного', async () => {
    const pinia = createPinia()
    useThemeStore(pinia).setTheme('winter')
    const wrapper = mount(AppIcon, { props: { name: 'home', size: 18 }, global: { plugins: [pinia] } })
    for (const name of ['home', 'user', 'random', 'fingerprint', 'search', 'settings', 'bell', 'bellOff', 'series', 'movie', 'heart']) {
      await wrapper.setProps({ name })
      expect(wrapper.find('.app-icon--winter path').exists()).toBe(true)
      expect(wrapper.find('svg').attributes('width')).toBe('18')
    }
    await wrapper.setProps({ filled: true })
    expect(wrapper.find('path').attributes('fill')).toBe('currentColor')
    await wrapper.setProps({ name: 'close' })
    expect(wrapper.find('.app-icon--winter').exists()).toBe(false)
    wrapper.unmount()
  })
  it('меняет рисунок без изменения размера и возвращает Lucide в классике', async () => {
    const pinia = createPinia(), theme = useThemeStore(pinia)
    const wrapper = mount(AppIcon, { props: { name: 'fingerprint', size: 17 }, global: { plugins: [pinia] } })
    const classic = wrapper.find('svg').html()
    expect(wrapper.find('.app-icon--halloween').exists()).toBe(false)
    theme.setTheme('halloween'); await wrapper.vm.$nextTick()
    expect(wrapper.find('.app-icon--halloween').exists()).toBe(true)
    expect(wrapper.find('svg').attributes('width')).toBe('17')
    expect(wrapper.find('svg').attributes('aria-hidden')).toBe('true')
    theme.setTheme('classic'); await wrapper.vm.$nextTick()
    expect(wrapper.find('svg').html()).toBe(classic)
    wrapper.unmount()
  })
})
