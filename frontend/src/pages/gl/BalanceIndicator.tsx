import { Space, Statistic, Tag } from 'antd';
import { CheckCircleOutlined, WarningOutlined } from '@ant-design/icons';
import { formatMoney } from '../../utils/format';
import { computeTotals } from './balance';
import type { AmountLine } from './balance';

/** Running Dr / Cr totals with a balanced / out-of-balance indicator. */
export function BalanceIndicator({ lines, currency }: { lines: AmountLine[]; currency?: string }) {
  const t = computeTotals(lines);
  return (
    <Space size="large" wrap data-testid="balance-indicator">
      <Statistic title={`Total debit${currency ? ` (${currency})` : ''}`} value={formatMoney(t.dr)} />
      <Statistic title={`Total credit${currency ? ` (${currency})` : ''}`} value={formatMoney(t.cr)} />
      {t.balanced ? (
        <Tag icon={<CheckCircleOutlined />} color="success" role="status">
          Balanced
        </Tag>
      ) : (
        <Tag icon={<WarningOutlined />} color="error" role="status">
          {t.dr === 0 && t.cr === 0 ? 'No amounts entered' : `Out of balance by ${formatMoney(Math.abs(t.difference))}`}
        </Tag>
      )}
    </Space>
  );
}
