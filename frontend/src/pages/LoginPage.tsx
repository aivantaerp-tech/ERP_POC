import { useState } from 'react';
import { Alert, Button, Card, Form, Input, Typography } from 'antd';
import { LockOutlined, ShopOutlined, UserOutlined } from '@ant-design/icons';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { errorMessage } from '../api/client';
import type { LoginRequest } from '../api/auth';
import { useAuth } from '../auth/useAuth';

const TENANT_KEY = 'erp.last_tenant';

export function LoginPage() {
  const { login, status } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const from = (loc.state as { from?: string } | null)?.from ?? '/';

  if (status === 'authenticated') return <Navigate to={from} replace />;

  const onFinish = async (v: LoginRequest) => {
    setSaving(true);
    setError(null);
    try {
      const user = await login(v);
      try {
        localStorage.setItem(TENANT_KEY, v.tenant_code); // convenience only, not a secret
      } catch {
        /* ignore */
      }
      nav(user.must_change_password ? '/change-password' : from, { replace: true });
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  };

  let lastTenant = '';
  try {
    lastTenant = localStorage.getItem(TENANT_KEY) ?? '';
  } catch {
    /* ignore */
  }

  return (
    <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', background: '#f0f2f5', padding: 16 }}>
      <Card style={{ width: 380 }}>
        <Typography.Title level={3} style={{ textAlign: 'center' }}>
          Sign in
        </Typography.Title>
        {error !== null && <Alert type="error" showIcon message={errorMessage(error)} style={{ marginBottom: 16 }} />}
        <Form<LoginRequest> layout="vertical" onFinish={onFinish} initialValues={{ tenant_code: lastTenant }} disabled={saving}>
          <Form.Item name="tenant_code" label="Tenant code" rules={[{ required: true, message: 'Tenant code is required' }]}>
            <Input prefix={<ShopOutlined />} autoComplete="organization" />
          </Form.Item>
          <Form.Item name="username" label="Username" rules={[{ required: true, message: 'Username is required' }]}>
            <Input prefix={<UserOutlined />} autoComplete="username" autoFocus />
          </Form.Item>
          <Form.Item name="password" label="Password" rules={[{ required: true, message: 'Password is required' }]}>
            <Input.Password prefix={<LockOutlined />} autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={saving}>
            Sign in
          </Button>
        </Form>
      </Card>
    </div>
  );
}
