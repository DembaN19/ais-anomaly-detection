// Where the browser reaches the API. Built empty for the platform: same origin as the page,
// through the web proxy (which authenticates the user and forwards /api and /ws).
// The localhost defaults serve `npm run dev` against a local API.
export const API_URL: string = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';

/** WebSocket URL of the live feed; same origin (wss on https) when none is configured. */
export function wsUrl(
  configured: string | undefined = import.meta.env.VITE_WS_URL,
  page: Pick<Location, 'protocol' | 'host'> = window.location,
): string {
  if (configured === undefined) return 'ws://localhost:8000/ws/ais';
  if (configured) return configured;
  const scheme = page.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${page.host}/ws/ais`;
}

/** The URL if it is an absolute https link, else null: a sanctions list entry (external data)
 * must not turn into a javascript:, data: or plain-http link in the page. */
export function safeExternalUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    return new URL(url).protocol === 'https:' ? url : null;
  } catch {
    return null;
  }
}
