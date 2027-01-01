import { Link, useParams } from 'react-router-dom'
import { useData } from '../api'
import { BANKS, bankOf, dateTime, dollars, taka, time, words } from '../format'
import { Empty, Figure, Loaded, Page, Table, Tag } from '../parts'
import type { Account, CaseDetail, SharedAccount, Step } from '../types'

export function Case({ source }: { source: '/bank' | '/admin' }) {
  const { id } = useParams()
  const { data, error } = useData<CaseDetail>(`${source}/cases/${id}`, 3)
  return (
    <Page title={data ? `Case ${data.case_id}` : 'Case'}>
      <p className="back">
        <Link to="/cases">All cases</Link>
      </p>
      <Loaded data={data} error={error}>
        {(item) => <Body item={item} />}
      </Loaded>
    </Page>
  )
}

function Body({ item }: { item: CaseDetail }) {
  const own = item.accounts.filter((account) => account.is_own)
  return (
    <>
      <dl className="figures">
        <Figure label={words(item.kind)} value={<Tag code={item.outcome ?? item.status} />} note={`Run ${item.run_id}`} />
        <Figure
          label="Opened"
          value={time(item.opened_at)}
          note={item.closed_at ? `Closed ${time(item.closed_at)}` : dateTime(item.opened_at)}
        />
        {item.amount !== null && <Figure label="Stolen" value={taka(item.amount)} />}
        {item.freezes.length > 0 && <Figure label="Frozen now" value={taka(item.frozen)} />}
        <Figure label="LLM cost" value={dollars(item.cost_usd)} />
      </dl>

      {item.urgent.length > 0 && (
        <section className="callout urgent" aria-label="Urgent">
          <h2>Urgent</h2>
          <ul>{item.urgent.map((text) => <li key={text}>{text}</li>)}</ul>
        </section>
      )}
      {item.unsure_about.length > 0 && (
        <section className="callout unsure" aria-label="What the system was unsure about">
          <h2>The system was not sure</h2>
          <ul>{item.unsure_about.map((text) => <li key={text}>{text}</li>)}</ul>
        </section>
      )}

      <div className="case">
        <section className="steps">
          <h2>Step by step</h2>
          <ol className="timeline">
            {item.steps.map((step) => (
              <TimelineStep key={step.id} step={step} />
            ))}
          </ol>
        </section>

        <div className="facts">
          <Conversation item={item} />
          {item.money_path.length > 0 && (
            <section>
              <h2>Where the money went</h2>
              <Table head={['Time', 'From', 'To', '#Stolen part']}>
                {item.money_path.map((move) => (
                  <tr key={move.ref}>
                    <td>{time(move.at)}</td>
                    <td><Place id={move.from_account} /></td>
                    <td><Place id={move.to_account} /></td>
                    <td className="number">
                      {taka(move.stolen)}
                      {move.stolen !== move.amount && <small>of {taka(move.amount)}</small>}
                    </td>
                  </tr>
                ))}
              </Table>
            </section>
          )}
          {item.links.length > 0 && (
            <section>
              <h2>Linked cases</h2>
              {item.links.map((link) => <Shared key={link.account_id} link={link} />)}
            </section>
          )}
          {item.freezes.length > 0 && (
            <section>
              <h2>Freezes</h2>
              <Table head={['Account', '#Amount', 'State', 'Allowed by']}>
                {item.freezes.map((freeze) => (
                  <tr key={freeze.freeze_id}>
                    <td>
                      {freeze.account_id}
                      <small>{freeze.freeze_id}, {BANKS[freeze.bank]}</small>
                    </td>
                    <td className="number">{taka(freeze.amount)}</td>
                    <td>
                      <Tag code={freeze.status} />
                      <small>{freeze.ends_at ? `Temporary, until about ${time(freeze.ends_at)}` : words(freeze.kind)}</small>
                    </td>
                    <td>{freeze.basis}</td>
                  </tr>
                ))}
              </Table>
            </section>
          )}
          {own.length > 0 && (
            <section>
              <h2>Why these accounts</h2>
              {own.map((account) => <Judged key={account.account_id} account={account} />)}
            </section>
          )}
          {item.report && (
            <section>
              <h2>Report to the bank</h2>
              <pre>{item.report}</pre>
            </section>
          )}
          <p className="note">{item.note}</p>
        </div>
      </div>
    </>
  )
}

function Shared({ link }: { link: SharedAccount }) {
  const victims = link.cases.length + link.elsewhere
  return (
    <div className="shared">
      <p>
        <strong>{link.account_id}</strong> at {BANKS[link.bank]} also received the stolen money of{' '}
        {victims === 1 ? 'another victim' : `${victims} other victims`}.
      </p>
      <ul>
        {link.cases.map((other) => (
          <li key={other.id}>
            <Link to={`/cases/${other.id}`}>Case {other.case_id}</Link>
            {other.customer && `, ${other.customer}`}, {taka(other.stolen)}
          </li>
        ))}
        {link.elsewhere > 0 && (
          <li className="muted">{link.elsewhere === 1 ? 'One case' : `${link.elsewhere} cases`} that only another bank may see</li>
        )}
      </ul>
    </div>
  )
}

function Conversation({ item }: { item: CaseDetail }) {
  return (
    <section>
      <h2>Messages</h2>
      {item.messages.length === 0 && <Empty>The customer wrote through another bank.</Empty>}
      {item.messages.map((message) => (
        <div key={message.id} className="talk">
          <blockquote>
            <p>{message.text}</p>
            <footer>
              {message.customer ?? message.id}, {BANKS[message.bank]}, {time(message.at)}
            </footer>
          </blockquote>
          {message.warnings.map((text) => <p key={text} className="warning">{text}</p>)}
          {item.letters
            .filter((letter) => letter.to === message.id)
            .map((letter) => (
              <blockquote key={letter.topic} className="ours">
                <p>{letter.text}</p>
                <footer>{words(letter.topic)}</footer>
              </blockquote>
            ))}
        </div>
      ))}
      {item.hidden_messages > 0 && (
        <p className="note">Somebody else reported this too, through another bank. That bank sees the message.</p>
      )}
    </section>
  )
}

function Place({ id }: { id: string }) {
  return id === 'CASH' ? <>Taken out as cash</> : <>{id}<small>{bankOf(id)}</small></>
}

const ADVICE: Record<string, string> = {
  FREEZE: 'Freeze the stolen part',
  WATCH: 'Part of the theft, but the money has moved on',
  ASK: 'Not clear, find out more',
  LEAVE: 'Leave it alone',
}

function Judged({ account }: { account: Account }) {
  return (
    <article className="judged">
      <h3>
        {account.account_id} <span>{ADVICE[account.advice] ?? account.advice}</span>
      </h3>
      <p className="muted">
        Score {account.score}, {account.confidence?.toLowerCase()} confidence. Received {taka(account.stolen_received)} of the
        stolen money, {taka(account.stolen_left)} still there.
      </p>
      <ul className="reasons">
        {[...(account.reasons_for ?? []), ...(account.reasons_against ?? [])].map((reason) => (
          <li key={reason.text}>
            <b className={reason.points > 0 ? 'for' : 'against'}>{reason.points > 0 ? `+${reason.points}` : reason.points}</b>
            <span>
              {reason.text}
              {reason.evidence.length > 0 && <small>{reason.evidence.slice(0, 6).join(', ')}</small>}
            </span>
          </li>
        ))}
      </ul>
    </article>
  )
}

function TimelineStep({ step }: { step: Step }) {
  const sources = [...step.documents, ...(step.evidence ?? [])]
  return (
    <li className={`step ${step.kind.toLowerCase()}${step.is_problem ? ' problem' : ''}`}>
      <time>{time(step.at)}</time>
      <div>
        <p>{step.text}</p>
        {step.why && <p className="muted">{step.why}</p>}
        {step.quote && <q>{step.quote}</q>}
        {step.files?.map((name) => <small key={name}>File: {name}</small>)}
        {step.accounts && step.accounts.length > 0 && (
          <ul className="decided">
            {step.accounts.map((account) => (
              <li key={account.account_id}>
                <b>{account.account_id}</b> {ADVICE[account.advice] ?? account.advice}
                {account.is_own && ` (score ${account.score}, ${account.confidence?.toLowerCase()} confidence)`}
              </li>
            ))}
          </ul>
        )}
        {step.disagrees?.map((text) => <p key={text} className="warning">{text}</p>)}
        {sources.length > 0 && <small>Based on {sources.join(', ')}</small>}
      </div>
    </li>
  )
}
