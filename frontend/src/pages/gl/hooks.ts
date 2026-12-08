import { useQuery } from '@tanstack/react-query';
import { flexApi, itemsOf } from '../../api/flex';
import { glApi } from '../../api/gl';
import type { LedgerPeriod } from '../../api/gl';

export function useLedgers() {
  return useQuery({ queryKey: ['gl', 'ledgers'], queryFn: glApi.ledgers, staleTime: 5 * 60_000 });
}

export function usePeriods(ledgerId: string | undefined) {
  return useQuery({
    queryKey: ['gl', 'periods', ledgerId],
    queryFn: () => glApi.periods(ledgerId ?? ''),
    select: (d): LedgerPeriod[] => itemsOf(d).slice().sort((a, b) => a.start_date.localeCompare(b.start_date)),
    enabled: !!ledgerId,
  });
}

/** Chart-of-accounts structure (with segments) of a ledger. */
export function useCoaStructure(structureId: string | undefined) {
  return useQuery({
    queryKey: ['kff', 'structures'],
    queryFn: () => flexApi.structures(),
    select: (d) => d.items.find((s) => s.id === structureId) ?? null,
    enabled: !!structureId,
    staleTime: 5 * 60_000,
  });
}
