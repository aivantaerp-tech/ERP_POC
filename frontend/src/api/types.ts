/** Shared API types (field names follow db/migrations and docs/api-contract.md). */
export type UUID = string;
/** ISO date `YYYY-MM-DD`. */
export type ISODate = string;
/** ISO timestamp. */
export type ISODateTime = string;

export interface Page<T> {
  items: T[];
  total: number;
}

export interface PageParams {
  limit?: number;
  offset?: number;
}

/** DFF values; keys are field_code. */
export type FlexValue = string | number | boolean | null;
export type Attributes = Record<string, FlexValue>;
