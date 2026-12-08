import { Card, Col, Row, Statistic, Typography } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { wfApi } from '../api/workflow';
import { useAuth } from '../auth/useAuth';
import { P } from '../auth/privileges';

export function HomePage() {
  const { user, can } = useAuth();
  const tasks = useQuery({ queryKey: ['wf', 'tasks', 'OPEN'], queryFn: () => wfApi.myTasks('OPEN'), enabled: can(P.WF_TASK_ACT) });
  return (
    <>
      <Typography.Title level={3}>Welcome, {user?.display_name}</Typography.Title>
      <Row gutter={16}>
        {can(P.WF_TASK_ACT) && (
          <Col xs={24} md={8}>
            <Card loading={tasks.isLoading}>
              <Link to="/workflow/inbox">
                <Statistic title="Open approval tasks" value={tasks.isError ? '—' : tasks.data?.total ?? 0} />
              </Link>
            </Card>
          </Col>
        )}
        {can([P.JOURNAL_VIEW, P.JOURNAL_CREATE]) && (
          <Col xs={24} md={8}>
            <Card>
              <Link to="/gl/journals">Go to journals</Link>
            </Card>
          </Col>
        )}
      </Row>
    </>
  );
}
