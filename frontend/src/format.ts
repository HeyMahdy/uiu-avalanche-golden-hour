const CITY = 'Asia/Dhaka' // every record is in city time
const clock = new Intl.DateTimeFormat('en-GB', { timeZone: CITY, hour: '2-digit', minute: '2-digit' })
const day = new Intl.DateTimeFormat('en-GB', { timeZone: CITY, day: 'numeric', month: 'short', year: 'numeric' })

export const time = (at: string) => clock.format(new Date(at))
export const date = (at: string) => day.format(new Date(at))
export const dateTime = (at: string) => `${date(at)}, ${time(at)}`
export const taka = (amount: number) => `${amount.toLocaleString('en-US')} Tk`

/** A case costs a fraction of a cent, so small sums need more digits. */
export function dollars(amount: string | number | null) {
  const value = Number(amount ?? 0)
  return `$${value.toFixed(value !== 0 && value < 0.1 ? 4 : 2)}`
}

export const BANKS: Record<string, string> = {
  BCB: 'Byte City Bank',
  DOEL: 'Doel Wallet',
  NEON: 'Neon Bank',
  OHB: 'Old Harbour Bank',
  SKY: 'Skyline Bank',
}
const PREFIXES: Record<string, string> = { BC: 'BCB', DW: 'DOEL', NB: 'NEON', OH: 'OHB', SK: 'SKY' }
export const bankOf = (account: string) => BANKS[PREFIXES[account.slice(0, 2)]] ?? 'Cash'

const WORDS: Record<string, string> = {
  THEFT: 'Theft report',
  FROZEN_MONEY: 'Wants frozen money back',
  REFUSED: 'Request we must not act on',
  DUPLICATE: 'Already covered',
  RECOVERED: 'Saved',
  PARTIAL: 'Partly saved',
  LOST: 'Lost',
  REJECTED: 'Rejected',
  RELEASED: 'Freeze released',
  RELEASE_REFUSED: 'Freeze kept',
  CUT_OFF: 'Cut off',
  UNDER_REVIEW: 'Needs confirming',
  NOT_CONFIRMED: 'Never confirmed',
  HOLDING: 'First reply',
  RECEIVED: 'First reply',
  CLOSING: 'Final letter',
  NOT_CONNECTED: 'Not connected',
  QUESTION_CHOICE: 'Choosing documents for a question',
  QUESTION_ANSWER: 'Answering questions',
  MESSAGE_FACTS: 'Reading messages and files',
  LETTER: 'Writing letters',
  RULE_EXTRACTION: 'Reading the bank documents',
  RULE_CHANGE: 'Reading a rule change',
  MODEL_TRIAL: 'Trials while building',
}

export function words(code: string | null) {
  if (!code) return ''
  const plain = code.replaceAll('_', ' ').toLowerCase()
  return WORDS[code] ?? plain.charAt(0).toUpperCase() + plain.slice(1)
}
