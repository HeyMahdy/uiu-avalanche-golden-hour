import { type FormEvent, type ReactNode, useState } from 'react'
import { Link } from 'react-router-dom'
import { call } from '../api'
import { BANKS } from '../format'
import type { Me } from '../types'

type Enter = (me: Me) => void

function Frame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="entry">
      <div className="entry-box">
        <p className="brand">Golden Hour</p>
        <h1>{title}</h1>
        {children}
      </div>
    </div>
  )
}

function useForm(path: string, onEnter: Enter) {
  const [problem, setProblem] = useState('')
  const [isBusy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true)
    setProblem('')
    try {
      onEnter(await call<Me>(path, 'POST', form))
    } catch (error) {
      setProblem((error as Error).message)
      setBusy(false)
    }
  }
  return { problem, isBusy, submit }
}

export function SignIn({ onEnter }: { onEnter: Enter }) {
  const { problem, isBusy, submit } = useForm('/sign-in', onEnter)
  return (
    <Frame title="Sign in">
      <form onSubmit={submit}>
        <label>
          Email
          <input name="email" type="email" autoComplete="username" required autoFocus />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="current-password" required />
        </label>
        {problem && <p className="alert" role="alert">{problem}</p>}
        <button disabled={isBusy}>Sign in</button>
      </form>
      <p>
        Does your bank have no account yet? <Link to="/sign-up">Sign up</Link>
      </p>
    </Frame>
  )
}

export function SignUp({ onEnter }: { onEnter: Enter }) {
  const { problem, isBusy, submit } = useForm('/sign-up', onEnter)
  return (
    <Frame title="Sign up your bank">
      <form onSubmit={submit}>
        <label>
          Bank
          <select name="bank" required defaultValue="">
            <option value="" disabled>
              Choose your bank
            </option>
            {Object.entries(BANKS).map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Your name
          <input name="name" autoComplete="name" minLength={2} maxLength={80} required />
        </label>
        <label>
          Work email
          <input name="email" type="email" autoComplete="username" required />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="new-password" minLength={10} maxLength={200} required />
          <small>At least 10 characters.</small>
        </label>
        {problem && <p className="alert" role="alert">{problem}</p>}
        <button disabled={isBusy}>Sign up</button>
      </form>
      <p>
        Already signed up? <Link to="/">Sign in</Link>
      </p>
    </Frame>
  )
}

export function Waiting({ me, onLeave }: { me: Me; onLeave: () => void }) {
  const isPending = me.bank?.access === 'PENDING'
  return (
    <Frame title={isPending ? 'Waiting for approval' : 'Access is suspended'}>
      <p>
        {isPending
          ? `${me.bank?.name} has signed up. The Golden Hour team checks every bank before it can see cases. This page opens by itself after the approval.`
          : `The Golden Hour team has suspended the portal of ${me.bank?.name}. Contact the team to open it again.`}
      </p>
      <p>Meanwhile the service goes on protecting your customers as usual.</p>
      <button type="button" className="plain" onClick={onLeave}>
        Sign out
      </button>
    </Frame>
  )
}
