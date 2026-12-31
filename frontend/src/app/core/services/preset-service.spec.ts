import { cutRenderPresets, renderPresets } from './preset-service';

describe('render presets', () => {
  it('offers low and medium, quick, and a high one made for quality', () => {
    expect(renderPresets.map((preset) => preset.label)).toEqual([
      'Low',
      'Medium',
      'High',
    ]);
  });

  it('stores the high choice as the AV1 render', () => {
    expect(renderPresets.find((p) => p.label === 'High')?.value).toBe(
      'high_av1',
    );
  });

  it('does not offer the YouTube master as a quality: it comes with a high render', () => {
    expect(cutRenderPresets.some((p) => p.value === 'youtube')).toBeFalse();
  });
});
