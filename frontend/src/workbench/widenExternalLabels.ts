// bpmn-js measures external text to its exact width, then wraps whenever the
// measured line is not strictly narrower than that width. A small allowance
// keeps short Chinese condition labels on one line after import and re-import.
export function widenExternalLabels(modeler: { get: (name: string) => any }) {
  const renderer = modeler.get('textRenderer')
  const original = renderer.getExternalLabelBounds.bind(renderer)
  renderer.getExternalLabelBounds = (bounds: unknown, text: string) => {
    const measured = original(bounds, text)
    return { ...measured, x: measured.x - 4, width: measured.width + 8 }
  }
}
