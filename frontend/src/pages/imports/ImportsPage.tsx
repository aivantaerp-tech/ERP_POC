import { useState } from 'react';
import { Alert, App, Button, Card, Descriptions, Select, Space, Steps, Table, Tag, Typography, Upload } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import type { UploadFile } from 'antd/es/upload/interface';
import { DownloadOutlined, InboxOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage, saveBlob } from '../../api/client';
import { importApi } from '../../api/imports';
import type { ImportJob, ImportMode, ImportRow } from '../../api/imports';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { StatusTag } from '../../components/StatusTag';

const RUNNING = new Set(['QUEUED', 'VALIDATING', 'LOADING']);

function rowErrors(r: ImportRow): string {
  if (!r.errors) return '';
  if (Array.isArray(r.errors)) return r.errors.map((e) => (e.column || e.field ? `${e.column ?? e.field}: ${e.message}` : e.message)).join('; ');
  return Object.entries(r.errors).map(([k, v]) => `${k}: ${v}`).join('; ');
}

export default function ImportsPage() {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const templates = useQuery({ queryKey: ['imports', 'templates'], queryFn: importApi.templates });
  const [code, setCode] = useState<string | undefined>();
  const [file, setFile] = useState<File | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);

  const tpl = templates.data?.items.find((t) => t.code === code);

  const download = useMutation({
    mutationFn: async () => saveBlob(await importApi.templateFile(code ?? ''), `${code ?? 'template'}.xlsx`),
    onError: (e) => message.error(errorMessage(e)),
  });

  const start = useMutation({
    mutationFn: (mode: ImportMode) => importApi.start(code ?? '', mode, file as File),
    onSuccess: (job) => {
      setJobId(job.id);
      qc.setQueryData(['imports', 'job', job.id], job);
    },
  });

  const job = useQuery({
    queryKey: ['imports', 'job', jobId],
    queryFn: () => importApi.job(jobId ?? ''),
    enabled: !!jobId,
    refetchInterval: (query) => {
      const d = query.state.data as ImportJob | undefined;
      return d && RUNNING.has(d.status) ? 1500 : false;
    },
  });
  const j = job.data;
  const finished = !!j && !RUNNING.has(j.status);
  const rows = useQuery({
    queryKey: ['imports', 'rows', jobId, j?.status],
    queryFn: () => importApi.rows(jobId ?? '', 'ERROR'),
    enabled: finished && (j?.error_rows ?? 0) > 0,
  });

  const canLoad = !!j && j.mode === 'VALIDATE' && j.status === 'VALIDATED' && j.error_rows === 0 && !!file;
  const step = !code ? 0 : !j ? 1 : j.mode === 'LOAD' ? 3 : 2;

  const columns: ColumnsType<ImportRow> = [
    { title: 'Row', dataIndex: 'row_no', width: 70 },
    { title: 'Errors', key: 'e', render: (_, r) => <Typography.Text type="danger">{rowErrors(r)}</Typography.Text> },
    { title: 'Data', dataIndex: 'data', render: (d: Record<string, unknown>) => <Typography.Text code style={{ fontSize: 11 }}>{JSON.stringify(d)}</Typography.Text> },
  ];

  const fileList: UploadFile[] = file ? [{ uid: '1', name: file.name, status: 'done' }] : [];

  return (
    <>
      <PageHeader title="Spreadsheet import" />
      <Steps current={step} style={{ marginBottom: 24 }} items={[{ title: 'Template' }, { title: 'Validate' }, { title: 'Review' }, { title: 'Load' }]} />
      <QueryState isLoading={templates.isLoading} error={templates.error} onRetry={() => void templates.refetch()}>
        <Card size="small" title="1. Template" style={{ marginBottom: 16 }}>
          <Space wrap>
            <Select
              style={{ width: 320 }}
              placeholder="Choose template"
              value={code}
              onChange={(v: string) => { setCode(v); setJobId(null); start.reset(); }}
              options={templates.data?.items.map((t) => ({ value: t.code, label: `${t.code} → ${t.target_entity}` }))}
            />
            <Button icon={<DownloadOutlined />} disabled={!code} loading={download.isPending} onClick={() => download.mutate()}>Download template</Button>
          </Space>
          {tpl && (
            <div style={{ marginTop: 8 }}>
              {tpl.columns.map((c) => <Tag key={c.name} color={c.required ? 'blue' : undefined}>{c.name}{c.required ? ' *' : ''}</Tag>)}
              <Typography.Text type="secondary"> + any extra-field (DFF) columns in the downloaded file</Typography.Text>
            </div>
          )}
        </Card>
        <Card size="small" title="2. Upload and validate" style={{ marginBottom: 16 }}>
          <Upload.Dragger
            accept=".xlsx,.xls,.csv"
            maxCount={1}
            fileList={fileList}
            disabled={!code || start.isPending}
            beforeUpload={(f) => { setFile(f); setJobId(null); start.reset(); return false; }}
            onRemove={() => { setFile(null); setJobId(null); }}
          >
            <p className="ant-upload-drag-icon"><InboxOutlined /></p>
            <p>Click or drop the filled-in template here</p>
          </Upload.Dragger>
          <Space style={{ marginTop: 12 }}>
            <Button type="primary" disabled={!code || !file || start.isPending} loading={start.isPending && start.variables === 'VALIDATE'} onClick={() => start.mutate('VALIDATE')}>
              Validate
            </Button>
            <Button disabled={!canLoad || start.isPending} loading={start.isPending && start.variables === 'LOAD'} onClick={() => start.mutate('LOAD')}>
              Load
            </Button>
          </Space>
          {start.error && <Alert style={{ marginTop: 12 }} type="error" showIcon message={errorMessage(start.error)} />}
        </Card>
        {jobId && (
          <Card size="small" title="3. Result">
            <QueryState isLoading={job.isLoading} error={job.error} onRetry={() => void job.refetch()}>
              {j && (
                <>
                  <Descriptions size="small" column={4}>
                    <Descriptions.Item label="Mode">{j.mode}</Descriptions.Item>
                    <Descriptions.Item label="Status"><StatusTag status={j.status} /></Descriptions.Item>
                    <Descriptions.Item label="Rows">{j.total_rows}</Descriptions.Item>
                    <Descriptions.Item label="OK / Errors">{j.ok_rows} / <Typography.Text type={j.error_rows ? 'danger' : undefined}>{j.error_rows}</Typography.Text></Descriptions.Item>
                  </Descriptions>
                  {canLoad && <Alert type="success" showIcon message="All rows are valid. Click Load to create the records." />}
                  {j.mode === 'LOAD' && j.status === 'COMPLETED' && <Alert type="success" showIcon message={`${j.ok_rows} rows loaded.`} />}
                  {finished && j.error_rows > 0 && (
                    <QueryState isLoading={rows.isLoading} error={rows.error}>
                      <Table rowKey="row_no" size="small" columns={columns} dataSource={rows.data?.items} pagination={{ pageSize: 50 }} style={{ marginTop: 12 }} />
                    </QueryState>
                  )}
                </>
              )}
            </QueryState>
          </Card>
        )}
      </QueryState>
    </>
  );
}
