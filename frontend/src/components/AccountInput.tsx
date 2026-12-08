import { useState } from 'react';
import type { CSSProperties } from 'react';
import { Button, Form, Input, Popover, Select, Space, Tooltip } from 'antd';
import { AppstoreOutlined } from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import { flexApi } from '../api/flex';
import type { KffSegment, KffStructure } from '../api/flex';

export interface AccountInputProps {
  /** Chart of accounts structure (with segments). If absent the input is free text. */
  structure: KffStructure | null | undefined;
  value: string | undefined;
  onChange: (v: string) => void;
  disabled?: boolean;
  status?: 'error';
  style?: CSSProperties;
  placeholder?: string;
}

function SegmentSelect({ segment, value, onChange }: { segment: KffSegment; value: string; onChange: (v: string) => void }) {
  const q = useQuery({
    queryKey: ['kff', 'values', segment.id],
    queryFn: () => flexApi.segmentValues(segment.id),
    staleTime: 5 * 60_000,
  });
  const options = (q.data?.items ?? [])
    .filter((v) => v.is_enabled && v.allow_posting && !v.is_summary)
    .map((v) => ({ value: v.value, label: `${v.value} — ${v.description}` }));
  return (
    <Form.Item label={segment.name} style={{ marginBottom: 8 }} validateStatus={q.isError ? 'warning' : undefined} help={q.isError ? 'Values unavailable' : undefined}>
      <Select
        aria-label={segment.name}
        showSearch
        allowClear
        loading={q.isLoading}
        style={{ width: 280 }}
        value={value || undefined}
        onChange={(v) => onChange(v ?? '')}
        optionFilterProp="label"
        options={options}
        popupMatchSelectWidth={false}
      />
    </Form.Item>
  );
}

/**
 * Account combination input: free typing of the concatenated code (e.g. `01-1000-4100`) plus a
 * segment-by-segment helper that lists valid, postable values for each KFF segment.
 */
export function AccountInput({ structure, value, onChange, disabled, status, style, placeholder }: AccountInputProps) {
  const [open, setOpen] = useState(false);
  const segments = [...(structure?.segments ?? [])].sort((a, b) => a.segment_num - b.segment_num);
  const delim = structure?.delimiter ?? '-';
  const parts = (value ?? '').split(delim);
  const ph = placeholder ?? (segments.length ? segments.map((s) => 'X'.repeat(s.value_length)).join(delim) : 'Account');

  const setPart = (i: number, v: string) => {
    const next = segments.map((_, j) => (j === i ? v : (parts[j] ?? '')));
    onChange(next.join(delim).replace(new RegExp(`\\${delim}+$`), ''));
  };

  return (
    <Space.Compact style={style}>
      <Input value={value} disabled={disabled} status={status} placeholder={ph} onChange={(e) => onChange(e.target.value.trim())} aria-label="Account" />
      {segments.length > 0 && (
        <Popover
          trigger="click"
          open={open && !disabled}
          onOpenChange={setOpen}
          title="Build account"
          content={
            <Form layout="vertical" component="div">
              {segments.map((s, i) => (
                <SegmentSelect key={s.id} segment={s} value={parts[i] ?? ''} onChange={(v) => setPart(i, v)} />
              ))}
              <Button type="primary" size="small" onClick={() => setOpen(false)}>Done</Button>
            </Form>
          }
        >
          <Tooltip title="Segment helper">
            <Button icon={<AppstoreOutlined />} disabled={disabled} aria-label="Segment helper" />
          </Tooltip>
        </Popover>
      )}
    </Space.Compact>
  );
}
