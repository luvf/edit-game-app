/**
 * The presets a person may ask for. The server knows more (the files already
 * rendered with an older one stay readable); only these are offered, and it
 * refuses any other.
 */
export type RenderPresetValue =
  | 'low'
  | 'medium'
  | 'high'
  | 'low_av1'
  | 'medium_av1'
  | 'high_av1'
  | 'youtube';

interface RenderPresetOption {
  value: RenderPresetValue;
  label: string;
  description?: string;
}

export const renderPresets: RenderPresetOption[] = [
  {
    value: 'low',
    label: 'Low',
    description: 'Rapide, petit fichier',
  },
  {
    value: 'medium',
    label: 'Medium',
    description: 'Rapide, qualité correcte',
  },
  {
    // Stored as high_av1: the quality made for quality, slow to encode.
    value: 'high_av1',
    label: 'High',
    description: 'Haute qualité (AV1), plus lent',
  },
];

/**
 * A cut is rendered with the same choices as a proxy. Its YouTube master (4K,
 * overkill, for the upload) is not a choice: it comes with a high render.
 */
export const cutRenderPresets: RenderPresetOption[] = renderPresets;
