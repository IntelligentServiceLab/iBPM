declare module 'bpmn-js/lib/Modeler' {
  interface ModelerOptions {
    container: HTMLElement
    textRenderer?: {
      defaultStyle?: TextRendererStyle
      externalStyle?: TextRendererStyle
    }
  }

  interface TextRendererStyle {
    fontFamily?: string
    fontSize?: number
    fontWeight?: string
    lineHeight?: number
  }

  interface BpmnModelerInstance {
    importXML(xml: string): Promise<{ warnings?: unknown[] }>
    saveXML(options?: { format?: boolean }): Promise<{ xml: string }>
    saveSVG(): Promise<{ svg: string }>
    get<T = unknown>(name: string): T
    on(event: string, callback: (event: any) => void): void
    destroy(): void
  }

  const BpmnModeler: new (options: ModelerOptions) => BpmnModelerInstance
  export default BpmnModeler
}
