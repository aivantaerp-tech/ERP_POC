import { http } from './client';
import type { Attributes, ISODate, ISODateTime, Page, PageParams, UUID } from './types';

export interface Ledger {
  id: UUID;
  code: string;
  name: string;
  ledger_type: 'PRIMARY' | 'SECONDARY' | 'REPORTING';
  coa_structure_id: UUID;
  calendar_id: UUID;
  currency_code: string;
}

export type PeriodStatus = 'NEVER_OPENED' | 'FUTURE' | 'OPEN' | 'CLOSED' | 'PERMANENTLY_CLOSED';

export interface LedgerPeriod {
  period_id: UUID;
  /** Some backends return `id` instead of `period_id`. */
  id?: UUID;
  name: string;
  fiscal_year: number;
  period_num: number;
  start_date: ISODate;
  end_date: ISODate;
  is_adjusting: boolean;
  status: PeriodStatus;
}

export type JournalStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED' | 'POSTED' | 'REVERSED';
export const JOURNAL_STATUSES: JournalStatus[] = ['DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'POSTED', 'REVERSED'];
export const JOURNAL_CATEGORIES = ['ADJUSTMENT', 'ACCRUAL', 'RECLASS', 'PAYROLL', 'OPENING'] as const;
export const CURRENCIES = ['USD', 'EUR', 'EGP', 'SAR', 'AED', 'GBP'] as const;

export interface JournalLine {
  id?: UUID;
  line_no?: number;
  ccid?: UUID;
  /** Concatenated account, e.g. `01-1000-4100`. */
  account: string;
  entered_dr: number | null;
  entered_cr: number | null;
  accounted_dr?: number | null;
  accounted_cr?: number | null;
  description: string | null;
  attributes: Attributes;
}

export interface Journal {
  id: UUID;
  ledger_id: UUID;
  period_id: UUID;
  period_name?: string;
  journal_no: string;
  name: string;
  description: string | null;
  source_code: string;
  category_code: string;
  accounting_date: ISODate;
  currency_code: string;
  exchange_rate: number;
  status: JournalStatus;
  total_dr: number;
  total_cr: number;
  reversal_of_id: UUID | null;
  wf_instance_id: UUID | null;
  posted_at: ISODateTime | null;
  attributes: Attributes;
  lines?: JournalLine[];
  row_version: number;
  created_at?: ISODateTime;
}

export interface JournalInput {
  ledger_id: UUID;
  name: string;
  description: string | null;
  category_code: string;
  accounting_date: ISODate;
  currency_code: string;
  exchange_rate: number;
  attributes: Attributes;
  lines: Array<Pick<JournalLine, 'account' | 'entered_dr' | 'entered_cr' | 'description' | 'attributes'>>;
  row_version?: number;
}

export interface JournalFilter extends PageParams {
  ledger_id?: UUID;
  period_id?: UUID;
  status?: JournalStatus;
}

export interface TrialBalanceRow {
  account: string;
  account_type: string | null;
  currency_code: string;
  begin_balance: number;
  period_dr: number;
  period_cr: number;
  end_balance: number;
}

export type TrialBalanceResponse = Page<TrialBalanceRow> | TrialBalanceRow[];

export const glApi = {
  ledgers: () => http.get<Page<Ledger>>('/gl/ledgers', { limit: 200 }),
  periods: (ledgerId: UUID) => http.get<Page<LedgerPeriod> | LedgerPeriod[]>(`/gl/ledgers/${ledgerId}/periods`, { limit: 500 }),
  openPeriod: (ledgerId: UUID, periodId: UUID) =>
    http.post<void>(`/gl/ledgers/${ledgerId}/periods/${periodId}/open`, undefined, { responseType: 'none' }),
  closePeriod: (ledgerId: UUID, periodId: UUID) =>
    http.post<void>(`/gl/ledgers/${ledgerId}/periods/${periodId}/close`, undefined, { responseType: 'none' }),

  journals: (f: JournalFilter) => http.get<Page<Journal>>('/gl/journals', { ...f }),
  journal: (id: UUID) => http.get<Journal>(`/gl/journals/${id}`),
  createJournal: (body: JournalInput) => http.post<Journal>('/gl/journals', body),
  /** PATCH does not accept ledger_id (a journal cannot move ledgers); row_version is required. */
  updateJournal: (id: UUID, body: JournalInput) => {
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    const { ledger_id, ...patch } = body;
    return http.patch<Journal>(`/gl/journals/${id}`, patch);
  },
  submit: (id: UUID) => http.post<Journal>(`/gl/journals/${id}/submit`),
  post: (id: UUID) => http.post<Journal>(`/gl/journals/${id}/post`),
  reverse: (id: UUID, accounting_date: ISODate) => http.post<Journal>(`/gl/journals/${id}/reverse`, { accounting_date }),
  qr: (id: UUID) => http.blob(`/gl/journals/${id}/qr`),

  trialBalance: (ledger_id: UUID, period_id: UUID) =>
    http.get<TrialBalanceResponse>('/gl/trial-balance', { ledger_id, period_id }),
  trialBalanceFile: (ledger_id: UUID, period_id: UUID, format: 'csv' | 'xlsx' | 'pdf') =>
    http.blob('/gl/trial-balance', { ledger_id, period_id, format }),
};

export function periodIdOf(p: LedgerPeriod): UUID {
  return p.period_id ?? p.id ?? '';
}
