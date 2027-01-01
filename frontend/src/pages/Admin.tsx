import { useState } from 'react'
import { Link } from 'react-router-dom'
import { call, useData } from '../api'
import { BANKS, dateTime, dollars, taka, time, words } from '../format'
import { ConfirmButton, Empty, Figure, Loaded, Page, Table, Tag } from '../parts'
import type { Access, Step } from '../types'

interface AdminBank {
  id: string
  name: string
  access: Access | null
  signed_up_at: string | null
  officer: string | null
  email: string | null
  connection: string
  messages: number
  freezes: number
  frozen: number
}

export function Banks() {
  const { data, error, reload } = useData<AdminBank[]>('/admin/banks')
  const [problem, setProblem] = useState('')
  async function change(path: string, method: string, body?: unknown) {
    try {
      await call(path, method, body)
      setProblem('')
    } catch (failure) {
      setProblem((failure as Error).message)
    }
    reload()
  }
  const decide = (bank: AdminBank, access: Access) => change(`/admin/banks/${bank.id}`, 'PUT', { access })
  return (
    <Page title="Banks" intro="Suspending a bank closes only its portal. The service goes on handling its customers' cases.">
      {problem && <p className="alert" role="alert">{problem}</p>}
      <Loaded data={data} error={error}>
        {(banks) => (
          <Table head={['Bank', 'Portal', 'Newest run', '#Messages', '#Frozen there', 'Decide']}>
            {banks.map((bank) => (
              <tr key={bank.id}>
                <td>
                  <b>{bank.name}</b>
                  <small>{bank.officer ? `${bank.officer}, ${bank.email}` : bank.id}</small>
                </td>
                <td>
                  {bank.access ? <Tag code={bank.access} /> : <span className="muted">Not signed up</span>}
                  {bank.signed_up_at && <small>Since {dateTime(bank.signed_up_at)}</small>}
                </td>
                <td><Tag code={bank.connection} /></td>
                <td className="number">{bank.messages}</td>
                <td className="number">{taka(bank.frozen)}<small>{bank.freezes} freezes</small></td>
                <td>
                  <div className="buttons">
                    {bank.access === 'PENDING' && (
                      <>
                        <button type="button" onClick={() => decide(bank, 'APPROVED')}>Approve</button>
                        <ConfirmButton
                          label="Turn down"
                          question="Delete this sign-up?"
                          onConfirm={() => change(`/admin/banks/${bank.id}`, 'DELETE')}
                        />
                      </>
                    )}
                    {bank.access === 'APPROVED' && (
                      <button type="button" className="plain" onClick={() => decide(bank, 'SUSPENDED')}>Suspend</button>
                    )}
                    {bank.access === 'SUSPENDED' && (
                      <button type="button" onClick={() => decide(bank, 'APPROVED')}>Approve again</button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Loaded>
    </Page>
  )
}

interface ActivityData {
  runs: { id: number; run_id: string; server: string; status: string; started_at: string; cases: number }[]
  cases: number
  open: number
  cut_off: number
  frozen: number
  outcomes: Record<string, number>
  feed: (Step & { run_id: string; case: number; case_id: string })[]
}

export function Activity() {
  const { data, error } = useData<ActivityData>('/admin/activity', 3)
  return (
    <Page title="Activity" intro="What the service is doing at all banks.">
      <Loaded data={data} error={error}>
        {(now) => (
          <>
            <dl className="figures">
              <Figure label="Open cases" value={now.open} note={`of ${now.cases} in all runs`} />
              <Figure label="Frozen by us" value={taka(now.frozen)} note="in all runs" />
              {Object.entries(now.outcomes).map(([outcome, count]) => (
                <Figure key={outcome} label={words(outcome)} value={count} />
              ))}
            </dl>
            <div className="case">
              <section className="steps">
                <h2>Latest steps</h2>
                {now.feed.length === 0 && <Empty>Nothing has happened yet.</Empty>}
                <ol className="timeline">
                  {now.feed.map((step) => (
                    <li key={step.id} className={`step ${step.kind.toLowerCase()}${step.is_problem ? ' problem' : ''}`}>
                      <time>{time(step.at)}</time>
                      <div>
                        <p>{step.text}</p>
                        <small><Link to={`/cases/${step.case}`}>{step.run_id} / {step.case_id}</Link></small>
                      </div>
                    </li>
                  ))}
                </ol>
              </section>
              <section className="facts">
                <h2>Latest runs</h2>
                <Table head={['Run', 'State', '#Cases', 'Started']}>
                  {now.runs.map((run) => (
                    <tr key={run.id}>
                      <td>{run.run_id}</td>
                      <td><Tag code={run.status} /></td>
                      <td className="number">{run.cases}</td>
                      <td>{dateTime(run.started_at)}</td>
                    </tr>
                  ))}
                </Table>
              </section>
            </div>
          </>
        )}
      </Loaded>
    </Page>
  )
}

interface Failure {
  at: string | null
  run_id: string | null
  kind: string
  text: string
  is_solved: boolean
  bank?: string | null
  case?: number | null
  case_id?: string
}

export function Failures() {
  const { data, error } = useData<Failure[]>('/admin/failures')
  return (
    <Page title="Failures" intro="What went wrong, and whether the service got over it by itself.">
      <Loaded data={data} error={error}>
        {(all) =>
          all.length === 0 ? (
            <Empty>Nothing has failed.</Empty>
          ) : (
            <Table head={['When', 'Kind', 'What happened', 'Bank', 'Case', 'Now']}>
              {all.map((item, index) => (
                <tr key={index}>
                  <td>{item.at && dateTime(item.at)}</td>
                  <td>{words(item.kind)}</td>
                  <td className="wide">{item.text}</td>
                  <td>{item.bank && BANKS[item.bank]}</td>
                  <td>
                    {item.case ? <Link to={`/cases/${item.case}`}>{item.run_id} / {item.case_id}</Link> : item.run_id}
                  </td>
                  <td>{item.is_solved ? <Tag code="RECOVERED">Solved</Tag> : <Tag code="FAILED">Not solved</Tag>}</td>
                </tr>
              ))}
            </Table>
          )
        }
      </Loaded>
    </Page>
  )
}

interface Share {
  name: string
  calls: number
  cost_usd: string
  tokens: number
}

interface CostData {
  total_usd: string
  calls: number
  unpriced: number
  average_case_usd: string
  by_purpose: Share[]
  by_model: Share[]
  cases: { id: number; case_id: string; run_id: string; kind: string; opened_at: string; cost_usd: string }[]
}

export function Costs() {
  const { data, error } = useData<CostData>('/admin/costs', 10)
  return (
    <Page title="LLM cost" intro="Estimated from the tokens of every call and the price list of the model.">
      <Loaded data={data} error={error}>
        {(costs) => (
          <>
            <dl className="figures">
              <Figure label="Total" value={dollars(costs.total_usd)} note={`${costs.calls} calls`} />
              <Figure label="Average case" value={dollars(costs.average_case_usd)} note={`${costs.cases.length} cases`} />
              {costs.unpriced > 0 && <Figure label="Without a known price" value={costs.unpriced} />}
            </dl>
            <div className="halves">
              <Shares title="By purpose" items={costs.by_purpose} />
              <Shares title="By model" items={costs.by_model} isPlain />
            </div>
            <section>
              <h2>By case</h2>
              <Table head={['Case', 'What', 'Opened', '#Cost']}>
                {costs.cases.map((item) => (
                  <tr key={item.id}>
                    <td><Link to={`/cases/${item.id}`}>{item.run_id} / {item.case_id}</Link></td>
                    <td>{words(item.kind)}</td>
                    <td>{dateTime(item.opened_at)}</td>
                    <td className="number">{dollars(item.cost_usd)}</td>
                  </tr>
                ))}
              </Table>
            </section>
          </>
        )}
      </Loaded>
    </Page>
  )
}

function Shares({ title, items, isPlain }: { title: string; items: Share[]; isPlain?: boolean }) {
  return (
    <section>
      <h2>{title}</h2>
      <Table head={[title.replace('By ', '').replace(/^./, (letter) => letter.toUpperCase()), '#Calls', '#Tokens', '#Cost']}>
        {items.map((item) => (
          <tr key={item.name}>
            <td>{isPlain ? item.name : words(item.name)}</td>
            <td className="number">{item.calls}</td>
            <td className="number">{item.tokens.toLocaleString('en-US')}</td>
            <td className="number">{dollars(item.cost_usd)}</td>
          </tr>
        ))}
      </Table>
    </section>
  )
}
