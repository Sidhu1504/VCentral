import { useEffect, useState } from 'react'
import { Alert, App, Button, Input, Modal, Select, Space, Tooltip, Typography } from 'antd'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons'
import Table from './ResizableTable'
import { HelpLabel } from './PageHeader'
import { api } from '../api'

const blank = () => ({ key: Math.random().toString(36).slice(2), cidr: '', name: '', gateway: '', dns: [], vlan: '', notes: '' })

/** Admins: the networks (subnets) vCentral manages, each with gateway, DNS and VLAN. */
export default function NetworksModal({ open, onClose, onSaved }) {
  const { message } = App.useApp()
  const [rows, setRows] = useState([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)

  useEffect(() => {
    if (!open) return
    setError(null)
    api.get('/api/network/networks').then((d) => setRows(d.items.map((n) => ({ ...blank(), ...n }))), (e) => setError(e.message))
  }, [open])

  const set = (key, field, value) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, [field]: value } : r)))
  const suggestGateway = (r) => {
    if (r.gateway || !/^\d+\.\d+\.\d+\.\d+\/\d+$/.test(r.cidr)) return
    const [ip] = r.cidr.split('/')
    const parts = ip.split('.').map(Number)
    set(r.key, 'gateway', `${parts[0]}.${parts[1]}.${parts[2]}.${parts[3] + 1}`)
  }
  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const items = rows.filter((r) => r.cidr.trim()).map(({ key, ...r }) => r) // eslint-disable-line no-unused-vars
      await api.put('/api/network/networks', { items })
      message.success('Networks saved')
      onSaved?.()
      onClose()
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal open={open} onCancel={onClose} onOk={save} okText="Save" confirmLoading={saving} width={1100} title="Networks" destroyOnClose>
      <Typography.Paragraph type="secondary">
        The subnets vCentral tracks addresses for. The gateway and DNS servers you enter are never offered as free
        addresses, even when they do not answer the network scan. Add a network here when you add a VLAN or an ESXi
        host on a new subnet; no restart is needed.
      </Typography.Paragraph>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Table size="small" rowKey="key" dataSource={rows} pagination={false} scroll={{ x: 1000 }}
        columns={[
          {
            title: <HelpLabel tip="Network in CIDR form, e.g. 192.168.15.0/24">Network</HelpLabel>, dataIndex: 'cidr', width: 190,
            render: (v, r) => <Input value={v} placeholder="192.168.15.0/24" onChange={(e) => set(r.key, 'cidr', e.target.value)} onBlur={() => suggestGateway(r)} />,
          },
          { title: 'Name', dataIndex: 'name', width: 160, render: (v, r) => <Input value={v} placeholder="e.g. Servers" maxLength={64} onChange={(e) => set(r.key, 'name', e.target.value)} /> },
          {
            title: <HelpLabel tip="The router address of this network (usually .1). Filled in as .1 when you type a new network; change it if yours differs.">Gateway</HelpLabel>, dataIndex: 'gateway', width: 160,
            render: (v, r) => <Input value={v} placeholder="192.168.15.1" onChange={(e) => set(r.key, 'gateway', e.target.value.trim())} />,
          },
          {
            title: <HelpLabel tip="DNS servers inside this network (optional, up to 4). Press Enter after each.">DNS servers</HelpLabel>, dataIndex: 'dns', width: 220,
            render: (v, r) => <Select mode="tags" value={v} open={false} tokenSeparators={[',', ' ']} style={{ width: '100%' }} placeholder="optional" onChange={(x) => set(r.key, 'dns', x.slice(0, 4))} />,
          },
          { title: 'VLAN', dataIndex: 'vlan', width: 90, render: (v, r) => <Input value={v} maxLength={16} onChange={(e) => set(r.key, 'vlan', e.target.value)} /> },
          { title: 'Notes', dataIndex: 'notes', render: (v, r) => <Input value={v} maxLength={255} onChange={(e) => set(r.key, 'notes', e.target.value)} /> },
          {
            title: '', key: 'del', width: 50,
            render: (_, r) => <Tooltip title="Remove this network (its addresses are no longer tracked)"><Button type="text" danger icon={<DeleteOutlined />} onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))} /></Tooltip>,
          },
        ]} />
      <Space style={{ marginTop: 12 }}>
        <Button icon={<PlusOutlined />} onClick={() => setRows((rs) => [...rs, blank()])}>Add network</Button>
      </Space>
    </Modal>
  )
}
