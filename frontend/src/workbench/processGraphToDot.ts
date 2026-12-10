import type { ProcessGraph } from './types'

const quote = (value: string) => `"${value.replaceAll('\\', '\\\\').replaceAll('"', '\\"').replaceAll('\n', '\\n')}"`

export function processGraphToDot(graph: ProcessGraph): string {
  const nodes = graph.nodes.map((node) => {
    const presentation = ({
      start_event: 'shape=circle,label=""',
      end_event: 'shape=doublecircle,label=""',
      activity: `shape=box,style="rounded",label=${quote(node.label || node.id)}`,
      and_gateway: 'shape=diamond,label="+"',
      or_gateway: 'shape=diamond,label="O"',
      xor_gateway: 'shape=diamond,label="X"',
      sub_process: `shape=box,style="rounded,dashed",label=${quote(node.label || node.id)}`,
      place: `shape=circle,label=${quote(node.label || node.id)}`,
      transition: `shape=box,label=${quote(node.label || node.id)}`,
      unknown: `shape=box,label=${quote(node.label || node.id)}`,
    } as const)[node.kind]
    return `  ${quote(node.id)} [${presentation}];`
  })
  const edges = graph.edges.map((edge) => `  ${quote(edge.source)} -> ${quote(edge.target)}${edge.label ? ` [label=${quote(edge.label)}]` : ''};`)
  return ['digraph FlowSeekProcess {', '  rankdir=LR;', '  graph [bgcolor="transparent",pad="0.3"];', '  node [fontname="Arial",color="#2F7D5A",fontcolor="#183127"];', '  edge [color="#60736A"];', ...nodes, ...edges, '}'].join('\n')
}
