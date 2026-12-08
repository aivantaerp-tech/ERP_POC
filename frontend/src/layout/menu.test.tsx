import { describe, expect, it } from 'vitest';
import { MENU, filterMenu } from './menu';
import type { MenuNode } from './menu';

const keys = (ns: MenuNode[]): string[] => ns.flatMap((n) => [n.key, ...(n.children ? keys(n.children) : [])]);

describe('filterMenu', () => {
  it('hides entries and empty groups the user cannot use', () => {
    const privs = ['gl.journal.view'];
    const out = keys(filterMenu(MENU, (codes) => codes.some((c) => privs.includes(c))));
    expect(out).toContain('/gl/journals');
    expect(out).toContain('/gl/trial-balance');
    expect(out).not.toContain('/gl/periods');
    expect(out).not.toContain('admin');
    expect(out).not.toContain('/admin/users');
    expect(out).toContain('/notifications');
  });
});
