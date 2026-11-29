import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Checkbox, Collapse, Form, Input, Modal, Space, Steps, Tabs, Tooltip, Typography } from 'antd'
import { CheckCircleFilled, CloseCircleFilled, LoadingOutlined } from '@ant-design/icons'
import { api } from '../api'
import { buildCommands } from './InstallCommands'

/**
 * Install the agent on one VM: push it through VMware Tools with a guest login (used once, never stored),
 * or get a one-time command to run on the VM.
 */
export default function InstallAgentModal({ vm, onClose, onDone }) {
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const [job, setJob] = useState(null)
  const [cmd, setCmd] = useState(null)
  const [busy, setBusy] = useState(false)
  const timer = useRef(null)
  const windows = vm.os_family === 'windows'

  useEffect(() => () => clearInterval(timer.current), [])

  const poll = (id) => {
    timer.current = setInterval(async () => {
      try {
        const j = await api.get(`/api/push-jobs/${id}`)
        setJob(j)
        if (j.status === 'succeeded' || j.status === 'failed') {
          clearInterval(timer.current)
          if (j.status === 'succeeded') onDone?.()
        }
      } catch {
        clearInterval(timer.current)
      }
    }, 1500)
  }

  const [lastLogin, setLastLogin] = useState(null)
  const push = async (override) => {
    const values = override || await form.validateFields()
    setBusy(true)
    try {
      const j = await api.post(`/api/vms/${vm.id}/push`, { ...values, pin: values.pin !== false })
      setLastLogin({ username: values.username })
      form.resetFields() // drop the password from the page as soon as it has been sent
      setJob(j)
      poll(j.id)
    } catch (e) {
      message.error(e.message)
    } finally {
      setBusy(false)
    }
  }

  const getCommand = async () => {
    setBusy(true)
    try {
      setCmd(await api.post(`/api/vms/${vm.id}/install-command`))
    } catch (e) {
      message.error(e.message)
    } finally {
      setBusy(false)
    }
  }

  const running = job && (job.status === 'queued' || job.status === 'running')
  const pushTab = job ? (
    <>
      <Steps direction="vertical" size="small" current={job.steps.length}
        items={[
          ...job.steps.map((s) => ({ title: !s.ok && job.help ? 'Installation failed: see why below' : s.message, status: s.ok ? 'finish' : 'error', icon: s.ok ? <CheckCircleFilled /> : <CloseCircleFilled /> })),
          ...(running ? [{ title: 'Working…', status: 'process', icon: <LoadingOutlined /> }] : []),
        ]} />
      {job.status === 'succeeded' && <Alert type="success" showIcon message="The agent is installed. Data appears on this VM's page within a minute." />}
      {job.status === 'failed' && (
        <>
          {job.help ? (
            <Alert type="error" showIcon style={{ marginBottom: 8 }} message={<b>{job.help.title}</b>}
              description={(
                <Space direction="vertical" size={6} style={{ width: '100%' }}>
                  <div><Typography.Text strong>Why: </Typography.Text>{job.help.why}</div>
                  <div>
                    <Typography.Text strong>How to fix:</Typography.Text>
                    <ol style={{ margin: '4px 0 0', paddingInlineStart: 20 }}>
                      {job.help.fix.map((f, i) => <li key={i}>{f}</li>)}
                    </ol>
                  </div>
                </Space>
              )} />
          ) : (
            <Alert type="error" showIcon message="Installation failed" description={job.error} style={{ marginBottom: 8 }} />
          )}
          {(job.help || job.output) && (
            <Collapse size="small" style={{ marginBottom: 12 }} items={[{
              key: 'raw', label: 'Technical details (exact error and installer output)',
              children: <pre style={{ maxHeight: 180, overflow: 'auto', fontSize: 12, margin: 0, whiteSpace: 'pre-wrap' }}>{[job.error, job.output].filter(Boolean).join('\n\n')}</pre>,
            }]} />
          )}
          <Space wrap>
            <Button type="primary" onClick={() => setJob(null)}>Try again</Button>
            {job.help?.retry_unpinned && job.pinned !== false && (
              <Tooltip title="Opens the login form with certificate pinning switched off. The agent will then trust whatever certificates this VM trusts, including those of HTTPS-inspection software.">
                <Button onClick={() => { setJob(null); setTimeout(() => form.setFieldsValue({ username: lastLogin?.username, pin: false }), 0) }}>
                  Try again without certificate pinning
                </Button>
              </Tooltip>
            )}
          </Space>
        </>
      )}
    </>
  ) : (
    <>
      <Typography.Paragraph type="secondary">
        vCentral copies the agent into the VM through VMware Tools and installs it. This works even if the VM's
        network is blocked. The login is used for this one installation only and is never saved.
      </Typography.Paragraph>
      {vm.tools_running === false || vm.tools_status === 'guestToolsNotRunning' ? (
        <Alert type="warning" showIcon message="VMware Tools is not running in this VM, so this method is not available. Use the command instead." />
      ) : (
        <Form form={form} layout="vertical" onFinish={push} autoComplete="off">
          <Form.Item name="username" label={windows ? 'Windows administrator account' : 'Linux account'}
            initialValue={windows ? 'Administrator' : 'root'}
            extra={windows ? 'A local or domain account in the Administrators group (e.g. Administrator or .\\admin).' : 'root, or a normal user that may use sudo (e.g. ubuntu): vCentral then installs with sudo using the same password.'}
            rules={[{ required: true }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item name="password" label="Password" rules={[{ required: true }]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="pin" valuePropName="checked" initialValue
            extra="Recommended. Switch off only when security software on the VM inspects HTTPS (the install then fails with a certificate error).">
            <Checkbox>Pin vCentral's certificate</Checkbox>
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={busy}>Install agent</Button>
        </Form>
      )}
    </>
  )

  const commands = cmd && buildCommands(cmd.token, cmd.fingerprint, cmd.server, false, cmd.task_key_fp)
  const commandTab = cmd ? (
    <>
      <Typography.Paragraph type="secondary">
        Run this on <b>{vm.name}</b> {windows ? 'in PowerShell opened with “Run as administrator”' : 'as a user with sudo'}.
        It works once, within {cmd.expires_in_hours} hours.
      </Typography.Paragraph>
      <Typography.Paragraph copyable={{ text: windows ? commands.windows : commands.linux }}>
        <code style={{ display: 'block', whiteSpace: 'pre-wrap', wordBreak: 'break-all', padding: 12, fontSize: 12 }}>
          {windows ? commands.windows : commands.linux}
        </code>
      </Typography.Paragraph>
    </>
  ) : (
    <>
      <Typography.Paragraph type="secondary">
        Get a one-time command to run on the VM yourself, for example if VMware Tools is not running or you prefer not
        to type a password here.
      </Typography.Paragraph>
      <Button onClick={getCommand} loading={busy}>Create install command</Button>
    </>
  )

  return (
    <Modal title={`Install the agent on ${vm.name}`} open width={720} onCancel={onClose} maskClosable={!running}
      footer={<Button onClick={onClose}>{job?.status === 'succeeded' ? 'Done' : 'Close'}</Button>}>
      <Tabs items={[
        { key: 'push', label: 'Install through VMware Tools', children: pushTab },
        { key: 'command', label: 'Run a command', children: commandTab },
      ]} />
    </Modal>
  )
}
