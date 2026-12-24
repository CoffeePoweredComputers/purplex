import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import ProbeSettingsSection from '../shared/ProbeSettingsSection.vue'
import { type ProbeMode, useProbeConfig } from '@/composables/admin/useProbeConfig'
import { withSetup } from '@/test/setup'

const LIMIT_FIELDS = ['max_probes', 'refill_seconds', 'cooldown_attempts', 'cooldown_refill']

function setup() {
  const config = withSetup(() => useProbeConfig())
  return { config, wrapper: mount(ProbeSettingsSection, { props: { config } }) }
}

describe('ProbeSettingsSection', () => {
  it('offers the three modes with Unlimited selected', () => {
    const { wrapper } = setup()
    expect(wrapper.findAll('.segment').map(s => s.text())).toEqual([
      'Unlimited', 'Timed refill', 'Submit to refill',
    ])
    expect(wrapper.findAll('.segment').map(s => s.attributes('aria-pressed'))).toEqual([
      'true', 'false', 'false',
    ])
  })

  it.each<[ProbeMode, string[]]>([
    ['explore', []],
    ['timed', ['max_probes', 'refill_seconds']],
    ['cooldown', ['max_probes', 'cooldown_attempts', 'cooldown_refill']],
  ])('%s shows only the fields it needs', async (mode, fields) => {
    const { config, wrapper } = setup()
    config.setProbeMode(mode)
    await nextTick()
    expect(LIMIT_FIELDS.filter(id => wrapper.find(`#${id}`).exists())).toEqual(fields)
    expect(wrapper.find('#probe_first_reminder').exists()).toBe(true)
  })

  it('says when the refill is out of bounds, and keeps what was typed', async () => {
    const { config, wrapper } = setup()
    config.setProbeMode('timed')
    await nextTick()
    await wrapper.find('#refill_seconds').setValue('5')
    expect(config.refillSeconds.value).toBe(5)
    expect(wrapper.find('.validation-warning').text()).toContain('between 10 and 1800')
  })

  it('turns the reminder on', async () => {
    const { config, wrapper } = setup()
    await wrapper.find('#probe_first_reminder').setValue(true)
    expect(config.getConfigForApi().probe_first_reminder).toBe(true)
  })

  it('takes a default question as the arguments of a call, and says what is wrong', async () => {
    const config = withSetup(() => useProbeConfig({ signature: () => 'def area(w: int, h: int) -> int' }))
    const wrapper = mount(ProbeSettingsSection, { props: { config } })
    expect(wrapper.find('.default-probe-call').text()).toContain('area(')

    await wrapper.find('#default_probe').setValue('2, "x"')
    expect(wrapper.find('#default_probe').attributes('aria-invalid')).toBe('true')
    expect(wrapper.find('.validation-warning').text()).toContain('h: ')

    await wrapper.find('#default_probe').setValue('2, 3')
    expect(wrapper.find('.validation-warning').exists()).toBe(false)
    expect(config.getConfigForApi().default_probe).toEqual({ w: 2, h: 3 })
  })

  it('says that a saved default question it cannot show is kept', async () => {
    const config = withSetup(() => useProbeConfig({ signature: () => 'def f(x: int) -> int' }))
    config.loadConfig({ probe_mode: 'explore', default_probe: { x: 2 ** 60 } })
    const wrapper = mount(ProbeSettingsSection, { props: { config } })
    expect(wrapper.find('.default-probe-setting').text()).toContain('It is kept until you type another one')
    await wrapper.find('#default_probe').setValue('5')
    expect(wrapper.find('.default-probe-setting').text()).not.toContain('It is kept')
  })
})
