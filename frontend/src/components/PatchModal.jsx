import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert, App, DatePicker, Form, InputNumber, Modal, Radio, Result, Select, Space, Tag, Tooltip, Typography } from 'antd'
import Table from './ResizableTable'
import { TargetPicker } from './TargetPicker'
import { HelpLabel } from './PageHeader'
import { api } from '../api'

const MANAGER = { apt: 'apt', dnf: 'dnf', yum: 'yum', zypper: 'zypper', pkg: 'pkg', 'windows-update': 'Windows Update' }

/** Install updates on VMs through their agents (phase 2 of vulnerability management). */
export default function PatchModal({ open, onClose, vmIds, packages }) {
  const { message } = App.useApp()
  const [targets, setTargets] = useState(vmIds ? { vm_ids: vmIds } : { vm_ids: [] })
  const [mode, setMode] = useState(packages?.length ? 'packages' : 'security')
  const [reboot, setReboot] = useState('if-needed')
  const [exclude, setExclude] = useState([])
  const [when, setWhen] = useState(null)
  const [timeout, setTimeoutMin] = useState(120)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(null)

  useEffect(() => { if (vmIds) setTargets({ vm_ids: vmIds }) }, [vmIds])
  const body = useMemo(() => ({ targets, mode, packages: mode === 'packages' ? packages || [] : [], reboot, exclude,
    not_before: when ? when.toDate().toISOString() : null, timeout_minutes: timeout }),
  [targets, mode, packages, reboot, exclude, when, timeout])
  const empty = targets.vm_ids !== undefined && !targets.vm_ids.length

  useEffect(() => {
    if (!open || empty) { setPreview(null); return undefined }
    const t = setTimeout(() => api.post('/api/patch/preview', body).then(setPreview, (e) => setPreview({ error: e.message })), 300)
    return () => clearTimeout(t)
  }, [open, body, empty])

  const submit = async () => {
    setBusy(true)
    try {
      setDone(await api.post('/api/patch', body))
    } catch (e) {
      message.error(e.message, 8)
    } finally {
      setBusy(false)
    }
  }
  const items = preview?.items || []
  const willRun = items.filter((i) => i.will_run).length
  const close = () => { setDone(null); onClose() }

  return (
    <Modal open={open} onCancel={close} width={980} destroyOnClose
      title={packages?.length ? `Update ${packages.join(', ')}${vmIds?.length ? ` on ${vmIds.length} VM${vmIds.length > 1 ? 's' : ''}` : ''}` : 'Install updates'}
      okText={preview?.needs_approval ? 'Request approval' : 'Start patching'} onOk={submit}
      okButtonProps={{ loading: busy, disabled: !!done || !willRun }} cancelText={done ? 'Close' : 'Cancel'}
      footer={done ? null : undefined}>
      {done ? (
        <Result status="success"
          title={done.approval === 'pending' ? 'Waiting for approval' : done.state === 'scheduled' ? 'Scheduled' : 'Patching started'}
          subTitle={done.approval === 'pending'
            ? 'An admin has to approve this on the Approvals page before any VM is patched.'
            : 'Agents pick it up with their next report. Vulnerabilities fixed by the updates close after the next inventory.'}
          extra={[<Link key="t" to={`/tasks/${done.id}`} onClick={close}>Open the task</Link>,
            done.approval === 'pending' && <Link key="a" to="/approvals" onClick={close}>Approvals</Link>]} />
      ) : (
        <Form layout="vertical">
          {!vmIds && (
            <Form.Item label="VMs"><TargetPicker value={targets} onChange={setTargets} /></Form.Item>
          )}
          <Space size={32} wrap align="start">
            <Form.Item label={<HelpLabel tip="Security updates only is the usual choice: it fixes vulnerabilities with the least change. All updates also brings feature and bug-fix updates.">What to install</HelpLabel>}>
              <Radio.Group value={mode} onChange={(e) => setMode(e.target.value)} optionType="button"
                options={[
                  ...(packages?.length ? [{ value: 'packages', label: `Only ${packages.length === 1 ? packages[0] : `${packages.length} packages`}` }] : []),
                  { value: 'security', label: 'Security updates' }, { value: 'all', label: 'All updates' }]} />
            </Form.Item>
            <Form.Item label={<HelpLabel tip="Kernel and Windows updates often only take effect after a reboot. A reboot is scheduled 2 minutes after the updates, so the result reaches vCentral first.">Reboot</HelpLabel>}>
              <Radio.Group value={reboot} onChange={(e) => setReboot(e.target.value)} optionType="button"
                options={[{ value: 'never', label: 'Never' }, { value: 'if-needed', label: 'If needed' }, { value: 'always', label: 'Always' }]} />
            </Form.Item>
            <Form.Item label={<HelpLabel tip="Patching waits until this time (a maintenance window). Empty: as soon as possible (after approval).">Start not before</HelpLabel>}>
              <DatePicker showTime={{ format: 'HH:mm' }} format="YYYY-MM-DD HH:mm" value={when} onChange={setWhen} placeholder="As soon as possible" />
            </Form.Item>
            <Form.Item label={<HelpLabel tip="How long one VM may take before the run is stopped.">Time limit (min)</HelpLabel>}>
              <InputNumber min={10} max={360} value={timeout} onChange={(v) => setTimeoutMin(v || 120)} />
            </Form.Item>
          </Space>
          <Form.Item label={<HelpLabel tip="Packages (Linux / FreeBSD) or KB numbers (Windows) never updated by this run, e.g. nginx, postgresql*, KB5034441. Each VM's own exclusions and detected products (Wazuh, Splunk) are added automatically.">Exclude</HelpLabel>}>
            <Select mode="tags" value={exclude} onChange={setExclude} tokenSeparators={[',', ' ']} placeholder="e.g. nginx  postgresql*  KB5034441" open={false} />
          </Form.Item>
          {preview?.error && <Alert type="error" showIcon message={preview.error} />}
          {preview?.needs_approval && (
            <Alert type="info" showIcon style={{ marginBottom: 12 }}
              message="An admin must approve this on the Approvals page before any VM is patched." />
          )}
          {items.length > 0 && (
            <>
              <Typography.Text strong>{willRun} of {items.length} VMs will be patched</Typography.Text>
              <Table size="small" rowKey="vm_id" dataSource={items} style={{ marginTop: 8 }} scroll={{ x: 820 }}
                pagination={items.length > 10 ? { pageSize: 10, size: 'small' } : false}
                columns={[
                  { title: 'VM', dataIndex: 'name', width: 200, ellipsis: true },
                  {
                    title: 'Will run', dataIndex: 'will_run', width: 120,
                    render: (v, r) => (v ? <Tag color={r.online ? 'success' : 'warning'}>{r.online ? 'yes' : 'yes (offline now)'}</Tag>
                      : <Tooltip title={r.reason}><Tag color="default">skipped</Tag></Tooltip>),
                  },
                  { title: 'Updater', dataIndex: 'manager', width: 130, render: (v) => MANAGER[v] || v || '—' },
                  {
                    title: <HelpLabel tip="Pending updates the VM reported at its last inventory (security ones first).">Pending</HelpLabel>, key: 'p', width: 140,
                    render: (_, r) => (r.manager ? `${r.pending_security} security / ${r.pending}` : '—'),
                  },
                  { title: <HelpLabel tip="Open vulnerabilities on this VM that have a fixed version.">Fixable CVEs</HelpLabel>, dataIndex: 'fixable_findings', width: 120, align: 'right' },
                  {
                    title: 'Notes', key: 'n',
                    render: (_, r) => (
                      <Space size={[4, 4]} wrap>
                        {!r.will_run && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.reason}</Typography.Text>}
                        {r.products.map((p) => <Tag key={p} color="purple">{p}</Tag>)}
                        {r.will_run && r.exclude.length > 0 && <Tooltip title={`Excluded: ${r.exclude.join(', ')}`}><Tag>{r.exclude.length} excluded</Tag></Tooltip>}
                      </Space>
                    ),
                  },
                ]} />
            </>
          )}
        </Form>
      )}
    </Modal>
  )
}
