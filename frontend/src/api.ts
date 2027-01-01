import { useCallback, useEffect, useState } from 'react'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

/** Sent when the server no longer accepts us, so that the app asks again who is signed in. */
export const ACCESS_CHANGED = 'access-changed'

export async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'The server cannot be reached. We keep trying.')
  }
  if (response.ok) return response.json()
  const detail = (await response.json().catch(() => ({}))).detail
  const message = typeof detail === 'string' ? detail : 'Please check what you entered.'
  const isSigningIn = path === '/me' || path === '/sign-in'
  if ((response.status === 401 || response.status === 403) && !isSigningIn) {
    window.dispatchEvent(new Event(ACCESS_CHANGED))
  }
  throw new ApiError(response.status, response.status >= 500 ? 'The server had a problem. We keep trying.' : message)
}

/** Reads a path now, and again every few seconds while the page is visible. */
export function useData<T>(path: string, seconds = 4) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState<ApiError>()
  const [turn, setTurn] = useState(0)

  useEffect(() => {
    let isCurrent = true
    let timer = 0
    async function read() {
      if (!document.hidden) {
        try {
          const found = await call<T>(path)
          if (!isCurrent) return
          setData(found)
          setError(undefined)
        } catch (problem) {
          if (!isCurrent) return
          setError(problem as ApiError)
        }
      }
      timer = window.setTimeout(read, seconds * 1000)
    }
    read()
    return () => {
      isCurrent = false
      window.clearTimeout(timer)
    }
  }, [path, seconds, turn])

  const reload = useCallback(() => setTurn((value) => value + 1), [])
  return { data, error, reload }
}
