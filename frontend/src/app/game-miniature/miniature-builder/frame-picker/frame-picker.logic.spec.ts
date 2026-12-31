import { VideoFile, VideoFiles } from '../../../core/models/models';
import {
  cropRect,
  FRAME_HEIGHT,
  FRAME_WIDTH,
  formatPosition,
  offsetsFromTopLeft,
  OVERLAY_WIDTH,
  playbackOrder,
  zoomAround,
} from './frame-picker.logic';

const file = (url: string) => ({ url, format: 'mp4', fps: 59.94 }) as VideoFile;

describe('playbackOrder', () => {
  it('tries the file the frame is extracted from first', () => {
    const files: VideoFiles = {
      low: file('l'),
      youtube: file('y'),
      high: file('h'),
    };

    expect(playbackOrder(files, 'high')).toEqual(['high', 'youtube', 'low']);
  });

  it('keeps an HEVC high behind what Firefox can read', () => {
    const files: VideoFiles = { high: file('h'), low: file('l') };

    expect(playbackOrder(files, null)).toEqual(['low', 'high']);
  });

  it('ignores a source quality the render does not carry', () => {
    expect(playbackOrder({ youtube: file('y') }, 'high')).toEqual(['youtube']);
  });

  it('never offers the archive', () => {
    expect(playbackOrder({ archive: file('a') }, null)).toEqual([]);
  });
});

describe('crop geometry', () => {
  it('fills the height and leaves room for the band at zoom 1', () => {
    const rect = cropRect(0, 0, 1);

    expect(rect.w).toBe(FRAME_WIDTH - OVERLAY_WIDTH);
    expect(rect.h).toBe(FRAME_HEIGHT);
  });

  it('places the rectangle between the edges', () => {
    const rect = cropRect(1, 1, 2);

    expect(rect.x + rect.w).toBeCloseTo(FRAME_WIDTH);
    expect(rect.y + rect.h).toBeCloseTo(FRAME_HEIGHT);
  });

  it('round-trips offsets through the top-left corner', () => {
    const rect = cropRect(0.3, 0.7, 2.5);

    const offsets = offsetsFromTopLeft(rect.x, rect.y, 2.5);

    expect(offsets.xOffset).toBeCloseTo(0.3);
    expect(offsets.yOffset).toBeCloseTo(0.7);
  });

  it('keeps the rectangle inside the frame when dragged out', () => {
    expect(offsetsFromTopLeft(-500, 5000, 2)).toEqual({
      xOffset: 0,
      yOffset: 1,
    });
  });

  it('zooms around the pointer, which stays put', () => {
    const before = { xOffset: 0.5, yOffset: 0.5, zoom: 2 };
    const start = cropRect(before.xOffset, before.yOffset, before.zoom);
    const pointX = start.x + start.w / 4;
    const pointY = start.y + start.h / 2;

    const after = zoomAround(before, 1.1, pointX, pointY);
    const rect = cropRect(after.xOffset, after.yOffset, after.zoom);

    expect(after.zoom).toBeCloseTo(2.2);
    expect((pointX - rect.x) / rect.w).toBeCloseTo(0.25);
    expect((pointY - rect.y) / rect.h).toBeCloseTo(0.5);
  });

  it('caps the zoom', () => {
    expect(
      zoomAround({ xOffset: 0, yOffset: 0, zoom: 5 }, 1.1, 0, 0).zoom,
    ).toBe(5);
    expect(
      zoomAround({ xOffset: 0, yOffset: 0, zoom: 1 }, 0.5, 0, 0).zoom,
    ).toBe(1);
  });
});

describe('formatPosition', () => {
  it('shows minutes, seconds and the frame within the second', () => {
    expect(formatPosition(754.5, 60)).toBe('12:34.30');
  });

  it('shows zero for an unknown position', () => {
    expect(formatPosition(Number.NaN, 60)).toBe('00:00.00');
  });
});
