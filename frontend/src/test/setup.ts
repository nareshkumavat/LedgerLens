import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

afterEach(() => {
  cleanup()
})

if (typeof URL !== 'undefined') {
  const nativeCreateObjectURL =
    typeof URL.createObjectURL === 'function' ? URL.createObjectURL.bind(URL) : null
  // jsdom 31 implements URL.createObjectURL internally via _buffer and throws
  // on cross-realm Node fetch Blobs; fall back cleanly inside the test harness.
  Object.defineProperty(URL, 'createObjectURL', {
    writable: true,
    configurable: true,
    value: (obj: Blob | MediaSource) => {
      if (nativeCreateObjectURL) {
        try {
          return nativeCreateObjectURL(obj)
        } catch {
          return 'blob:ledgerlens-test'
        }
      }
      return 'blob:ledgerlens-test'
    },
  })
  if (typeof URL.revokeObjectURL !== 'function') {
    Object.defineProperty(URL, 'revokeObjectURL', {
      writable: true,
      configurable: true,
      value: () => undefined,
    })
  }
}

if (typeof Element !== 'undefined' && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => undefined
}

if (typeof HTMLElement !== 'undefined') {
  if (!HTMLElement.prototype.hasPointerCapture) {
    HTMLElement.prototype.hasPointerCapture = () => false
  }
  if (!HTMLElement.prototype.setPointerCapture) {
    HTMLElement.prototype.setPointerCapture = () => undefined
  }
  if (!HTMLElement.prototype.releasePointerCapture) {
    HTMLElement.prototype.releasePointerCapture = () => undefined
  }
}

// Node/undici fetch omits Origin on mutations; browsers always send Origin on
// state-changing requests. Match browser behavior in the jsdom test harness so
// the backend can fail closed on missing Origin in production.
if (typeof globalThis.fetch === 'function' && typeof window !== 'undefined') {
  const nativeFetch = globalThis.fetch.bind(globalThis)
  const mutatingMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
  globalThis.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase()
    if (!mutatingMethods.has(method)) {
      return nativeFetch(input, init)
    }
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined))
    if (!headers.has('origin') && window.location?.origin && window.location.origin !== 'null') {
      headers.set('Origin', window.location.origin)
    }
    return nativeFetch(input, { ...init, headers })
  }
}

// jsdom treats Origin as a forbidden XHR header and omits it on same-origin
// requests, whereas real browsers automatically send Origin on all
// state-changing requests. Inject Origin at the jsdom 31 dispatcher transport
// layer (with Node http.request fallback) inside Vitest only so the production
// backend runs unmodified with require_origin_for_mutations=True.
if (typeof window !== 'undefined') {
  const mutatingMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
  const win = window as unknown as {
    _settings?: {
      dispatcher?: {
        request?: (opts: { method?: string; headers?: unknown }) => unknown
      }
    }
  }
  const dispatcher = win._settings?.dispatcher
  if (dispatcher && typeof dispatcher.request === 'function') {
    const origDispatch = dispatcher.request.bind(dispatcher)
    dispatcher.request = (opts: { method?: string; headers?: unknown }) => {
      const method = String(opts?.method ?? 'GET').toUpperCase()
      const origin = window.location?.origin
      if (mutatingMethods.has(method) && origin && origin !== 'null') {
        const headersObj = opts.headers as {
          contains?: (name: string) => boolean
          set?: (name: string, value: string) => void
        } | null | undefined
        if (headersObj && typeof headersObj.contains === 'function' && typeof headersObj.set === 'function') {
          if (!headersObj.contains('Origin')) {
            headersObj.set('Origin', origin)
          }
        } else if (Array.isArray(opts.headers)) {
          const pairs = opts.headers as Array<[string, string]>
          if (!pairs.some(([k]) => String(k).toLowerCase() === 'origin')) {
            opts = { ...opts, headers: [...pairs, ['Origin', origin]] }
          }
        } else if (opts.headers && typeof opts.headers === 'object') {
          const map = opts.headers as Record<string, string | string[]>
          if (!Object.keys(map).some((k) => k.toLowerCase() === 'origin')) {
            opts = { ...opts, headers: { ...map, Origin: origin } }
          }
        } else {
          opts = { ...opts, headers: { Origin: origin } }
        }
      }
      return origDispatch(opts)
    }
  }
}

if (typeof window !== 'undefined' && typeof process !== 'undefined' && process.versions?.node) {
  const http = await import('node:http')
  const mutatingMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
  const origRequest = http.default.request.bind(http.default)
  http.default.request = ((...args: Parameters<typeof http.default.request>) => {
    const first = args[0]
    const second = args[1]
    const isUrlOrStr = typeof first === 'string' || first instanceof URL
    const opts = (
      isUrlOrStr
        ? (typeof second === 'object' && second !== null ? second : null)
        : first
    ) as (import('node:http').RequestOptions | null)
    if (opts && mutatingMethods.has(String(opts.method ?? 'GET').toUpperCase())) {
      const headers: import('node:http').OutgoingHttpHeaders = {
        ...(opts.headers as import('node:http').OutgoingHttpHeaders | undefined),
      }
      const hasOrigin = Object.keys(headers).some((k) => k.toLowerCase() === 'origin')
      if (!hasOrigin && window.location?.origin && window.location.origin !== 'null') {
        headers.Origin = window.location.origin
        if (isUrlOrStr) {
          args[1] = { ...opts, headers }
        } else {
          ;(args as [import('node:http').RequestOptions, ...unknown[]])[0] = { ...opts, headers }
        }
      }
    }
    return origRequest(...args)
  }) as typeof http.default.request
}
