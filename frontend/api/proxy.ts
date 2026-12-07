// Vercel Edge Function: relays /api/* to the backend at BACKEND_URL (set in the Vercel project).
// The browser only ever talks to the Vercel domain, so the session cookie stays first-party.
export const config = { runtime: 'edge' }

declare const process: { env: Record<string, string | undefined> }

const DROP_REQUEST_HEADERS = ['host', 'connection', 'content-length']
// fetch() has already decompressed the body, so these would describe the wrong bytes.
const DROP_RESPONSE_HEADERS = ['content-encoding', 'content-length', 'transfer-encoding']

export default async function handler(req: Request): Promise<Response> {
  const backend = process.env.BACKEND_URL?.replace(/\/+$/, '')
  if (!backend) {
    return Response.json({ detail: 'BACKEND_URL is not set in the Vercel project.' }, { status: 500 })
  }

  const url = new URL(req.url)
  const path = url.searchParams.get('path') ?? ''
  url.searchParams.delete('path')
  const query = url.searchParams.toString()
  const target = `${backend}/api/${path}${query ? `?${query}` : ''}`

  const headers = new Headers(req.headers)
  for (const name of DROP_REQUEST_HEADERS) headers.delete(name)

  let upstream: Response
  try {
    upstream = await fetch(target, {
      method: req.method,
      headers,
      body: req.method === 'GET' || req.method === 'HEAD' ? undefined : await req.arrayBuffer(),
      redirect: 'manual',
    })
  } catch {
    return Response.json(
      { detail: 'The backend is unreachable. Is the laptop on with Docker and the tunnel running?' },
      { status: 502 },
    )
  }

  const responseHeaders = new Headers(upstream.headers)
  for (const name of DROP_RESPONSE_HEADERS) responseHeaders.delete(name)
  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders })
}
