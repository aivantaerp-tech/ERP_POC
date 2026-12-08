/** Privilege codes shipped in db/migrations/004_seed.sql. */
export const P = {
  USER_MANAGE: 'admin.user.manage',
  ROLE_MANAGE: 'admin.role.manage',
  AUDIT_VIEW: 'admin.audit.view',
  FLEX_MANAGE: 'fnd.flex.manage',
  ORG_MANAGE: 'fnd.org.manage',
  LOOKUP_MANAGE: 'fnd.lookup.manage',
  WF_DEFINITION_MANAGE: 'wf.definition.manage',
  WF_TASK_ACT: 'wf.task.act',
  NTF_MANAGE: 'ntf.manage',
  API_CLIENT_MANAGE: 'api.client.manage',
  IMP_RUN: 'imp.run',
  COA_MANAGE: 'gl.coa.manage',
  LEDGER_MANAGE: 'gl.ledger.manage',
  PERIOD_MANAGE: 'gl.period.manage',
  JOURNAL_VIEW: 'gl.journal.view',
  JOURNAL_CREATE: 'gl.journal.create',
  JOURNAL_POST: 'gl.journal.post',
} as const;

export type PrivilegeCode = (typeof P)[keyof typeof P] | (string & {});
