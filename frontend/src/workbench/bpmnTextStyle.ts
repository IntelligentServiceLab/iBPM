export const BPMN_TEXT_RENDERER_CONFIG = {
  defaultStyle: {
    fontFamily: 'Arial, "Microsoft YaHei", sans-serif',
    fontSize: 18,
    fontWeight: '500',
    lineHeight: 1.25,
  },
  // Keep event and condition captions readable alongside 18px task names.
  externalStyle: {
    fontFamily: 'Arial, "Microsoft YaHei", sans-serif',
    fontSize: 16,
    fontWeight: 'normal',
    lineHeight: 1.2,
  },
} as const
