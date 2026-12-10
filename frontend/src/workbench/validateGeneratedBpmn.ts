/** Import into a disposable editor before replacing the user's current canvas. */
export async function validateGeneratedBpmn(xml: string, allowWarnings = false): Promise<void> {
  const host = document.createElement('div')
  host.style.cssText = 'position:fixed;left:-10000px;top:0;width:960px;height:640px;visibility:hidden;'
  document.body.append(host)
  let modeler: InstanceType<(typeof import('bpmn-js/lib/Modeler'))['default']> | null = null
  try {
    const { default: BpmnModeler } = await import('bpmn-js/lib/Modeler')
    modeler = new BpmnModeler({ container: host })
    const result = await modeler.importXML(xml)
    if (result.warnings?.length && !allowWarnings) throw new Error('Generated BPMN contains import warnings.')
  } finally {
    modeler?.destroy()
    host.remove()
  }
}
