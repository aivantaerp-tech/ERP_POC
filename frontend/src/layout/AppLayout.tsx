import { useMemo, useState } from 'react';
import { Avatar, Button, Dropdown, Layout, Menu, Space, Typography } from 'antd';
import type { MenuProps } from 'antd';
import { LockOutlined, LogoutOutlined, SwapOutlined, UserOutlined } from '@ant-design/icons';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/useAuth';
import { useDirection } from './DirectionContext';
import { MENU, filterMenu } from './menu';
import type { MenuNode } from './menu';
import { NotificationBell } from './NotificationBell';

type Item = Required<MenuProps>['items'][number];

function toItems(nodes: MenuNode[]): Item[] {
  return nodes.map((n) =>
    n.children ? { key: n.key, icon: n.icon, label: n.label, children: toItems(n.children) } : { key: n.key, icon: n.icon, label: n.label },
  );
}

function selectedKey(pathname: string, nodes: MenuNode[]): string {
  let best = '/';
  const walk = (ns: MenuNode[]) => {
    for (const n of ns) {
      if (n.children) walk(n.children);
      else if (n.key !== '/' && pathname.startsWith(n.key) && n.key.length > best.length) best = n.key;
    }
  };
  walk(nodes);
  return best;
}

export function AppLayout() {
  const { user, logout, can } = useAuth();
  const { direction, setDirection } = useDirection();
  const nav = useNavigate();
  const loc = useLocation();
  const [collapsed, setCollapsed] = useState(false);

  const menu = useMemo(() => filterMenu(MENU, (codes) => can(codes)), [can]);
  const sel = selectedKey(loc.pathname, menu);

  const userMenu: MenuProps['items'] = [
    { key: 'pw', icon: <LockOutlined />, label: 'Change password', onClick: () => nav('/change-password') },
    {
      key: 'dir',
      icon: <SwapOutlined />,
      label: direction === 'ltr' ? 'Right-to-left layout' : 'Left-to-right layout',
      onClick: () => setDirection(direction === 'ltr' ? 'rtl' : 'ltr'),
    },
    { type: 'divider' },
    {
      key: 'logout',
      icon: <LogoutOutlined />,
      label: 'Sign out',
      onClick: async () => {
        await logout();
        nav('/login', { replace: true });
      },
    },
  ];

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Layout.Sider collapsible collapsed={collapsed} onCollapse={setCollapsed} width={232} theme="light">
        <div style={{ height: 56, display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: 18 }}>
          {collapsed ? 'E' : 'ERP'}
        </div>
        <Menu
          mode="inline"
          selectedKeys={[sel]}
          defaultOpenKeys={['gl', 'setup', 'admin']}
          items={toItems(menu)}
          onClick={(e) => nav(e.key)}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header
          style={{ background: '#fff', paddingInline: 24, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', borderBottom: '1px solid #f0f0f0' }}
        >
          <Space size="middle">
            <NotificationBell />
            <Dropdown menu={{ items: userMenu }} trigger={['click']}>
              <Button type="text">
                <Space>
                  <Avatar size="small" icon={<UserOutlined />} />
                  <Typography.Text>{user?.display_name ?? user?.username}</Typography.Text>
                </Space>
              </Button>
            </Dropdown>
          </Space>
        </Layout.Header>
        <Layout.Content style={{ padding: 24 }}>
          <Outlet />
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
