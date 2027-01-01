import { type ReactNode, useEffect, useState } from 'react'
import type { ApiError } from './api'
import { words } from './format'

type Tone = 'good' | 'bad' | 'warn' | 'cold' | 'quiet'

const TONES: Record<string, Tone> = {
  RECOVERED: 'good', RELEASED: 'good', APPROVED: 'good', CONNECTED: 'good', RUNNING: 'good',
  PARTIAL: 'warn', PENDING: 'warn', UNDER_REVIEW: 'warn', JOINING: 'warn', TEMPORARY: 'warn', OPEN: 'warn',
  LOST: 'bad', CUT_OFF: 'bad', SUSPENDED: 'bad', FAILED: 'bad', LAPSED: 'bad', NOT_CONFIRMED: 'bad',
  ACTIVE: 'cold', PERMANENT: 'cold', FREEZE: 'cold', RELEASE_REFUSED: 'cold', LINKED: 'cold',
}

export function Tag({ code, children }: { code: string; children?: ReactNode }) {
  return <span className={`tag ${TONES[code] ?? 'quiet'}`}>{children ?? words(code)}</span>
}

export function Page({ title, intro, children }: { title: string; intro?: string; children: ReactNode }) {
  useEffect(() => {
    document.title = `${title} - Golden Hour`
  }, [title])
  return (
    <main>
      <header className="page-head">
        <h1>{title}</h1>
        {intro && <p>{intro}</p>}
      </header>
      {children}
    </main>
  )
}

/** Shows what a reading of the server gave: nothing yet, a problem, or the data. */
export function Loaded<T>(props: { data?: T; error?: ApiError; children: (data: T) => ReactNode }) {
  const { data, error, children } = props
  return (
    <>
      {error && (
        <p className="alert" role="alert">
          {error.message}
        </p>
      )}
      {data === undefined ? !error && <p className="empty">Loading…</p> : children(data)}
    </>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>
}

/** Wide tables scroll inside their own box, and never the page. */
export function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="table">
      <table>
        <thead>
          <tr>
            {head.map((name) => (
              <th key={name} className={name.startsWith('#') ? 'number' : undefined}>
                {name.replace('#', '')}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}

/** A button for what cannot be undone: it asks once more in place. */
export function ConfirmButton(props: { label: string; question: string; onConfirm: () => void }) {
  const [isAsking, setAsking] = useState(false)
  if (!isAsking) {
    return (
      <button type="button" className="plain" onClick={() => setAsking(true)}>
        {props.label}
      </button>
    )
  }
  return (
    <span className="confirm">
      {props.question}
      <button type="button" className="danger" onClick={props.onConfirm}>
        {props.label}
      </button>
      <button type="button" className="plain" onClick={() => setAsking(false)}>
        Keep
      </button>
    </span>
  )
}

export function Figure({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
  return (
    <div className="figure">
      <dt>{label}</dt>
      <dd>{value}</dd>
      {note && <small>{note}</small>}
    </div>
  )
}
