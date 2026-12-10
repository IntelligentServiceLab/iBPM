import { describe, expect, it } from 'vitest'
import { buildUploadRequest, validateBpmnXml } from './validation'
import { EMPTY_BPMN_XML } from './defaultXml'

describe('workbench validation', () => {
  it('accepts the default BPMN XML and rejects empty/invalid content', () => {
    expect(validateBpmnXml(EMPTY_BPMN_XML)).toBeNull()
    expect(validateBpmnXml('')).toContain('is required')
    expect(validateBpmnXml('digraph process {}')).toContain('BPMN XML')
  })

  it('requires upload metadata and produces a typed payload', () => {
    const missing = buildUploadRequest(EMPTY_BPMN_XML, { title: '', description: '' })
    expect(missing).toContain('process name')
    const payload = buildUploadRequest(EMPTY_BPMN_XML, { title: '采购审批', description: '部门审批流程' })
    expect(payload).toMatchObject({ format: 'bpmn_xml', notation: 'bpmn', title: '采购审批', create_new_version: true })
  })

  it('rejects missing node labels and broken sequence-flow references', () => {
    expect(validateBpmnXml(EMPTY_BPMN_XML.replace('name="Complete application"', ''))).toContain(
      'Every task',
    )
    expect(validateBpmnXml(EMPTY_BPMN_XML.replace('targetRef="Task_1"', 'targetRef="Missing_1"'))).toContain(
      'missing node',
    )
  })
})
