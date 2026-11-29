import { useEffect, useState } from 'react'
import { Alert, App, Button, Card, Select, Space, Tag, Tooltip, Typography } from 'antd'
import { api } from '../api'
import { useAuth } from '../auth'
import { HelpLabel } from './PageHeader'

const POLICY = {
  auto: { label: 'Automatic', tip: 'Patch normally, except vendor appliances (pfSense, OPNsense, QRadar), which are monitor-only.' },
  allow: { label: 'Allow patching', tip: 'vCentral may install updates on this VM, even if it is a vendor appliance.' },
  block: { label: 'Monitor only', tip: 'vCentral shows this VM\'s vulnerabilities but never installs updates on it.' },
}

/** Whether vCentral may patch this VM, and which packages / KBs it must never update. */
export default function PatchPolicyCard({ vmId }) {
  const { can } = useAuth()
  const { message } = App.useApp()
  const [data, setData] = useState(null)
  const [policy, setPolicy] = useState('auto')
  const [exclude, setExclude] = useState([])
  const [saving, setSaving] = useState(false)
  const load = () => api.get(`/api/vms/${vmId}/patch-policy`).then((d) => { setData(d); setPolicy(d.policy); setExclude(d.own_exclude) }, () => {})
  useEffect(() => { load() }, [vmId]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!data) return null
  const admin = can('admin')
  const dirty = policy !== data.policy || JSON.stringify(exclude) !== JSON.stringify(data.own_exclude)
  const save = async () => {
    setSaving(true)
    try {
      const d = await api.put(`/api/vms/${vmId}/patch-policy`, { policy, exclude })
      setData(d); setPolicy(d.policy); setExclude(d.own_exclude)
      message.success('Patch policy saved')
    } catch (e) {
      message.error(e.message)
    } finally {
      setSaving(false)
    }
  }
  const auto = data.exclude.filter((e) => !data.own_exclude.includes(e))
  return (
    <Card size="small" title={<HelpLabel tip="Controls the Install updates action for this VM.">Patching</HelpLabel>}>
      <Space direction="vertical" size={10} style={{ width: '100%' }}>
        {data.products.length > 0 && (
          <div>
            <Typography.Text type="secondary">Detected: </Typography.Text>
            {data.products.map((p) => <Tag key={p} color="purple">{p}</Tag>)}
          </div>
        )}
        {!data.allowed && <Alert type="warning" showIcon message="Monitor only" description={data.reason} />}
        <div>
          <Typography.Text type="secondary">Policy</Typography.Text>
          <Select style={{ width: '100%', marginTop: 4 }} value={policy} onChange={setPolicy} disabled={!admin}
            options={Object.entries(POLICY).map(([k, v]) => ({ value: k, label: <Tooltip title={v.tip} placement="left">{v.label}</Tooltip> }))} />
        </div>
        <div>
          <Typography.Text type="secondary">
            <HelpLabel tip="Package names or patterns (Linux / FreeBSD) or KB numbers (Windows) that patching never touches on this VM, e.g. postgresql*, nginx, KB5034441.">Never update</HelpLabel>
          </Typography.Text>
          <Select mode="tags" style={{ width: '100%', marginTop: 4 }} value={exclude} onChange={setExclude} disabled={!admin}
            tokenSeparators={[',', ' ']} open={false} placeholder={admin ? 'e.g. postgresql*' : 'none'} />
          {auto.length > 0 && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              Also excluded automatically for the detected product: {auto.join(', ')}
            </Typography.Text>
          )}
        </div>
        {admin && dirty && <Button type="primary" size="small" loading={saving} onClick={save}>Save</Button>}
      </Space>
    </Card>
  )
}
