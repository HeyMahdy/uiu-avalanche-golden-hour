import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useData } from '../api'
import { dateTime, dollars, taka, words } from '../format'
import { Empty, Loaded, Page, Table, Tag } from '../parts'
import type { CaseLine } from '../types'

const FILTERS: [string, (item: CaseLine) => boolean][] = [
  ['All', () => true],
  ['Open', (item) => item.status === 'OPEN'],
  ['Urgent', (item) => item.urgent.length > 0],
  ['Unsure', (item) => item.unsure],
  ['Linked', (item) => item.linked.length > 0],
]

const SHARE: Record<string, string> = {
  CUSTOMER_BANK: 'Your customer',
  RECEIVING_BANK: 'Your account received money',
  WRITER_BANK: 'Your customer wrote for somebody else',
}

/** The cases of one bank, or of all banks for the admin. */
export function Cases({ source }: { source: '/bank' | '/admin' }) {
  const { data, error } = useData<CaseLine[]>(`${source}/cases`)
  const [filter, setFilter] = useState('All')
  const [run, setRun] = useState('')
  const isBank = source === '/bank'
  return (
    <Page title="Cases" intro={isBank ? 'Every case that concerns your bank, newest first.' : 'All cases, newest first.'}>
      <Loaded data={data} error={error}>
        {(all) => {
          const inRun = all.filter((item) => !run || item.run_id === run)
          const shown = inRun.filter(FILTERS.find(([name]) => name === filter)![1])
          return (
            <>
              <div className="toolbar">
                <div className="segments" role="group" aria-label="Which cases">
                  {FILTERS.map(([name, fits]) => (
                    <button key={name} type="button" aria-pressed={name === filter} onClick={() => setFilter(name)}>
                      {name} <span>{inRun.filter(fits).length}</span>
                    </button>
                  ))}
                </div>
                <label className="inline">
                  Run
                  <select value={run} onChange={(event) => setRun(event.target.value)}>
                    <option value="">All runs</option>
                    {[...new Set(all.map((item) => item.run_id))].map((id) => (
                      <option key={id}>{id}</option>
                    ))}
                  </select>
                </label>
              </div>
              {shown.length === 0 ? (
                <Empty>{all.length ? 'No case fits this filter.' : 'No cases yet. They appear here as soon as a customer writes.'}</Empty>
              ) : (
                <Table head={['Case', 'What', 'State', '#Stolen', '#Frozen now', 'Look at', '#LLM cost']}>
                  {shown.map((item) => (
                    <Row key={item.id} item={item} isBank={isBank} link={`/cases/${item.id}`} />
                  ))}
                </Table>
              )}
            </>
          )
        }}
      </Loaded>
    </Page>
  )
}

function Row({ item, isBank, link }: { item: CaseLine; isBank: boolean; link: string }) {
  return (
    <tr className={item.urgent.length ? 'is-urgent' : undefined}>
      <td>
        <Link to={link}>
          {item.run_id} / {item.case_id}
        </Link>
        <small>{dateTime(item.opened_at)}</small>
      </td>
      <td className="wide">
        {item.about ?? words(item.kind)}
        <small>{isBank ? [item.customer, SHARE[item.role]].filter(Boolean).join(', ') : words(item.kind)}</small>
      </td>
      <td>
        <Tag code={item.outcome ?? item.status} />
      </td>
      <td className="number">{item.amount === null ? '' : taka(item.amount)}</td>
      <td className="number cold-text">{item.frozen ? taka(item.frozen) : ''}</td>
      <td>
        {item.urgent.length > 0 && <Tag code="LAPSED">Urgent</Tag>} {item.unsure && <Tag code="PENDING">Unsure</Tag>}{' '}
        {item.linked.length > 0 && <Tag code="LINKED">Linked</Tag>}
      </td>
      <td className="number">{dollars(item.cost_usd)}</td>
    </tr>
  )
}
