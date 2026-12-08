# ER diagrams (day-1 schema)

## Security and foundation
```mermaid
erDiagram
  TENANT ||--o{ ORGANIZATION : owns
  ORGANIZATION ||--o{ ORGANIZATION : "parent of"
  TENANT ||--o{ APP_USER : has
  APP_USER ||--o{ USER_ROLE : holds
  ROLE ||--o{ USER_ROLE : "granted via"
  ROLE ||--o{ ROLE_PRIVILEGE : has
  PRIVILEGE ||--o{ ROLE_PRIVILEGE : "included in"
  ROLE ||--o{ ROLE_INHERITANCE : inherits
  APP_USER ||--o{ DATA_ACCESS : "scoped by"
  APP_USER ||--o{ REFRESH_TOKEN : sessions
  FLEX_ENTITY ||--o{ FLEX_FIELD : "extended by"
  LOOKUP_TYPE ||--o{ LOOKUP_VALUE : contains
  LOOKUP_TYPE ||--o{ FLEX_FIELD : validates
  KFF_STRUCTURE ||--o{ KFF_SEGMENT : "made of"
  KFF_SEGMENT ||--o{ KFF_SEGMENT_VALUE : allows
  KFF_STRUCTURE ||--o{ KFF_CROSS_VALIDATION_RULE : "checked by"
  KFF_STRUCTURE ||--o{ CODE_COMBINATION : produces
```

## Workflow, notifications, integration, import
```mermaid
erDiagram
  WF_DEFINITION ||--o{ WF_DEFINITION_VERSION : versions
  WF_DEFINITION_VERSION ||--o{ WF_INSTANCE : runs
  WF_INSTANCE ||--o{ WF_TASK : creates
  WF_INSTANCE ||--o{ WF_HISTORY : logs
  APP_USER ||--o{ WF_TASK : "acts on"
  ROLE ||--o{ WF_TASK : "assigned to"
  EVENT_OUTBOX ||--o{ NTF_MESSAGE : "triggers (via NTF_RULE)"
  NTF_RULE }o--|| NTF_TEMPLATE : uses
  APP_USER ||--o{ NTF_MESSAGE : receives
  API_CLIENT ||--o{ API_KEY : has
  API_CLIENT }o--|| APP_USER : "runs as"
  API_CLIENT ||--o{ WEBHOOK_SUBSCRIPTION : subscribes
  WEBHOOK_SUBSCRIPTION ||--o{ WEBHOOK_DELIVERY : delivers
  IMP_TEMPLATE ||--o{ IMP_JOB : "used by"
  IMP_JOB ||--o{ IMP_JOB_ROW : contains
  ATTACHMENT ||--o| IMP_JOB : "source file"
```

## General Ledger
```mermaid
erDiagram
  KFF_STRUCTURE ||--o{ LEDGER : "chart of accounts"
  CALENDAR ||--o{ LEDGER : "fiscal calendar"
  CURRENCY ||--o{ LEDGER : "functional currency"
  ORGANIZATION ||--o{ LEDGER : "legal entity"
  CALENDAR ||--o{ PERIOD : contains
  LEDGER ||--o{ PERIOD_STATUS : "opens/closes"
  PERIOD ||--o{ PERIOD_STATUS : "status per ledger"
  LEDGER ||--o{ JOURNAL_HEADER : records
  PERIOD ||--o{ JOURNAL_HEADER : "falls in"
  JOURNAL_HEADER ||--|{ JOURNAL_LINE : "has lines"
  CODE_COMBINATION ||--o{ JOURNAL_LINE : "charged to"
  JOURNAL_HEADER |o--o| WF_INSTANCE : "approved by"
  JOURNAL_HEADER |o--o| JOURNAL_HEADER : reverses
  LEDGER ||--o{ BALANCE : summarizes
  CODE_COMBINATION ||--o{ BALANCE : "per account"
  PERIOD ||--o{ BALANCE : "per period"
```
