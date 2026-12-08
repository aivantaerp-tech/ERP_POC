-- Reference data shipped with the product (not tenant data)
INSERT INTO fnd.currency (code, name, precision) VALUES
 ('USD','US Dollar',2),('EUR','Euro',2),('EGP','Egyptian Pound',2),('SAR','Saudi Riyal',2),('AED','UAE Dirham',2),('GBP','Pound Sterling',2)
ON CONFLICT DO NOTHING;
INSERT INTO gl.journal_source VALUES ('MANUAL','Manual'),('IMPORT','Spreadsheet import'),('AP','Payables'),('AR','Receivables'),('FA','Assets'),('CM','Cash Management') ON CONFLICT DO NOTHING;
INSERT INTO gl.journal_category VALUES ('ADJUSTMENT','Adjustment'),('ACCRUAL','Accrual'),('RECLASS','Reclassification'),('PAYROLL','Payroll'),('OPENING','Opening balance') ON CONFLICT DO NOTHING;
INSERT INTO fnd.flex_entity (entity_code, table_name, context_column, description) VALUES
 ('fnd.organization','fnd.organization','org_type','Organizations'),
 ('gl.journal_header','gl.journal_header','category_code','GL journal header'),
 ('gl.journal_line','gl.journal_line',NULL,'GL journal line'),
 ('gl.ledger','gl.ledger',NULL,'Ledger')
ON CONFLICT DO NOTHING;
INSERT INTO sec.privilege (code, module, description) VALUES
 ('admin.user.manage','ADMIN','Create, lock and edit users'),
 ('admin.role.manage','ADMIN','Create roles and assign privileges'),
 ('admin.audit.view','ADMIN','View audit log'),
 ('fnd.flex.manage','FND','Define extra fields (DFF) and segments (KFF)'),
 ('fnd.org.manage','FND','Manage organization structure'),
 ('fnd.lookup.manage','FND','Manage lookups'),
 ('wf.definition.manage','WF','Design workflows'),
 ('wf.task.act','WF','Approve or reject workflow tasks'),
 ('ntf.manage','NTF','Configure channels, templates and alert rules'),
 ('api.client.manage','API','Manage API clients, keys and webhooks'),
 ('imp.run','IMP','Upload spreadsheets'),
 ('gl.coa.manage','GL','Maintain chart of accounts values and combinations'),
 ('gl.ledger.manage','GL','Maintain ledgers, calendars and periods'),
 ('gl.period.manage','GL','Open and close periods'),
 ('gl.journal.view','GL','View journals and balances'),
 ('gl.journal.create','GL','Create and edit journals'),
 ('gl.journal.post','GL','Post approved journals'),
 ('gl.all_ledgers','GL','Access all ledgers regardless of data access')
ON CONFLICT DO NOTHING;
INSERT INTO imp.template (code, target_entity, columns, privilege_code) VALUES
 ('GL_ACCOUNT_VALUES','fnd.kff_segment_value','[{"name":"segment_code","type":"TEXT","required":true},{"name":"value","type":"TEXT","required":true},{"name":"description","type":"TEXT","required":true},{"name":"parent_value","type":"TEXT"},{"name":"account_type","type":"TEXT"},{"name":"allow_posting","type":"BOOLEAN"}]','gl.coa.manage'),
 ('GL_JOURNALS','gl.journal_header','[{"name":"journal_ref","type":"TEXT","required":true},{"name":"ledger_code","type":"TEXT","required":true},{"name":"accounting_date","type":"DATE","required":true},{"name":"category_code","type":"TEXT","required":true},{"name":"currency_code","type":"TEXT","required":true},{"name":"account","type":"TEXT","required":true},{"name":"debit","type":"NUMBER"},{"name":"credit","type":"NUMBER"},{"name":"line_description","type":"TEXT"}]','gl.journal.create')
ON CONFLICT DO NOTHING;
