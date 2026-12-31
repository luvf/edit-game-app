/**
 * The API's root. The front and the API share one address: deployed, the
 * reverse proxy sends `/api/` to Django; in development, `ng serve` does
 * (proxy.conf.json).
 */
export const API_URL = '/api/';
