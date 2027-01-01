import { type FormEvent, useState } from 'react'
import { Link } from 'react-router-dom'
import { call, useData } from '../api'
import { BANKS, date, dateTime, taka, time, words } from '../format'
import { ConfirmButton, Empty, Figure, Loaded, Page, Table, Tag } from '../parts'
import type { FreezeLine } from '../types'

interface BankFreeze extends FreezeLine {
  case: number
  case_id: string
  run_id: string
  is_own: boolean
}

const ALIVE = ['STARTING', 'ACTIVE', 'UNDER_REVIEW']

export function Freezes() {
  const { data, error } = useData<BankFreeze[]>('/bank/freezes')
  return (
    <Page title="Freezes" intro="Money held in your accounts, and money held at other banks for your customers.">
      <Loaded data={data} error={error}>
        {(all) => (
          <>
            <FreezeTable title="In your accounts" items={all.filter((item) => item.is_own)} />
            <FreezeTable title="For your customers, at other banks" items={all.filter((item) => !item.is_own)} />
          </>
        )}
      </Loaded>
    </Page>
  )
}

function FreezeTable({ title, items }: { title: string; items: BankFreeze[] }) {
  const held = items.filter((item) => ALIVE.includes(item.status)).reduce((sum, item) => sum + item.amount, 0)
  return (
    <section>
      <h2>{title}</h2>
      {items.length === 0 ? (
        <Empty>None so far.</Empty>
      ) : (
        <>
          <p className="muted">{taka(held)} held in all runs together.</p>
          <Table head={['Account', '#Amount', 'State', 'Started', 'Allowed by', 'Case']}>
            {items.map((item) => (
              <tr key={`${item.case}${item.freeze_id}`}>
                <td>{item.account_id}<small>{item.freeze_id}, {BANKS[item.bank]}</small></td>
                <td className="number">{taka(item.amount)}</td>
                <td>
                  <Tag code={item.status} />
                  <small>{item.ends_at ? `Temporary, until about ${time(item.ends_at)}` : words(item.kind)}</small>
                </td>
                <td>{dateTime(item.started_at)}</td>
                <td>{item.basis}</td>
                <td><Link to={`/cases/${item.case}`}>{item.run_id} / {item.case_id}</Link></td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </section>
  )
}

interface Notice {
  id: number
  title: string
  text: string
  written_at: string
  written_by: string
}

interface Answer {
  id: number
  run_id: string
  question: string
  answer: string
  sent_at: string
}

export function Notices() {
  const notices = useData<Notice[]>('/bank/notices', 10)
  const answers = useData<Answer[]>('/bank/answers', 5)
  const [edited, setEdited] = useState<number | 'new'>()
  const [problem, setProblem] = useState('')

  async function change(path: string, method: string, body?: unknown) {
    try {
      await call(path, method, body)
      setProblem('')
      setEdited(undefined)
    } catch (error) {
      setProblem((error as Error).message)
    }
    notices.reload()
  }

  return (
    <Page
      title="Notices"
      intro="Short messages to your customers, such as new opening hours. The next answer already uses them. A notice never allows a freeze."
    >
      {problem && <p className="alert" role="alert">{problem}</p>}
      <Loaded data={notices.data} error={notices.error}>
        {(all) => (
          <section>
            {edited === 'new' ? (
              <NoticeForm onSave={(body) => change('/bank/notices', 'POST', body)} onCancel={() => setEdited(undefined)} />
            ) : (
              <button type="button" onClick={() => setEdited('new')}>Add a notice</button>
            )}
            {all.length === 0 && edited !== 'new' && <Empty>You have no notices. Answers use only the bank documents.</Empty>}
            {all.map((item) =>
              edited === item.id ? (
                <NoticeForm
                  key={item.id}
                  start={item}
                  onSave={(body) => change(`/bank/notices/${item.id}`, 'PUT', body)}
                  onCancel={() => setEdited(undefined)}
                />
              ) : (
                <article key={item.id} className="notice">
                  <h2>{item.title}</h2>
                  <p>{item.text}</p>
                  <footer>
                    <span>{item.written_by}, {dateTime(item.written_at)}</span>
                    <button type="button" className="plain" onClick={() => setEdited(item.id)}>Replace</button>
                    <ConfirmButton
                      label="Remove"
                      question="Stop using this notice?"
                      onConfirm={() => change(`/bank/notices/${item.id}`, 'DELETE')}
                    />
                  </footer>
                </article>
              ),
            )}
          </section>
        )}
      </Loaded>
      <section>
        <h2>Latest answers to your customers</h2>
        <Loaded data={answers.data} error={answers.error}>
          {(all) =>
            all.length === 0 ? (
              <Empty>No customer has asked an ordinary question yet.</Empty>
            ) : (
              all.map((item) => (
                <div key={item.id} className="talk">
                  <blockquote><p>{item.question}</p></blockquote>
                  <blockquote className="ours">
                    <p>{item.answer}</p>
                    <footer>Run {item.run_id}, answered {dateTime(item.sent_at)}</footer>
                  </blockquote>
                </div>
              ))
            )
          }
        </Loaded>
      </section>
    </Page>
  )
}

function NoticeForm(props: {
  start?: Notice
  onSave: (body: { title: string; text: string }) => void
  onCancel: () => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    props.onSave({ title: String(form.get('title')), text: String(form.get('text')) })
  }
  return (
    <form className="notice" onSubmit={submit}>
      <label>
        Title
        <input name="title" defaultValue={props.start?.title} minLength={3} maxLength={120} required autoFocus />
      </label>
      <label>
        Message
        <textarea name="text" defaultValue={props.start?.text} minLength={3} maxLength={1000} rows={3} required />
      </label>
      <div className="buttons">
        <button>Save notice</button>
        <button type="button" className="plain" onClick={props.onCancel}>Cancel</button>
      </div>
    </form>
  )
}

interface BankDocument {
  id: string
  issuer: string
  title: string
  effective: string
  replaces: string | null
  standing: string
  summary: string
  about_freezes: boolean
  text: string
  has_file: boolean
}

const STANDING: Record<string, string> = {
  IN_FORCE: 'In force',
  NOT_YET: 'Not yet in force',
  REPLACED: 'Replaced',
  NO_AUTHORITY: 'Not a bank rule',
}

export function Documents() {
  const { data, error } = useData<BankDocument[]>('/bank/documents', 600)
  const [isOnlyFreezes, setOnlyFreezes] = useState(false)
  return (
    <Page title="Documents" intro="The documents our decisions follow: your bank's own and those of the city. You can read them here, but not change them.">
      <Loaded data={data} error={error}>
        {(all) => (
          <>
            <dl className="figures">
              <Figure label="Documents" value={all.length} />
              <Figure label="About freezes" value={all.filter((item) => item.about_freezes).length} />
            </dl>
            <label className="check">
              <input type="checkbox" checked={isOnlyFreezes} onChange={(event) => setOnlyFreezes(event.target.checked)} />
              Only documents about freezes
            </label>
            {all
              .filter((item) => item.about_freezes || !isOnlyFreezes)
              .map((item) => (
                <details key={item.id} className="document">
                  <summary>
                    <b>{item.id}</b> {item.title}
                    <small>
                      {STANDING[item.standing]}, from {date(item.effective)}
                      {item.replaces && `, replaces ${item.replaces}`}
                    </small>
                  </summary>
                  <p className="muted">{item.summary}</p>
                  {item.has_file && (
                    <p><a href={`/api/bank/documents/${item.id}/file`} target="_blank" rel="noreferrer">Open the PDF</a></p>
                  )}
                  {item.text && <pre>{item.text}</pre>}
                </details>
              ))}
          </>
        )}
      </Loaded>
    </Page>
  )
}
