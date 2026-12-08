import { Card } from 'antd';
import { useParams } from 'react-router-dom';
import { PageHeader } from '../../components/PageHeader';
import { InstanceHistory } from './HistoryTimeline';

export default function InstancePage() {
  const { id = '' } = useParams<{ id: string }>();
  return (
    <>
      <PageHeader title="Approval history" />
      <Card>
        <InstanceHistory instanceId={id} />
      </Card>
    </>
  );
}
