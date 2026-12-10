import { describe, expect, it } from 'vitest'
import { BPMN_TEXT_RENDERER_CONFIG } from './bpmnTextStyle'

describe('BPMN text renderer configuration', () => {
  it('keeps task names and external captions readable at related sizes', () => {
    expect(BPMN_TEXT_RENDERER_CONFIG.defaultStyle).toMatchObject({
      fontFamily: 'Arial, "Microsoft YaHei", sans-serif',
      fontSize: 18,
      fontWeight: '500',
      lineHeight: 1.25,
    })
    expect(BPMN_TEXT_RENDERER_CONFIG.externalStyle).toMatchObject({
      fontSize: 16,
      lineHeight: 1.2,
    })
  })
})
