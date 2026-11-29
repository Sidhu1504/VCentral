import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import dayjs from 'dayjs'
import {
  Alert, App, Button, DatePicker, Drawer, Form, Grid, Input, InputNumber, Modal, Result, Select, Space, Spin, Tabs, Tag,
  Tooltip, Typography,
} from 'antd'
import { api } from '../api'
import { codeStyle } from './NewTaskModal'
import { TargetPicker, TargetPreview } from './TargetPicker'
import { HelpLabel } from './PageHeader'
import { fmtAgo, fmtDate } from '../format'

export const PLATFORMS = {
  windows: { label: 'Windows', color: 'blue' },
  linux: { label: 'Linux', color: 'green' },
  bsd: { label: 'FreeBSD', color: 'red' },
}

export function PlatformTag({ platform }) {
  const p = PLATFORMS[platform] || { label: platform, color: 'default' }
  return <Tag color={p.color}>{p.label}</Tag>
}

export function fmtSize(bytes) {
  if (bytes === null || bytes === undefined) return '—'
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

/** First 12 characters of a SHA-256, full hash on hover, copy button for the full hash. */
export function ShortHash({ sha }) {
  if (!sha) return '—'
  return (
    <Tooltip title={<span style={{ wordBreak: 'break-all' }}>SHA-256: {sha}</span>}>
      <Typography.Text code copyable={{ text: sha, tooltips: ['Copy the full SHA-256', 'Copied'] }} style={{ whiteSpace: 'nowrap' }}>
        {sha.slice(0, 12)}…
      </Typography.Text>
    </Tooltip>
  )
}

// Kinds whose file cannot be installed without a custom install command.
export const NEEDS_COMMAND = ['zip', 'tar', 'other']

const ARGS_HELP = {
  msi: { text: 'Extra msiexec properties. vCentral already adds /qn /norestart and writes a log.', example: 'ALLUSERS=1 INSTALLDIR="C:\\Apps\\X"' },
  msu: { text: 'Not used: vCentral runs wusa.exe /quiet /norestart.', example: '' },
  exe: { text: 'Silent-install switches. They vary by vendor; check the vendor\'s documentation. Common ones: /S, /silent, /quiet /norestart, /VERYSILENT /SUPPRESSMSGBOXES.', example: '/quiet /norestart' },
  ps1: { text: 'Arguments passed to the script.', example: '-Mode Install' },
  bat: { text: 'Arguments passed to the batch file.', example: 'install' },
  deb: { text: 'Extra apt-get options (or dpkg options if apt-get is missing).', example: '--allow-downgrades' },
  rpm: { text: 'Extra dnf / yum / zypper options (rpm options if none of these is installed).', example: '--nogpgcheck' },
  sh: { text: 'Arguments passed to the script.', example: '--unattended' },
  run: { text: 'Arguments passed to the installer. Most need a silent / unattended switch.', example: '--mode unattended' },
  pkg: { text: 'Extra "pkg add" options.', example: '-f' },
  zip: { text: 'Not used: write an install command below.', example: '' },
  tar: { text: 'Not used: write an install command below.', example: '' },
  other: { text: 'Not used: write an install command below.', example: '' },
}

const COMMAND_EXAMPLE = {
  windows: "Expand-Archive -LiteralPath $env:VCENTRAL_FILE_1 -DestinationPath 'C:\\Apps\\X' -Force\n& 'C:\\Apps\\X\\setup.exe' /quiet\nexit $LASTEXITCODE",
  linux: 'mkdir -p /opt/x\ntar -xf "$VCENTRAL_FILE_1" -C /opt/x\n/opt/x/install.sh --unattended',
  bsd: 'mkdir -p /opt/x\ntar -xf "$VCENTRAL_FILE_1" -C /opt/x\n/opt/x/install.sh',
}

function useDrawerWidth(width) {
  const screens = Grid.useBreakpoint()
  return screens.md ? width : '100%'
}

/** Edit a package's name, version, kind, platform and how it is installed (admins). */
export function SoftwareEditDrawer({ pkg, kinds, onClose, onSaved }) {
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const width = useDrawerWidth(640)
  const kind = Form.useWatch('kind', form) ?? pkg.kind
  const platform = Form.useWatch('platform', form) ?? pkg.platform
  const args = Form.useWatch('install_args', form)
  const command = Form.useWatch('install_command', form)
  const needsCommand = NEEDS_COMMAND.includes(kind)
  const help = ARGS_HELP[kind] || { text: 'Arguments for the installer.', example: '' }
  const shell = platform === 'windows' ? 'PowerShell (as SYSTEM)' : 'sh (as root)'

  const save = async () => {
    let v
    try {
      v = await form.validateFields()
    } catch {
      return
    }
    setBusy(true)
    setError(null)
    try {
      const body = {
        name: v.name.trim(), version: v.version?.trim() || null, platform: v.platform, kind: v.kind,
        install_args: v.install_args?.trim() || null, install_command: v.install_command?.trim() || null,
        description: v.description?.trim() || null,
      }
      const saved = await api.put(`/api/software/${pkg.id}`, body)
      message.success(`${saved.name} saved`)
      onSaved(saved)
      onClose()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Drawer open width={width} title={`Edit ${pkg.filename}`} onClose={onClose} destroyOnClose
      extra={<Space><Button onClick={onClose}>Cancel</Button><Button type="primary" loading={busy} onClick={save}>Save</Button></Space>}>
      <Typography.Paragraph type="secondary">
        {pkg.filename} · {fmtSize(pkg.size)} · uploaded {fmtAgo(pkg.created_at)} by {pkg.uploaded_by || '—'}
      </Typography.Paragraph>
      {error && <Alert type="error" showIcon closable message="Not saved" description={error} style={{ marginBottom: 16 }} onClose={() => setError(null)} />}
      <Form form={form} layout="vertical" preserve={false}
        initialValues={{ ...pkg, version: pkg.version || '', install_args: pkg.install_args || '', install_command: pkg.install_command || '', description: pkg.description || '' }}
        onValuesChange={(changed) => {
          if (changed.kind && kinds[changed.kind]) form.setFieldValue('platform', kinds[changed.kind].platform)
        }}>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
          <Form.Item name="name" label="Name" rules={[{ required: true, whitespace: true, message: 'Enter a name' }, { max: 128 }]} style={{ flex: '2 1 220px' }}>
            <Input placeholder="e.g. 7-Zip" />
          </Form.Item>
          <Form.Item name="version" label="Version" rules={[{ max: 64 }]} style={{ flex: '1 1 120px' }}>
            <Input placeholder="e.g. 24.08" />
          </Form.Item>
        </div>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
          <Form.Item name="kind" label="Kind" style={{ flex: '2 1 260px' }}
            tooltip="Decides how vCentral installs the file. Guessed from the file extension; change it if the guess is wrong. Changing it also sets the usual platform.">
            <Select options={Object.entries(kinds).map(([k, v]) => ({ value: k, label: v.label }))} />
          </Form.Item>
          <Form.Item name="platform" label="Platform" style={{ flex: '1 1 140px' }}
            tooltip="Which VMs can install it. VMs with another OS are skipped when you deploy.">
            <Select options={Object.entries(PLATFORMS).map(([k, v]) => ({ value: k, label: v.label }))} />
          </Form.Item>
        </div>
        <Form.Item name="install_args" label={<HelpLabel tip={help.text}>Install arguments</HelpLabel>}
          extra={<>{help.text}{help.example && <> Example: <Typography.Text code>{help.example}</Typography.Text></>}</>}
          rules={[{ max: 1000 }]}>
          <Input style={codeStyle} placeholder={help.example || undefined} disabled={needsCommand || kind === 'msu'} />
        </Form.Item>
        {kinds[kind]?.needs_args && !needsCommand && !(args || '').trim() && !(command || '').trim() && (
          <Alert type="warning" showIcon style={{ marginBottom: 16 }}
            message="This kind of installer usually needs arguments to install silently"
            description="Without them it may wait for someone to click through a window that nobody sees, until the deployment times out." />
        )}
        <Form.Item name="install_command"
          label={<HelpLabel tip="Replaces vCentral's own install script completely. Its exit code decides success (0) or failure.">
            Custom install command {needsCommand ? '(required)' : '(optional)'}
          </HelpLabel>}
          rules={[
            { max: 50000 },
            { validator: (_, v) => (needsCommand && !(v || '').trim() ? Promise.reject(new Error('Archives and other files need an install command')) : Promise.resolve()) },
          ]}
          extra={(
            <>
              Runs in {shell}. The downloaded file&apos;s path is in{' '}
              {platform === 'windows' ? <Typography.Text code>$env:VCENTRAL_FILE_1</Typography.Text> : <Typography.Text code>$VCENTRAL_FILE_1</Typography.Text>}
              {' '}and the working directory is the download folder. When set, the install arguments above are not used.
            </>
          )}>
          <Input.TextArea rows={6} style={codeStyle} spellCheck={false} placeholder={COMMAND_EXAMPLE[platform] || COMMAND_EXAMPLE.linux} />
        </Form.Item>
        <Form.Item name="description" label="Description" rules={[{ max: 2000 }]}>
          <Input.TextArea rows={2} placeholder="What it is, licence notes, who asked for it" />
        </Form.Item>
      </Form>
    </Drawer>
  )
}

/** Shows the script the agents will run for a package. */
export function InstallScriptModal({ pkg, onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    api.get(`/api/software/${pkg.id}/script`).then(setData, (e) => setError(e.message))
  }, [pkg.id])
  const scripts = data && !data.error
    ? [data.windows_script && { key: 'w', label: 'Windows (PowerShell)', text: data.windows_script },
      data.linux_script && { key: 'l', label: 'Linux / FreeBSD (sh)', text: data.linux_script }].filter(Boolean)
    : []
  return (
    <Modal open width={860} title={`Install script for ${pkg.name}`} onCancel={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      <Typography.Paragraph type="secondary">
        What each agent runs after downloading {pkg.filename} and checking its SHA-256. Runs as SYSTEM on Windows and as root on Linux / FreeBSD.
      </Typography.Paragraph>
      {!data && !error && <Spin />}
      {(error || data?.error) && <Alert type="warning" showIcon message="No install script yet" description={error || data.error} />}
      {scripts.length > 0 && (
        <Tabs items={scripts.map((s) => ({
          key: s.key, label: s.label,
          children: (
            <>
              <Typography.Paragraph copyable={{ text: s.text, tooltips: ['Copy the script', 'Copied'] }} style={{ marginBottom: 4 }} type="secondary">Copy</Typography.Paragraph>
              <pre style={{ ...codeStyle, whiteSpace: 'pre-wrap', wordBreak: 'break-word', margin: 0, maxHeight: '60vh', overflow: 'auto' }}>{s.text}</pre>
            </>
          ),
        }))} />
      )}
    </Modal>
  )
}

/** Install a package on VMs (operators and admins). */
export function DeployModal({ pkg, onClose }) {
  const { message, modal } = App.useApp()
  const navigate = useNavigate()
  const [targets, setTargets] = useState({ vm_ids: [] })
  const [notBefore, setNotBefore] = useState(null)
  const [timeout, setTimeoutMin] = useState(60)
  const [count, setCount] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)
  // The preview only needs to know which OS has a script: a placeholder for the package's platform.
  const previewLinux = pkg.platform === 'windows' ? null : 'install'
  const previewWindows = pkg.platform === 'windows' ? 'install' : null

  const deploy = async () => {
    const go = async () => {
      setBusy(true)
      setError(null)
      try {
        const r = await api.post(`/api/software/${pkg.id}/deploy`, {
          targets, not_before: notBefore ? notBefore.toISOString() : null, timeout_minutes: timeout || 60,
        })
        setResult(r)
        message.success(r.approval === 'pending' ? 'Deployment requested' : 'Deployment started')
      } catch (e) {
        setError(e.message)
      } finally {
        setBusy(false)
      }
    }
    if (count > 5) {
      modal.confirm({
        title: `Install ${pkg.name} on ${count} VMs?`, content: 'The installer runs as SYSTEM / root on every one of them.',
        okText: `Install on ${count} VMs`, okButtonProps: { danger: true }, onOk: go,
      })
    } else go()
  }

  if (result) {
    const pending = result.approval === 'pending'
    const skipped = result.counts?.skipped || 0
    return (
      <Modal open title={`Install ${pkg.name}`} onCancel={onClose} footer={<Button type="primary" onClick={onClose}>Done</Button>}>
        <Result status={pending ? 'info' : 'success'}
          title={pending ? 'Waiting for approval' : result.not_before ? 'Scheduled' : 'Deployment started'}
          subTitle={(
            <>
              {result.total - skipped} VM{result.total - skipped === 1 ? '' : 's'} will install it
              {skipped ? `, ${skipped} skipped (see the task for reasons)` : ''}.
              {result.not_before && <> Not before {fmtDate(result.not_before)} ({fmtAgo(result.not_before)}).</>}
              {pending && <> An admin must approve it on the Approvals page before any VM installs it.</>}
            </>
          )}
          extra={(
            <Space wrap style={{ justifyContent: 'center' }}>
              <Button type={pending ? 'default' : 'primary'} onClick={() => { onClose(); navigate(`/tasks/${result.id}`) }}>Open the task</Button>
              {pending && <Button type="primary" onClick={() => { onClose(); navigate('/approvals') }}>Go to Approvals</Button>}
            </Space>
          )} />
      </Modal>
    )
  }

  return (
    <Modal open width={760} title={`Install ${pkg.name}${pkg.version ? ` ${pkg.version}` : ''}`} onCancel={onClose} onOk={deploy}
      okText="Install" confirmLoading={busy} okButtonProps={{ disabled: !count }} destroyOnClose>
      <Typography.Paragraph type="secondary">
        Each agent downloads {pkg.filename} ({fmtSize(pkg.size)}) from vCentral, checks its SHA-256 and runs the
        install script. <PlatformTag platform={pkg.platform} /> VMs with another OS are skipped, and so are VMs whose
        agent is older than 0.8.0 (it cannot download files; update the agent first).
      </Typography.Paragraph>
      {error && <Alert type="error" showIcon closable message="Not started" description={error} style={{ marginBottom: 16 }} onClose={() => setError(null)} />}
      <Form layout="vertical">
        <Form.Item label="Install on">
          <TargetPicker value={targets} onChange={setTargets} />
        </Form.Item>
        <Space wrap size={16} align="start">
          <Form.Item label={<HelpLabel tip="A maintenance window: no VM starts the install before this time. Leave empty to start as soon as possible (after approval, if approval is required). Times are in your local time.">Start not before</HelpLabel>}
            extra={`Your local time (${Intl.DateTimeFormat().resolvedOptions().timeZone || 'browser time zone'}).`}>
            <DatePicker showTime={{ format: 'HH:mm' }} format="YYYY-MM-DD HH:mm" value={notBefore} onChange={setNotBefore}
              placeholder="As soon as possible" disabledDate={(d) => d && d.isBefore(dayjs().startOf('day'))} style={{ width: 220 }} />
          </Form.Item>
          <Form.Item label={<HelpLabel tip="An install still running after this long is stopped and marked Timed out.">Stop after</HelpLabel>}>
            <InputNumber min={5} max={360} value={timeout} onChange={setTimeoutMin} addonAfter="minutes" style={{ width: 160 }} />
          </Form.Item>
        </Space>
      </Form>
      <TargetPreview targets={targets} linux={previewLinux} windows={previewWindows} onCount={setCount} />
      <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0 }}>
        If approvals are required (Settings), the install waits until an admin approves it on the Approvals page.
      </Typography.Paragraph>
    </Modal>
  )
}
