import { uploadRefusal, uploadRefusalKey } from './upload-options';

describe('uploadRefusal', () => {
  it('reads the code and the reason the server gave', () => {
    const error = {
      error: { code: 'already_uploaded', detail: 'Already there.' },
    };
    expect(uploadRefusal(error)).toEqual({
      code: 'already_uploaded',
      detail: 'Already there.',
    });
  });

  it('is empty when the answer has none', () => {
    expect(uploadRefusal(new Error('network'))).toEqual({
      code: '',
      detail: '',
    });
  });

  it('gives each refusal its own text', () => {
    expect(uploadRefusalKey('no_render')).toBe('ytUpload.noRender');
    expect(uploadRefusalKey('already_uploaded')).toBe(
      'ytUpload.alreadyUploaded',
    );
    expect(uploadRefusalKey('something else')).toBe('ytUpload.failed');
  });
});
