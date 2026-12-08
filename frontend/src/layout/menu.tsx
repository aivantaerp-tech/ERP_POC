import type { ReactNode } from 'react';
import {
  ApartmentOutlined,
  ApiOutlined,
  AuditOutlined,
  BellOutlined,
  BookOutlined,
  CalendarOutlined,
  CheckSquareOutlined,
  ClusterOutlined,
  DashboardOutlined,
  FileExcelOutlined,
  FormOutlined,
  KeyOutlined,
  SafetyOutlined,
  TableOutlined,
  TeamOutlined,
} from '@ant-design/icons';
import { P } from '../auth/privileges';

export interface MenuNode {
  key: string;
  label: string;
  icon?: ReactNode;
  /** Shown when the user holds any of these. Omit = any authenticated user. */
  privileges?: string[];
  children?: MenuNode[];
}

export const MENU: MenuNode[] = [
  { key: '/', label: 'Home', icon: <DashboardOutlined /> },
  {
    key: 'gl',
    label: 'General Ledger',
    icon: <BookOutlined />,
    children: [
      { key: '/gl/journals', label: 'Journals', icon: <FormOutlined />, privileges: [P.JOURNAL_VIEW, P.JOURNAL_CREATE] },
      { key: '/gl/trial-balance', label: 'Trial balance', icon: <TableOutlined />, privileges: [P.JOURNAL_VIEW] },
      { key: '/gl/periods', label: 'Periods', icon: <CalendarOutlined />, privileges: [P.PERIOD_MANAGE] },
    ],
  },
  { key: '/workflow/inbox', label: 'Approvals', icon: <CheckSquareOutlined />, privileges: [P.WF_TASK_ACT] },
  { key: '/imports', label: 'Imports', icon: <FileExcelOutlined />, privileges: [P.IMP_RUN] },
  { key: '/notifications', label: 'Notifications', icon: <BellOutlined /> },
  {
    key: 'setup',
    label: 'Setup',
    icon: <ClusterOutlined />,
    children: [
      { key: '/setup/orgs', label: 'Organizations', icon: <ApartmentOutlined />, privileges: [P.ORG_MANAGE] },
      { key: '/flex/dff', label: 'Descriptive flexfields', icon: <FormOutlined />, privileges: [P.FLEX_MANAGE] },
      { key: '/flex/kff', label: 'Key flexfields', icon: <KeyOutlined />, privileges: [P.FLEX_MANAGE, P.COA_MANAGE] },
    ],
  },
  {
    key: 'admin',
    label: 'Administration',
    icon: <SafetyOutlined />,
    children: [
      { key: '/admin/users', label: 'Users', icon: <TeamOutlined />, privileges: [P.USER_MANAGE] },
      { key: '/admin/roles', label: 'Roles', icon: <SafetyOutlined />, privileges: [P.ROLE_MANAGE] },
      { key: '/admin/audit', label: 'Audit log', icon: <AuditOutlined />, privileges: [P.AUDIT_VIEW] },
      { key: '/admin/api-hub', label: 'API hub', icon: <ApiOutlined />, privileges: [P.API_CLIENT_MANAGE] },
    ],
  },
];

/** Removes entries the user cannot use, and groups left empty. */
export function filterMenu(nodes: MenuNode[], can: (codes: string[]) => boolean): MenuNode[] {
  const out: MenuNode[] = [];
  for (const n of nodes) {
    if (n.privileges && !can(n.privileges)) continue;
    if (n.children) {
      const children = filterMenu(n.children, can);
      if (children.length === 0) continue;
      out.push({ ...n, children });
    } else {
      out.push(n);
    }
  }
  return out;
}
