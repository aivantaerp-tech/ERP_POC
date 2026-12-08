import { useState } from 'react';
import { Alert, App, Button, Card, Form, Input, Typography } from 'antd';
import { useNavigate } from 'react-router-dom';
import { errorMessage } from '../api/client';
import { authApi } from '../api/auth';
import { useAuth } from '../auth/useAuth';

interface Values {
  current_password: string;
  new_password: string;
  confirm: string;
}

/** Default policy from sec.password_policy; the server remains the authority. */
const POLICY = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^A-Za-z0-9]).{12,}$/;

export function ChangePasswordPage() {
  const { user, markPasswordChanged, logout } = useAuth();
  const { message } = App.useApp();
  const nav = useNavigate();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const forced = user?.must_change_password ?? false;

  const onFinish = async (v: Values) => {
    setSaving(true);
    setError(null);
    try {
      await authApi.changePassword(v.current_password, v.new_password);
      markPasswordChanged();
      message.success('Password changed');
      nav('/', { replace: true });
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', background: '#f0f2f5', padding: 16 }}>
      <Card style={{ width: 420 }}>
        <Typography.Title level={3}>Change password</Typography.Title>
        {forced && <Alert type="info" showIcon message="You must change your password before continuing." style={{ marginBottom: 16 }} />}
        {error !== null && <Alert type="error" showIcon message={errorMessage(error)} style={{ marginBottom: 16 }} />}
        <Form<Values> layout="vertical" onFinish={onFinish} disabled={saving}>
          <Form.Item name="current_password" label="Current password" rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Form.Item
            name="new_password"
            label="New password"
            rules={[
              { required: true },
              { pattern: POLICY, message: 'At least 12 characters with upper, lower, digit and symbol' },
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="confirm"
            label="Confirm new password"
            dependencies={['new_password']}
            rules={[
              { required: true },
              ({ getFieldValue }) => ({
                validator: (_, v) =>
                  !v || v === getFieldValue('new_password') ? Promise.resolve() : Promise.reject(new Error('Passwords do not match')),
              }),
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={saving} block>
            Change password
          </Button>
          <Button
            type="link"
            block
            style={{ marginTop: 8 }}
            onClick={async () => {
              if (forced) {
                await logout();
                nav('/login', { replace: true });
              } else nav(-1);
            }}
          >
            {forced ? 'Sign out' : 'Cancel'}
          </Button>
        </Form>
      </Card>
    </div>
  );
}
