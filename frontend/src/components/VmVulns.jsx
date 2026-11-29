import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Alert, Button, Card, Collapse, Empty, Segmented, Space, Tag, Tooltip, Typography } from 'antd'
import { SafetyCertificateOutlined } from '@ant-design/icons'
import Table from './ResizableTable'
import { api } from '../api'
import { fmtAgo, fmtDate } from '../format'
import { KevTag, SEVERITY, SevTag, VulnDrawer } from '../pages/Vulnerabilities'
import PatchModal from './PatchModal'
import { useAuth } from '../auth'

/** Vulnerabilities and pending updates of one VM (from its agent's package list). */
export default function VmVulns({ vmId }) {
  const [params] = useSearchParams()
  const [status, setStatus] = useState('open')
  const [data, setData] = useState(null)
  const [vuln, setVuln] = useState(null)
  const [patching, setPatching] = useState(false)
  const [patchPkg, setPatchPkg] = useState(null)
  const { can } = useAuth()
  const ref = useRef(null)
  useEffect(() => {
    api.get(`/api/vms/${vmId}/vulns`, { status: status === 'fixable' ? 'open' : status }).then(setData, () => setData(null))
  }, [vmId, status])
  useEffect(() => {
    if (params.get('tab') === 'vulns' && ref.current) ref.current.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [params, data])
  if (!data) return null
  const findings = status === 'fixable' ? data.findings.filter((f) => f.fixed_version) : data.findings
  const counts = {}
  for (const f of findings) counts[f.severity] = (counts[f.severity] || 0) + 1
  const kev = findings.filter((f) => f.kev).length
  const upd = data.updates
  return (
    <div ref={ref}>
      <Card size="small"
        title={<Space><SafetyCertificateOutlined />Vulnerabilities</Space>}
        extra={<Space size={8}>{can('admin', 'operator') && data.has_agent && (
          <Tooltip title="Install security (or all) updates on this VM through its agent">
            <Button size="small" type="primary" onClick={() => setPatching(true)}>Install updates</Button>
          </Tooltip>
        )}<Segmented size="small" value={status} onChange={setStatus} options={[
          { value: 'open', label: 'Open' },
          { value: 'fixable', label: <Tooltip title="Open findings that already have a fixed version: installing updates removes them">Fixable</Tooltip> },
          { value: 'fixed', label: 'Fixed' }]} /></Space>}>
        {!data.has_agent ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Install the vCentral agent to see this VM's vulnerabilities." />
        ) : (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <Space wrap size={[8, 8]}>
              {['critical', 'high', 'medium', 'low', 'unknown'].map((k) => counts[k] > 0 && (
                <Tag key={k} color={SEVERITY[k].color}>{counts[k]} {SEVERITY[k].label.toLowerCase()}</Tag>
              ))}
              {kev > 0 && <Tag color="magenta">{kev} known exploited</Tag>}
              {findings.length === 0 && <Typography.Text type="secondary">{status === 'fixed' ? 'Nothing fixed yet.' : status === 'fixable' ? 'Nothing that an update would fix right now.' : 'No open vulnerabilities found.'}</Typography.Text>}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {data.coverage === 'windows-update' ? 'From Windows Update' : data.coverage ? `Advisory data: ${data.coverage}` : 'From the package manager'}
                {data.matched_at && <> · checked {fmtAgo(data.matched_at)}</>}
              </Typography.Text>
            </Space>
            {upd?.error && <Alert type="warning" showIcon message="The VM could not check for updates" description={upd.error} />}
            {findings.length > 0 && (
              <Table size="small" rowKey={(f) => `${f.package}|${f.vuln_id}`} dataSource={findings} scroll={{ x: 850 }}
                pagination={findings.length > 15 ? { pageSize: 15, size: 'small' } : false}
                onRow={(f) => ({ onClick: () => setVuln(f.vuln_id), style: { cursor: 'pointer' } })}
                columns={[
                  { title: 'Vulnerability', dataIndex: 'vuln_id', width: 250, render: (v, f) => <Space size={4} style={{ whiteSpace: 'nowrap' }}>{v}{f.kev && <KevTag />}</Space> },
                  { title: 'Severity', dataIndex: 'severity', width: 95, render: (s) => <SevTag severity={s} /> },
                  { title: 'Package / update', dataIndex: 'package', ellipsis: true },
                  { title: 'Installed', dataIndex: 'installed_version', width: 170, ellipsis: true, render: (v) => v || '—' },
                  {
                    title: status === 'fixed' ? 'Fixed' : 'Fixed in', key: 'fix', width: 170, ellipsis: true,
                    render: (_, f) => (status === 'fixed' ? <Tooltip title={fmtDate(f.fixed_at)}>{fmtAgo(f.fixed_at)}</Tooltip>
                      : f.fixed_version || <Typography.Text type="secondary">no fix yet</Typography.Text>),
                  },
                  ...(status !== 'fixed' && can('admin', 'operator') ? [{
                    title: '', key: 'fix', width: 90,
                    render: (_, f) => f.fixed_version && (
                      <Tooltip title={`Update only ${f.source === 'windows-update' ? f.vuln_id : f.package} on this VM`}>
                        <Button size="small" onClick={(e) => { e.stopPropagation(); setPatchPkg(f.source === 'windows-update' ? f.vuln_id : f.package) }}>Update</Button>
                      </Tooltip>
                    ),
                  }] : []),
                ]} />
            )}
            {upd && upd.items?.length > 0 && (
              <Collapse size="small" items={[{
                key: 'u',
                label: `Pending updates: ${upd.available} (${upd.security} security) · ${upd.manager}, checked ${fmtAgo(upd.checked_at)}`,
                children: (
                  <Table size="small" rowKey={(i, n) => `${i.name}-${n}`} dataSource={upd.items} pagination={upd.items.length > 20 ? { pageSize: 20, size: 'small' } : false}
                    columns={[
                      { title: 'Package / update', dataIndex: 'name', ellipsis: true, render: (v, i) => v || i.title },
                      { title: 'Installed', dataIndex: 'current_version', ellipsis: true, render: (v) => v || '—' },
                      { title: 'Available', dataIndex: 'available_version', ellipsis: true },
                      { title: 'Security', dataIndex: 'security', width: 120, render: (s, i) => (s ? <Tag color="error">{i.severity || 'security'}</Tag> : '') },
                    ]} />
                ),
              }]} />
            )}
            <Link to="/vulnerabilities">All vulnerabilities</Link>
          </Space>
        )}
      </Card>
      <VulnDrawer vulnId={vuln} onClose={() => setVuln(null)} />
      {patching && <PatchModal open vmIds={[vmId]} onClose={() => setPatching(false)} />}
      {patchPkg && <PatchModal open vmIds={[vmId]} packages={[patchPkg]} onClose={() => setPatchPkg(null)} />}
    </div>
  )
}
