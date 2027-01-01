export type Access = 'PENDING' | 'APPROVED' | 'SUSPENDED'

export interface Me {
  name: string
  role: 'ADMIN' | 'OFFICER'
  bank: { id: string; name: string; access: Access } | null
}

export interface CaseLine {
  id: number
  case_id: string
  run_id: string
  run_is_live: boolean
  kind: string
  status: string
  outcome: string | null
  opened_at: string
  closed_at: string | null
  role: string
  about: string | null
  customer: string | null
  verdict: string | null
  amount: number | null
  frozen: number
  banks: string[]
  urgent: string[]
  unsure: boolean
  linked: string[]
  cost_usd: string | null
}

export interface Reason {
  text: string
  points: number
  evidence: string[]
}

export interface Account {
  account_id: string
  bank: string
  advice: string
  stolen_received: number
  stolen_left: number
  is_own: boolean
  score?: number
  confidence?: string
  evidence?: string[]
  unknown?: string[]
  reasons_for?: Reason[]
  reasons_against?: Reason[]
}

export interface Step {
  id: number
  at: string
  kind: string
  text: string
  why?: string | null
  quote?: string | null
  files?: string[]
  documents: string[]
  evidence?: string[]
  is_problem?: boolean
  accounts?: Account[]
  agrees?: string[]
  disagrees?: string[]
}

export interface FreezeLine {
  freeze_id: string
  account_id: string
  bank: string
  amount: number
  kind: string
  basis: string
  status: string
  evidence: string[]
  started_at: string
  ends_at: string | null
}

/** An account that got stolen money from this case and from others. */
export interface SharedAccount {
  account_id: string
  bank: string
  stolen: number
  cases: { id: number; case_id: string; customer: string | null; stolen: number }[]
  elsewhere: number
}

export interface CaseDetail extends CaseLine {
  links: SharedAccount[]
  note: string
  messages: {
    id: string
    at: string
    bank: string
    customer: string | null
    text: string
    warnings: string[]
  }[]
  hidden_messages: number
  letters: { to: string; topic: string; text: string }[]
  money_path: { ref: string; at: string; from_account: string; to_account: string; amount: number; stolen: number }[]
  accounts: Account[]
  freezes: FreezeLine[]
  unsure_about: string[]
  steps: Step[]
  report: string | null
}
