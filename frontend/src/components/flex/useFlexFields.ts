import { useCallback } from 'react';
import { useQuery } from '@tanstack/react-query';
import { flexApi, itemsOf } from '../../api/flex';
import type { FlexField } from '../../api/flex';
import type { Attributes } from '../../api/types';
import { activeFields, validateFlexValues } from './flexValidation';
import type { FlexErrors } from './flexValidation';

export const flexFieldsKey = (entityCode: string, contextCode?: string | null) =>
  ['flex', 'fields', entityCode, contextCode ?? ''] as const;

/** Definitions for an entity (GLOBAL + context), cached and shared by every form. */
export function useFlexFields(entityCode: string, contextCode?: string | null) {
  const q = useQuery({
    queryKey: flexFieldsKey(entityCode, contextCode),
    queryFn: () => flexApi.fields(entityCode, contextCode),
    select: (d): FlexField[] => activeFields(itemsOf(d)),
    staleTime: 5 * 60_000,
  });
  const fields = q.data;
  const validate = useCallback(
    (values: Attributes | undefined): FlexErrors => validateFlexValues(fields ?? [], values),
    [fields],
  );
  return { ...q, fields: fields ?? [], validate };
}
