import { useEffect, useState } from 'react'
import { Alert, App, Button, Card, Descriptions, Form, Input, InputNumber, Radio, Skeleton, Space, Switch, Tag, Tooltip, Typography } from 'antd'
import { api } from '../api'
import { useAuth } from '../auth'
import { INTERVAL_LABEL } from '../format'
import PageHeader from '../components/PageHeader'

const FIELDS = [
  {
    key: 'agent_report_interval_seconds',
    label: 'Agent metrics interval',
    help: 'How often each agent sends CPU, memory, disk, network and top processes. Shorter means fresher graphs and faster “agent offline” detection, and more data stored.',
  },
  {
    key: 'agent_inventory_interval_seconds',
    label: 'Agent inventory interval',
    help: 'How often agents send installed software, services and open ports. You can also refresh one VM at any time from its page.',
  },
  {
    key: 'sync_interval_seconds',
    label: 'vCenter sync interval',
    help: 'How often vCentral reads all VMs from vCenter: power state, IP addresses (also for VMs without an agent), creates and deletes. This is what detects a VM that lost its IP, because VMware Tools still reports when the network is down.',
  },
  {
    key: 'ip_scan_interval_minutes',
    label: 'Network scan (IP & subnets page)',
    help: 'How often the vCentral server checks every address in your subnets (ping, plus its ARP table) to find addresses used by things that are not VMs: gateways, printers, firewalls, laptops. Off means the IP page only uses what vCenter knows.',
    format: (m) => (m === 0 ? 'Off' : m >= 60 ? '1 h' : `${m} min`),
  },
  {
    key: 'ip_hold_off_days',
    label: 'Powered-off VMs keep their IP for',
    help: 'On the IP & subnets page, a powered-off VM keeps its last address so it does not clash when started again. After this many days off, the address is shown as free (with a note naming the VM). Check that VM does not use a static IP before reusing it.',
    format: (d) => (d === 0 ? 'As long as the VM exists' : `${d} days`),
  },
  {
    key: 'agent_auto_update',
    label: 'Agent updates',
    help: 'Automatic: outdated agents that are online update themselves to the version this vCentral carries, 20 at a time, every few minutes. A failed update is retried up to 3 times; offline agents update when they come back. Manual: use Update outdated agents on the Agents page.',
    format: (v) => (v ? 'Automatic' : 'Manual'),
  },
  {
    key: 'approval_required',
    label: 'Approval for patching and software installs',
    help: 'When on, "Install updates" and software deployments wait on the Approvals page until an admin approves them. Ad-hoc scripts and library scripts are not affected.',
    format: (v) => (v ? 'Required' : 'Not required'),
  },
  {
    key: 'approval_self_allowed',
    label: 'Who may approve',
    help: 'A second admin (four-eyes) is safer. Allow self-approval only if your team has a single admin.',
    format: (v) => (v ? 'Any admin, including the requester' : 'Another admin'),
  },
]

export default function Settings() {
  const { can } = useAuth()
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const [data, setData] = useState(null)
  const [saving, setSaving] = useState(false)
  const editable = can('admin')

  useEffect(() => {
    api.get('/api/system/settings').then((d) => { setData(d); form.setFieldsValue(d.values) }, (e) => message.error(e.message))
  }, [form, message])

  const save = async (values) => {
    setSaving(true)
    try {
      const d = await api.put('/api/system/settings', values)
      setData(d)
      message.success('Saved. Agents pick up new intervals with their next report.')
    } catch (e) {
      message.error(e.message)
    } finally {
      setSaving(false)
    }
  }

  if (!data) return <Skeleton active />
  const samples = (86400 / data.values.agent_report_interval_seconds) * 300
  const perDay = samples >= 1e6 ? `${(samples / 1e6).toFixed(1)} million` : `${Math.round(samples / 1000)} thousand`
  return (
    <>
      <PageHeader title="Settings" description="How often vCentral collects data, who may sign up, and the onboarding digest sent to the admin team." />
      {!editable && <Alert type="info" showIcon style={{ marginBottom: 16 }} message="Only admins can change these settings." />}
      <Card size="small" title="Data collection" style={{ maxWidth: 820 }}>
        <Form form={form} layout="vertical" onFinish={save} disabled={!editable}>
          {FIELDS.map((f) => (
            <Form.Item key={f.key} name={f.key} label={<b>{f.label}</b>} extra={f.help}>
              <Radio.Group optionType="button" buttonStyle="solid"
                options={data.choices[f.key].map((v) => ({ value: v, label: (f.format || INTERVAL_LABEL)(v) + (v === data.defaults[f.key] ? ' (default)' : '') }))} />
            </Form.Item>
          ))}
          <Typography.Paragraph type="secondary">
            An agent is shown as offline after {data.agent_offline_after_seconds} seconds without a report (three missed reports).
            At the current interval, 300 agents store about {perDay} samples a day; raw samples are kept for 7 days, then hourly averages.
          </Typography.Paragraph>
          {editable && <Button type="primary" htmlType="submit" loading={saving}>Save</Button>}
        </Form>
      </Card>
      <SignupSettings data={data} setData={setData} editable={editable} />
      <OnboardingSettings data={data} setData={setData} editable={editable} />
    </>
  )
}

function SignupSettings({ data, setData, editable }) {
  const { message } = App.useApp()
  const [saving, setSaving] = useState(null)
  const s = data.signup
  const change = async (key, value) => {
    setSaving(key)
    try {
      setData(await api.put('/api/system/settings', { signup: { [key]: value } }))
      message.success('Saved')
    } catch (e) {
      message.error(e.message)
    } finally {
      setSaving(null)
    }
  }
  return (
    <Card size="small" title="Sign-up" style={{ maxWidth: 820, marginTop: 16 }}>
      <Space direction="vertical" size={14} style={{ width: '100%' }}>
        <Space align="start">
          <Switch checked={s.enabled} loading={saving === 'enabled'} disabled={!editable} onChange={(v) => change('enabled', v)} />
          <div>
            <b>Allow sign-up on the login page</b>
            <Typography.Paragraph type="secondary" style={{ margin: 0 }}>
              Anyone who can open vCentral can create an account. New accounts always get the <b>Viewer</b> role (read-only); only an admin can give more.
            </Typography.Paragraph>
          </div>
        </Space>
        <Space align="start">
          <Switch checked={s.requires_approval} loading={saving === 'requires_approval'} disabled={!editable || !s.enabled} onChange={(v) => change('requires_approval', v)} />
          <div>
            <b>New accounts need admin approval</b>
            <Typography.Paragraph type="secondary" style={{ margin: 0 }}>
              Recommended. Requests wait on the Users page, and the admin team is told by Google Chat or email if those are set up.
              Viewers can see every VM's IPs and owners, and agents' software, services and open ports (not task scripts or output).
            </Typography.Paragraph>
          </div>
        </Space>
      </Space>
    </Card>
  )
}

function OnboardingSettings({ data, setData, editable }) {
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const [saving, setSaving] = useState(false)
  const [testTo, setTestTo] = useState('')
  const n = data.notifications

  useEffect(() => { form.setFieldsValue(data.onboarding) }, [data.onboarding, form])

  const save = async (values) => {
    setSaving(true)
    try {
      setData(await api.put('/api/system/settings', { onboarding: values }))
      message.success('Reminder policy saved')
    } catch (e) {
      message.error(e.message)
    } finally {
      setSaving(false)
    }
  }
  const test = async (channel) => {
    try {
      const r = await api.post('/api/system/notifications/test', { channel, to: channel === 'email' ? testTo || null : null })
      r.ok ? message.success('Test message sent') : message.error(`Not sent: ${r.error}`)
    } catch (e) {
      message.error(e.message)
    }
  }
  const status = (ok, text) => (ok ? <Tag color="success">{text}</Tag> : <Tag>not configured</Tag>)

  return (
    <Card size="small" title="Onboarding digest and notifications" style={{ maxWidth: 820, marginTop: 16 }}>
      <Typography.Paragraph type="secondary">
        A summary of powered-on VMs without the agent, grouped by owner with overdue VMs first, sent to the admin team
        (admin emails and the Google Chat space). Nothing is ever sent to VM owners or other end users.
      </Typography.Paragraph>
      <Form form={form} layout="inline" onFinish={save} disabled={!editable} style={{ rowGap: 12 }}>
        <Form.Item name="enabled" label="Send digest" valuePropName="checked"
          tooltip="Sends the digest to the admin team automatically. Off: it is only sent when someone clicks Send digest now on the Onboarding page.">
          <Switch />
        </Form.Item>
        <Form.Item name="every_days" label="Every" rules={[{ required: true }]} tooltip="Days between two automatic digests">
          <InputNumber min={1} max={30} addonAfter="days" style={{ width: 130 }} />
        </Form.Item>
        <Form.Item name="include_after_days" label="Include VMs without agent for" rules={[{ required: true }]}
          tooltip="Gives the team time to install the agent on brand-new VMs before they appear in the digest">
          <InputNumber min={0} max={30} addonAfter="days" style={{ width: 130 }} />
        </Form.Item>
        <Form.Item name="overdue_after_days" label="Overdue after" rules={[{ required: true }]}
          tooltip="VMs without the agent for this many days are marked overdue, listed first in the digest and highlighted on the Onboarding page">
          <InputNumber min={1} max={180} addonAfter="days" style={{ width: 140 }} />
        </Form.Item>
        {editable && <Form.Item><Button type="primary" htmlType="submit" loading={saving}>Save</Button></Form.Item>}
      </Form>
      <Descriptions size="small" column={1} style={{ marginTop: 20 }} title={<Tooltip title="Set in the vCentral server's .env file, not here."><span>Delivery (set in .env)</span></Tooltip>}>
        <Descriptions.Item label="Email">{status(n.email, `${n.smtp_from} via ${n.smtp_host}`)}</Descriptions.Item>
        <Descriptions.Item label="Google Chat">{status(n.chat, 'webhook set')}</Descriptions.Item>
        <Descriptions.Item label="Admin team emails">{n.admin_emails.length ? n.admin_emails.join(', ') : <Tag>none</Tag>}</Descriptions.Item>
        <Descriptions.Item label="Link in messages">{n.public_url || <Tag>none (set VCENTRAL_PUBLIC_URL)</Tag>}</Descriptions.Item>
      </Descriptions>
      {editable && (
        <Space wrap style={{ marginTop: 8 }}>
          <Input placeholder="Send test email to (default: you / admins)" style={{ width: 300 }} value={testTo} onChange={(e) => setTestTo(e.target.value)} />
          <Tooltip title="Sends a short test message to check the email settings. Goes to the address typed here, otherwise to your own email (or the admin emails if your account has none).">
            <Button onClick={() => test('email')}>Send test email</Button>
          </Tooltip>
          <Tooltip title="Posts a short test message to the configured Google Chat space.">
            <Button onClick={() => test('chat')}>Send test to Google Chat</Button>
          </Tooltip>
        </Space>
      )}
    </Card>
  )
}
