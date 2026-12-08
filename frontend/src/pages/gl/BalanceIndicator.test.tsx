import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { BalanceIndicator } from './BalanceIndicator';
import { computeTotals } from './balance';

describe('computeTotals', () => {
  it('sums debits and credits without float drift', () => {
    const t = computeTotals([
      { entered_dr: 0.1, entered_cr: null },
      { entered_dr: 0.2, entered_cr: null },
      { entered_dr: null, entered_cr: 0.3 },
    ]);
    expect(t).toEqual({ dr: 0.3, cr: 0.3, difference: 0, balanced: true });
  });

  it('is not balanced when empty or different', () => {
    expect(computeTotals([]).balanced).toBe(false);
    expect(computeTotals([{ entered_dr: 100, entered_cr: null }, { entered_dr: null, entered_cr: 50 }])).toMatchObject({ difference: 50, balanced: false });
  });
});

describe('BalanceIndicator', () => {
  it('shows Balanced with two-decimal totals', () => {
    render(<BalanceIndicator currency="USD" lines={[{ entered_dr: 1250.5, entered_cr: null }, { entered_dr: null, entered_cr: 1250.5 }]} />);
    expect(screen.getByRole('status')).toHaveTextContent('Balanced');
    expect(screen.getAllByText('1,250.50')).toHaveLength(2);
  });

  it('shows the out-of-balance amount', () => {
    render(<BalanceIndicator lines={[{ entered_dr: 100, entered_cr: null }, { entered_dr: null, entered_cr: 40.25 }]} />);
    expect(screen.getByRole('status')).toHaveTextContent('Out of balance by 59.75');
  });

  it('prompts when no amounts are entered', () => {
    render(<BalanceIndicator lines={[{ entered_dr: null, entered_cr: null }]} />);
    expect(screen.getByRole('status')).toHaveTextContent('No amounts entered');
  });
});
