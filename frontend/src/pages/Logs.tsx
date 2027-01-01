import { type FormEvent, useEffect, useState } from 'react'
import { call } from '../api'
import { Empty, Page } from '../parts'

interface Found {
  total: number
  found: number
  lines: string[]
}

/** What the service logged. A search for a phone number must find nothing. */
export function Logs() {
  const [searched, setSearched] = useState('')
  const [result, setResult] = useState<Found>()
  const [problem, setProblem] = useState('')

  async function search(text: string) {
    try {
      setResult(await call<Found>('/admin/logs', 'POST', { text }))
      setSearched(text)
      setProblem('')
    } catch (error) {
      setProblem((error as Error).message)
    }
  }

  useEffect(() => {
    search('')
  }, [])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    search(String(new FormData(event.currentTarget).get('text')).trim())
  }

  return (
    <Page title="Logs" intro="What the service logged, newest first. Phone numbers, keys and codes are removed before a line is written.">
      <form className="toolbar search" onSubmit={submit} role="search">
        <label className="inline">
          Search
          <input name="text" type="search" maxLength={200} placeholder="A phone number, a case, a word" />
        </label>
        <button>Search</button>
      </form>
      {problem && <p className="alert" role="alert">{problem}</p>}
      {result && (
        <>
          <p role="status">
            {searched
              ? `${result.found.toLocaleString('en-US')} of ${result.total.toLocaleString('en-US')} lines contain “${searched}”.`
              : `${result.total.toLocaleString('en-US')} lines.`}
            {result.found > result.lines.length && ` The newest ${result.lines.length} are below.`}
          </p>
          {result.lines.length > 0 ? <pre className="log">{result.lines.join('\n')}</pre> : <Empty>Nothing found.</Empty>}
        </>
      )}
    </Page>
  )
}
