import { useState } from 'react';
import type { TablePaginationConfig } from 'antd';

/** Table pagination state mapped to the API's limit/offset. */
export function usePaging(pageSize = 50) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(pageSize);
  const params = { limit: size, offset: (page - 1) * size };
  const table = (total: number | undefined): TablePaginationConfig => ({
    current: page,
    pageSize: size,
    total: total ?? 0,
    showSizeChanger: true,
    showTotal: (t) => `${t} records`,
    onChange: (p, s) => {
      setPage(s !== size ? 1 : p);
      setSize(s);
    },
  });
  return { params, table, reset: () => setPage(1) };
}
