import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Alert, App, Badge, Button, Card, Collapse, Descriptions, Empty, Input, Modal, Segmented, Space, Spin, Tag, Tooltip, Typography,
} from 'antd'
import { CheckOutlined, CloseOutlined, InfoCircleOutlined } from '@ant-design/icons'
import { api } from '../api'
import { useAuth } from '../auth'
import PageHeader, { HelpLabel } from '../components/PageHeader'
import { fmtSize, ShortHash } from '../components/SoftwareModals'
import { fmtAgo, fmtDate } from '../format'
import { TaskStateTag } from './Tasks'

const SCRIPT = { maxHeight: 320, overflow: 'auto', fontSize: 12, padding: 10, borderRadius: 6, background: 'rgba(127,127,127,0.08)', whiteSpace: 'pre-wrap' }

const PURPOSE = {
  patch: { label: 'Patching', color: 'purple' },
  software: { label: 'Software install', color: 'cyan' },
}
const MODE = { security: 'Security updates only', all: 'All updates' }
const REBOOT = { never: 'Never', 'if-needed': 'If needed', always: 'Always' }
const DECISION = {
  pending: { label: 'Waiting for approval', color: 'gold' },
  approved: { label: 'Approved', color: 'success' },
  rejected: { label: 'Rejected', color: 'error' },
}

function When({ value }) {
  return <Tooltip title={fmtDate(value)}><span>{fmtAgo(value)}</span></Tooltip>
}

function VmList({ t }) {
  const [open, setOpen] = useState(false)
  const skipped = t.counts?.skipped || 0
  const runs = t.total - skipped
  const names = t.vms || []
  return (
    <Space direction="vertical" size={4} style={{ width: '100%' }}>
      <span>
        <b>{runs}</b> VM{runs === 1 ? '' : 's'}
        {skipped > 0 && (
          <> · <Tooltip title="These VMs will not run it (no agent, wrong OS, old agent, or patching not allowed). The task page lists the reason for each.">
            <Link to={`/tasks/${t.id}`}>{skipped} skipped</Link>
          </Tooltip></>
        )}
        {names.length > 0 && (
          <> · <Typography.Link onClick={() => setOpen(!open)}>{open ? 'Hide names' : 'Show names'}</Typography.Link></>
        )}
      </span>
      {open && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
          {names.map((n) => <Tag key={n} style={{ marginInlineEnd: 0 }}>{n}</Tag>)}
          {names.length < runs && t.approval === 'pending' && <Typography.Text type="secondary">…and {runs - names.length} more</Typography.Text>}
        </div>
      )}
    </Space>
  )
}

function Details({ t }) {
  const o = t.options || {}
  const f = (t.files || [])[0]
  const items = []
  if (t.purpose === 'patch') {
    items.push({ key: 'mode', label: 'Updates', children: MODE[o.mode] || o.mode || '—' })
    items.push({
      key: 'reboot',
      label: <HelpLabel tip="Whether the VM restarts after installing updates: never, only when an update needs it, or always.">Reboot</HelpLabel>,
      children: REBOOT[o.reboot] || o.reboot || '—',
    })
    items.push({
      key: 'excl',
      label: <HelpLabel tip="Packages or KB numbers left out of this run (each VM's own exclusions apply too).">Excluded</HelpLabel>,
      children: o.exclude?.length ? <Space size={4} wrap>{o.exclude.map((e) => <Tag key={e}>{e}</Tag>)}</Space> : 'Nothing',
    })
    if (o.force_appliance) items.push({ key: 'fa', label: 'Appliances', children: <Tag color="orange">Patches vendor appliances too</Tag> })
  } else if (t.purpose === 'software') {
    items.push({
      key: 'file', label: 'File',
      children: f ? <Space size={8} wrap><span>{f.name}</span><Typography.Text type="secondary">{fmtSize(f.size)}</Typography.Text><ShortHash sha={f.sha256} /></Space> : (o.package || '—'),
    })
  }
  items.push({ key: 'by', label: 'Requested by', children: <span>{t.created_by} · <When value={t.created_at} /></span> })
  items.push({
    key: 'start',
    label: <HelpLabel tip="The earliest time any VM starts it (a maintenance window). Shown in your local time.">Start</HelpLabel>,
    children: t.not_before
      ? <span>{fmtDate(t.not_before)} <Typography.Text type="secondary">({fmtAgo(t.not_before)})</Typography.Text></span>
      : t.approval === 'pending' ? 'As soon as approved' : 'Immediately',
  })
  items.push({ key: 'vms', label: 'VMs', span: 'filled', children: <VmList t={t} /> })
  return <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 3 }} items={items} />
}

function whyNot(t, user, admin, selfApproval) {
  if (!admin) return 'Only admins can approve or reject requests.'
  if (t.created_by === user?.username && !selfApproval) {
    return <>You asked for this, so another admin must approve it. An admin can allow self-approval on the <Link to="/settings">Settings</Link> page.</>
  }
  return null
}

function DecisionModal({ decision, onClose, onDone }) {
  const { message } = App.useApp()
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const { task: t, action } = decision
  const approve = action === 'approve'
  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.post(`/api/tasks/${t.id}/${action}`, { note: note.trim() })
      message.success(approve ? `Approved “${t.name}”` : `Rejected “${t.name}”`)
      onDone()
      onClose()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal open title={`${approve ? 'Approve' : 'Reject'} “${t.name}”?`} onCancel={onClose} onOk={submit} confirmLoading={busy}
      okText={approve ? 'Approve' : 'Reject'} okButtonProps={{ danger: !approve }}>
      <Typography.Paragraph type="secondary">
        {approve
          ? (t.not_before
            ? `The VMs start it at ${fmtDate(t.not_before)} (your local time) or, if that has passed, with their next report.`
            : 'The VMs start it with their next report (usually within a minute).')
          : 'No VM runs it. The requester sees your note on the task.'}
      </Typography.Paragraph>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Input.TextArea rows={3} maxLength={500} showCount value={note} onChange={(e) => setNote(e.target.value)}
        placeholder={approve ? 'Optional note, e.g. change ticket number' : 'Optional: why it is rejected'} />
    </Modal>
  )
}

function ApprovalCard({ t, user, admin, selfApproval, onDecide }) {
  const purpose = PURPOSE[t.purpose] || { label: t.purpose, color: 'default' }
  const decision = DECISION[t.approval] || { label: t.approval, color: 'default' }
  const reason = t.approval === 'pending' && !t.can_decide ? whyNot(t, user, admin, selfApproval) : null
  return (
    <Card size="small"
      title={(
        <Space size={8} wrap style={{ whiteSpace: 'normal', padding: '4px 0' }}>
          <Link to={`/tasks/${t.id}`}>{t.name}</Link>
          <Tag color={purpose.color}>{purpose.label}</Tag>
          {t.approval === 'pending' ? <Tag color={decision.color}>{decision.label}</Tag> : <TaskStateTag state={t.state} />}
        </Space>
      )}
      actions={t.can_decide ? [
        <Tooltip key="a" title="Let the VMs run it (at the start time, if one is set)">
          <Button type="primary" size="small" icon={<CheckOutlined />} onClick={() => onDecide(t, 'approve')}>Approve</Button>
        </Tooltip>,
        <Tooltip key="r" title="Cancel it: no VM runs it">
          <Button danger size="small" icon={<CloseOutlined />} onClick={() => onDecide(t, 'reject')}>Reject</Button>
        </Tooltip>,
      ] : undefined}>
      <Details t={t} />
      {(t.linux_script || t.windows_script) && (
        <Collapse ghost size="small" style={{ marginTop: 4 }} items={[{
          key: 's',
          label: <HelpLabel tip="Exactly what the agents will run. For patching, each VM's own exclusions are added when it is sent.">Show the script</HelpLabel>,
          children: (
            <>
              {t.linux_script && <><Typography.Text strong>Linux / FreeBSD</Typography.Text><pre style={SCRIPT}>{t.linux_script}</pre></>}
              {t.windows_script && <><Typography.Text strong>Windows (PowerShell)</Typography.Text><pre style={SCRIPT}>{t.windows_script}</pre></>}
            </>
          ),
        }]} />
      )}
      {reason && (
        <Typography.Paragraph type="secondary" style={{ margin: '8px 0 0' }}>
          <InfoCircleOutlined /> {reason}
        </Typography.Paragraph>
      )}
      {t.approval !== 'pending' && (
        <Alert style={{ marginTop: 8 }} type={t.approval === 'approved' ? 'success' : 'error'} showIcon
          message={<>{t.approval === 'approved' ? 'Approved' : 'Rejected'} by <b>{t.approved_by || '—'}</b>{t.approved_at && <> · <When value={t.approved_at} /></>}</>}
          description={t.approval_note ? <span style={{ whiteSpace: 'pre-wrap' }}>“{t.approval_note}”</span> : undefined} />
      )}
    </Card>
  )
}

export default function Approvals() {
  const { user, can } = useAuth()
  const { message } = App.useApp()
  const admin = can('admin')
  const [status, setStatus] = useState('pending')
  const [data, setData] = useState(null)
  const [decision, setDecision] = useState(null)

  const load = useCallback(() => api.get('/api/approvals', { status }).then(setData, (e) => message.error(e.message)), [status, message])
  useEffect(() => {
    setData(null)
    load()
    const timer = setInterval(load, 30000)
    return () => clearInterval(timer)
  }, [load])

  const pending = data?.pending || 0
  const items = data?.items || []

  return (
    <>
      <PageHeader title="Approvals"
        description="Patch runs and software installs wait here until an admin approves them; no agent runs them before that. Whether approval is needed is set on the Settings page."
        extra={(
          <Segmented value={status} onChange={setStatus} options={[
            { value: 'pending', label: <Space size={6}>Pending{pending > 0 && <Badge count={pending} size="small" />}</Space> },
            { value: 'approved', label: 'Approved' },
            { value: 'rejected', label: 'Rejected' },
            { value: 'all', label: 'All' },
          ]} />
        )} />
      {data && admin && status === 'pending' && (
        <Typography.Paragraph type="secondary">
          {data.self_approval
            ? 'Self-approval is on: admins can approve their own requests.'
            : <>An admin cannot approve their own request; another admin must. This can be changed on the <Link to="/settings">Settings</Link> page.</>}
        </Typography.Paragraph>
      )}
      {!data ? (
        <div style={{ textAlign: 'center', padding: 48 }}><Spin /></div>
      ) : items.length === 0 ? (
        <Card size="small">
          <Empty description={status === 'pending'
            ? 'Nothing is waiting for approval.'
            : status === 'all' ? 'No patch runs or software installs have needed approval yet.' : `No ${status} requests.`} />
        </Card>
      ) : (
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          {items.map((t) => (
            <ApprovalCard key={t.id} t={t} user={user} admin={admin} selfApproval={data.self_approval}
              onDecide={(task, action) => setDecision({ task, action })} />
          ))}
          {items.length >= 200 && <Typography.Text type="secondary">Showing the latest 200.</Typography.Text>}
        </Space>
      )}
      {decision && <DecisionModal decision={decision} onClose={() => setDecision(null)} onDone={load} />}
    </>
  )
}
