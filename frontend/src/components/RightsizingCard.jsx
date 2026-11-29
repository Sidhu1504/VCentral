import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Card, Descriptions, Tag, Typography } from 'antd'
import { api } from '../api'
import { HelpLabel } from './PageHeader'
import { FINDING } from '../pages/DeepDive'

/** Is this VM too big or too small? (vCenter figures over 30 days; agent memory when available.) */
export default function RightsizingCard({ vmId }) {
  const [d, setD] = useState(null)
  useEffect(() => { api.get(`/api/vms/${vmId}/rightsizing`).then(setD, () => {}) }, [vmId])
  if (!d || !d.powered_on) return null
  const i = d.item
  return (
    <Card size="small" title={<HelpLabel tip="From vCenter's hourly CPU and memory over the last 30 days (95th percentile). Works without an agent.">Right-sizing</HelpLabel>}
      extra={<Link to="/deep-dive?tab=rightsizing">All VMs</Link>}>
      {!i ? (
        <Typography.Text type="secondary">Needs {d.min_days} days of data from vCenter before vCentral can judge this VM.</Typography.Text>
      ) : (
        <>
          <Tag color={FINDING[i.status].color} icon={FINDING[i.status].icon} style={{ marginBottom: 8 }}>{FINDING[i.status].label}</Tag>
          <Descriptions size="small" column={1} colon={false}>
            <Descriptions.Item label="vCPU">{i.rec_vcpu !== i.vcpu ? <b>{i.vcpu} → {i.rec_vcpu} suggested</b> : `${i.vcpu} (fine)`}</Descriptions.Item>
            <Descriptions.Item label="RAM">{i.rec_ram_gb !== i.ram_gb ? <b>{i.ram_gb} GB → {i.rec_ram_gb} GB suggested</b> : `${i.ram_gb} GB (fine)`}</Descriptions.Item>
            <Descriptions.Item label="CPU">{i.cpu_p95}% most of the time, peak {i.cpu_peak}%</Descriptions.Item>
            <Descriptions.Item label="Memory">{i.mem_p95 ?? '—'}% most of the time ({i.mem_source === 'agent' ? 'agent' : 'vCenter active memory'})</Descriptions.Item>
          </Descriptions>
          {i.reasons.map((r) => <Typography.Paragraph key={r} type="secondary" style={{ fontSize: 12, margin: '4px 0 0' }}>{r}</Typography.Paragraph>)}
        </>
      )}
    </Card>
  )
}
