import { csrfToken } from './auth.interceptor';

describe('csrfToken', () => {
  it('reads the cookie the server set', () => {
    expect(csrfToken('a=1; XSRF-TOKEN=abc%3D; b=2')).toBe('abc=');
  });

  it('is none without the cookie', () => {
    expect(csrfToken('a=1; b=2')).toBeNull();
    expect(csrfToken('')).toBeNull();
  });
});
