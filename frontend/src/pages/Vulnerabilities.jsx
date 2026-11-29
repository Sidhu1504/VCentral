import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Alert, App, Badge, Button, Card, Col, Descriptions, Drawer, Empty, Input, Row, Segmented, Select, Skeleton, Space,
  Statistic, Switch, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import {
  AlertOutlined, BugOutlined, CheckCircleOutlined, CloudDownloadOutlined, ExportOutlined, FireOutlined, ReloadOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons'
import Table from '../components/ResizableTable'
import PatchModal from '../components/PatchModal'
import CveDrawer, { isCve } from '../components/CveDrawer'
import Chart, { axisStyle, baseOption, useViz } from '../components/Chart'
import PageHeader, { HelpLabel } from '../components/PageHeader'
import { api } from '../api'
import { useAuth } from '../auth'
import { fmtAgo, fmtDate } from '../format'

export const SEVERITY = {
  critical: { label: 'Critical', color: 'red', hex: '#d03b3b' },
  high: { label: 'High', color: 'volcano', hex: '#ec835a' },
  medium: { label: 'Medium', color: 'gold', hex: '#fab219' },
  low: { label: 'Low', color: 'blue', hex: '#2a78d6' },
  unknown: { label: 'Unknown', color: 'default', hex: '#a8a8a8' },
}
const SEV_KEYS = ['critical', 'high', 'medium', 'low', 'unknown']
const SOURCE = {
  osv: { label: 'Package advisory', tip: 'Installed package version matched against the distribution\'s security advisories (OSV.dev).' },
  'windows-update': { label: 'Windows Update', tip: 'A security update Windows Update reports as missing on this VM.' },
  'package-manager': { label: 'Package manager', tip: 'A security update the VM\'s own package manager (dnf / yum) reports as pending.' },
}
const fmtN = (n) => (n ?? 0).toLocaleString()

export function SevTag({ severity }) {
  const s = SEVERITY[severity] || SEVERITY.unknown
  return <Tag color={s.color} style={{ marginInlineEnd: 0 }}>{s.label}</Tag>
}

export function KevTag({ due }) {
  return (
    <Tooltip title={`On CISA's Known Exploited Vulnerabilities list: attackers are using it in the wild. Patch first.${due ? ` CISA due date: ${due}.` : ''}`}>
      <Tag color="magenta" icon={<FireOutlined />} style={{ marginInlineEnd: 0 }}>Exploited</Tag>
    </Tooltip>
  )
}

// -- one vulnerability -------------------------------------------------------------------------------

export function VulnDrawer({ vulnId, onClose }) {
  // A CVE gets the full CVE view (public details + where it is here); advisories and KBs get this one.
  if (isCve(vulnId)) return <CveDrawer cve={vulnId} onClose={onClose} />
  return <AdvisoryDrawer vulnId={vulnId} onClose={onClose} />
}

function AdvisoryDrawer({ vulnId, onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [cve, setCve] = useState(null)
  useEffect(() => {
    setData(null)
    setError(null)
    if (vulnId) api.get(`/api/vulns/item/${encodeURIComponent(vulnId)}`).then(setData, (e) => setError(e.message))
  }, [vulnId])
  const open = data?.hosts.filter((h) => h.status === 'open') || []
  return (
    <Drawer open={!!vulnId} onClose={onClose} width={Math.min(900, window.innerWidth)} destroyOnClose
      title={<Space wrap>{vulnId}{data && <SevTag severity={data.severity} />}{data?.kev?.length > 0 && <KevTag due={data.kev[0].due} />}</Space>}>
      {error && <Alert type="error" showIcon message={error} />}
      {!data && !error && <Skeleton active />}
      {data && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          {data.summary && <Typography.Paragraph style={{ margin: 0 }}>{data.summary}</Typography.Paragraph>}
          <Descriptions size="small" column={{ xs: 1, sm: 2 }} bordered>
            <Descriptions.Item label="Affected VMs">{open.length}</Descriptions.Item>
            <Descriptions.Item label={<HelpLabel tip="CVSS v3 base score from the advisory (0-10).">CVSS</HelpLabel>}>{data.cvss ?? '—'}</Descriptions.Item>
            <Descriptions.Item label={<HelpLabel tip="Click a CVE for its description, CVSS details, exploit likelihood and references.">CVEs</HelpLabel>} span={2}>
              {data.cves.length ? (
                <Space wrap size={[6, 6]}>
                  {data.cves.map((c) => <Tag key={c} color="processing" style={{ cursor: 'pointer' }} onClick={() => setCve(c)}>{c}</Tag>)}
                </Space>
              ) : '—'}
            </Descriptions.Item>
            <Descriptions.Item label="Advisory">{data.advisory_id || '—'}</Descriptions.Item>
            <Descriptions.Item label="Source"><Tooltip title={SOURCE[data.source]?.tip}>{SOURCE[data.source]?.label || data.source}</Tooltip></Descriptions.Item>
            {data.published && <Descriptions.Item label="Published">{fmtDate(data.published)}</Descriptions.Item>}
          </Descriptions>
          {data.kev.length > 0 && (
            <Alert type="error" showIcon icon={<FireOutlined />} message="Known to be exploited in the wild"
              description={data.kev.map((k) => `${k.cve}: ${k.name || ''} added to CISA KEV ${k.added || ''}, due ${k.due || '—'}${k.ransomware ? ' · used in ransomware campaigns' : ''}`).join('\n')} />
          )}
          <Space wrap>{data.links.map((l) => <Button key={l.url} size="small" href={l.url} target="_blank" rel="noreferrer" icon={<ExportOutlined />}>{l.label}</Button>)}</Space>
          <Table size="small" rowKey={(h) => `${h.vm_id}-${h.package}`} dataSource={data.hosts} pagination={data.hosts.length > 20 ? { pageSize: 20 } : false}
            columns={[
              { title: 'VM', dataIndex: 'vm_name', render: (v, h) => <Link to={`/vms/${h.vm_id}`}>{v}</Link> },
              { title: 'Package / update', dataIndex: 'package', ellipsis: true },
              { title: 'Installed', dataIndex: 'installed_version', render: (v) => v || '—' },
              { title: 'Fixed in', dataIndex: 'fixed_version', render: (v) => v || <Typography.Text type="secondary">no fix yet</Typography.Text> },
              {
                title: 'Status', dataIndex: 'status', width: 120,
                render: (s, h) => (s === 'open'
                  ? <Tag color="error">open</Tag>
                  : <Tooltip title={`Fixed ${fmtDate(h.fixed_at)}`}><Tag color="success">fixed</Tag></Tooltip>),
              },
            ]} />
        </Space>
      )}
      <CveDrawer cve={cve} onClose={() => setCve(null)} />
    </Drawer>
  )
}

// -- overview ----------------------------------------------------------------------------------------

function StatCard({ title, value, sub, subColor, icon, tone, tip }) {
  return (
    <Card size="small" style={{ height: '100%' }}>
      <Space style={{ width: '100%', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <Statistic title={tip ? <HelpLabel tip={tip}>{title}</HelpLabel> : title} value={value} formatter={(v) => fmtN(v)} />
        <span style={{ fontSize: 20, color: tone, background: `${tone}1a`, borderRadius: 8, padding: '6px 9px' }}>{icon}</span>
      </Space>
      <Typography.Text style={{ fontSize: 12, color: subColor }} type={subColor ? undefined : 'secondary'}>{sub}</Typography.Text>
    </Card>
  )
}

function SeverityBar({ counts, total }) {
  if (!total) return null
  return (
    <>
      <div style={{ display: 'flex', height: 12, borderRadius: 6, overflow: 'hidden', margin: '4px 0 12px' }}>
        {SEV_KEYS.map((k) => counts[k] > 0 && (
          <Tooltip key={k} title={`${SEVERITY[k].label}: ${fmtN(counts[k])}`}>
            <div style={{ width: `${(100 * counts[k]) / total}%`, minWidth: 3, background: SEVERITY[k].hex }} />
          </Tooltip>
        ))}
      </div>
      <Row gutter={[16, 8]}>
        {SEV_KEYS.map((k) => (
          <Col key={k} flex="1 1 150px">
            <Space style={{ width: '100%', justifyContent: 'space-between' }}>
              <Badge color={SEVERITY[k].hex} text={SEVERITY[k].label} />
              <Typography.Text strong style={{ fontVariantNumeric: 'tabular-nums' }}>{fmtN(counts[k])}</Typography.Text>
            </Space>
          </Col>
        ))}
      </Row>
    </>
  )
}

function Trend({ points }) {
  const viz = useViz()
  const option = useMemo(() => ({
    ...baseOption(viz),
    grid: { left: 8, right: 16, top: 36, bottom: 8, containLabel: true },
    tooltip: { ...baseOption(viz).tooltip, trigger: 'axis' },
    xAxis: { type: 'category', data: points.map((p) => p.day.slice(5)), ...axisStyle(viz), splitLine: { show: false } },
    yAxis: { type: 'value', ...axisStyle(viz) },
    series: [
      { name: 'Open findings', type: 'line', data: points.map((p) => p.total), showSymbol: points.length < 3, smooth: false,
        lineStyle: { color: viz.series[0], width: 2 }, itemStyle: { color: viz.series[0] }, areaStyle: { color: viz.series[0], opacity: 0.08 } },
      { name: 'Critical + high', type: 'line', data: points.map((p) => (p.critical || 0) + (p.high || 0)), showSymbol: points.length < 3,
        lineStyle: { color: SEVERITY.critical.hex, width: 2 }, itemStyle: { color: SEVERITY.critical.hex } },
    ],
  }), [points, viz])
  if (points.length < 2) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="The trend fills in day by day (one point per day)." />
  }
  return <Chart option={option} height={240} />
}

function Overview({ onOpenVuln, goTab }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    const load = () => api.get('/api/vulns/overview').then(setData, (e) => setError(e.message))
    load()
    const t = setInterval(load, 60000)
    return () => clearInterval(t)
  }, [])
  if (error) return <Alert type="error" showIcon message={error} />
  if (!data) return <Skeleton active />
  const fixPct = data.open ? Math.round((100 * data.fix_available) / data.open) : 0
  if (!data.open && !data.hosts_matched) {
    return (
      <Card>
        <Empty description={(
          <Space direction="vertical" size={4}>
            <Typography.Text strong>No vulnerability data yet</Typography.Text>
            <Typography.Text type="secondary">
              vCentral downloads advisory data within a few minutes of starting, then checks every VM with an agent against it.
              VMs need agent 0.7.0 or later for full coverage (Agents → Update outdated agents).
            </Typography.Text>
            <Button onClick={() => goTab('sources')}>See data sources</Button>
          </Space>
        )} />
      </Card>
    )
  }
  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} xl={6}><StatCard title="Open findings" value={data.open} icon={<BugOutlined />} tone="#2a78d6"
          tip="One finding = one vulnerability in one package on one VM."
          sub={`${fmtN(data.hosts_affected)} VMs · ${fmtN(data.packages_affected)} packages`} /></Col>
        <Col xs={24} sm={12} xl={6}><StatCard title="Critical" value={data.by_severity.critical} icon={<AlertOutlined />} tone={SEVERITY.critical.hex}
          sub={`${fmtN(data.by_severity.high)} high`} subColor={SEVERITY.high.hex} /></Col>
        <Col xs={24} sm={12} xl={6}><StatCard title="Known exploited" value={data.kev} icon={<FireOutlined />} tone="#c41d7f"
          tip="Findings whose CVE is on CISA's Known Exploited Vulnerabilities list: actively used by attackers. Fix these first."
          sub={data.kev_past_due ? `${fmtN(data.kev_past_due)} past CISA due date` : 'none past CISA due date'} subColor={data.kev_past_due ? SEVERITY.critical.hex : undefined} /></Col>
        <Col xs={24} sm={12} xl={6}><StatCard title="Fixed, last 30 days" value={data.fixed_30d} icon={<CheckCircleOutlined />} tone="#0ca30c"
          tip="Findings that disappeared because the package was updated (or the update installed)."
          sub={`${fmtN(data.fixed_7d)} in the last 7 days`} subColor="#0ca30c" /></Col>
      </Row>
      <Row gutter={[16, 16]}>
        <Col xs={24} xl={15}>
          <Card size="small" title="Open findings by severity" style={{ height: '100%' }}>
            <SeverityBar counts={data.by_severity} total={data.open} />
            <Typography.Paragraph type="secondary" style={{ margin: '12px 0' }}>
              {fmtN(data.fix_available)} of {fmtN(data.open)} open findings ({fixPct}%) have a fixed version available.
              {' '}{data.updates.hosts_reporting > 0 && <>VMs report {fmtN(data.updates.available)} pending updates, {fmtN(data.updates.security)} of them security updates.</>}
            </Typography.Paragraph>
            <Typography.Text strong>Open findings, last 30 days</Typography.Text>
            <Trend points={data.trend} />
          </Card>
        </Col>
        <Col xs={24} xl={9}>
          <Card size="small" title="Most at-risk VMs" style={{ height: '100%' }} extra={<Button type="link" size="small" onClick={() => goTab('hosts')}>All VMs</Button>}>
            {data.top_hosts.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No open findings" />}
            {data.top_hosts.map((h) => (
              <div key={h.vm_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
                <Space size={6} wrap>
                  <Link to={`/vms/${h.vm_id}?tab=vulns`}><Typography.Text strong>{h.name}</Typography.Text></Link>
                  {h.kev > 0 && <KevTag />}
                </Space>
                <Space size={14}>
                  <Tooltip title="Critical"><span style={{ color: SEVERITY.critical.hex, fontWeight: 600 }}>{fmtN(h.critical)}</span></Tooltip>
                  <Tooltip title="High"><span style={{ color: SEVERITY.high.hex, fontWeight: 600 }}>{fmtN(h.high)}</span></Tooltip>
                  <Tooltip title="All open findings"><Typography.Text type="secondary">{fmtN(h.total)}</Typography.Text></Tooltip>
                </Space>
              </div>
            ))}
          </Card>
        </Col>
      </Row>
      <Card size="small" title="Most affected packages" extra={<Button type="link" size="small" onClick={() => goTab('packages')}>All packages</Button>}>
        <Row gutter={[24, 0]}>
          {data.top_packages.map((p) => (
            <Col xs={24} md={12} key={p.package}>
              <div style={{ display: 'flex', justifyContent: 'space-between', padding: '8px 0', borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
                <Space><SevTag severity={p.severity} /><Typography.Text strong>{p.package}</Typography.Text></Space>
                <Typography.Text type="secondary">{fmtN(p.findings)} findings · {fmtN(p.hosts)} VMs</Typography.Text>
              </div>
            </Col>
          ))}
        </Row>
        {data.top_packages.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} />}
      </Card>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        Advisory data updated {data.data_updated_at ? fmtAgo(data.data_updated_at) : 'not yet'} · {data.hosts_matched} of {data.hosts_with_agent} VMs with an agent checked.
        VMs without an agent are not covered.
      </Typography.Text>
    </Space>
  )
}

// -- vulnerabilities list ----------------------------------------------------------------------------

function VulnList({ onOpenVuln }) {
  const { message } = App.useApp()
  const [params, setParams] = useSearchParams()
  const [data, setData] = useState({ items: [], total: 0 })
  const [loading, setLoading] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const f = {
    search: params.get('q') || '', severity: params.get('severity') || 'all', kev: params.get('kev') === '1',
    fix: params.get('fix') || undefined, source: params.get('source') || undefined,
  }
  const set = (k, v) => {
    const next = new URLSearchParams(params)
    v && v !== 'all' ? next.set(k, v) : next.delete(k)
    setParams(next, { replace: true })
    setPage(1)
  }
  useEffect(() => {
    setLoading(true)
    api.get('/api/vulns/list', {
      search: f.search || undefined, severity: f.severity === 'all' ? undefined : f.severity, kev: f.kev || undefined,
      fix: f.fix, source: f.source, page, page_size: pageSize,
    }).then(setData, (e) => message.error(e.message)).finally(() => setLoading(false))
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, page, pageSize])
  return (
    <Card size="small">
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="CVE, advisory, KB or package" style={{ width: 260 }} defaultValue={f.search} onSearch={(v) => set('q', v)} />
        <Segmented value={f.severity} onChange={(v) => set('severity', v)}
          options={[{ value: 'all', label: 'All' }, ...SEV_KEYS.map((k) => ({ value: k, label: SEVERITY[k].label }))]} />
        <Tooltip title="Only CVEs on CISA's Known Exploited Vulnerabilities list">
          <Space size={6}><Switch size="small" checked={f.kev} onChange={(v) => set('kev', v ? '1' : null)} />Exploited only</Space>
        </Tooltip>
        <Select allowClear placeholder="Fix" style={{ width: 150 }} value={f.fix} onChange={(v) => set('fix', v)}
          options={[{ value: 'available', label: 'Fix available' }, { value: 'none', label: 'No fix yet' }]} />
        <Select allowClear placeholder="Source" style={{ width: 170 }} value={f.source} onChange={(v) => set('source', v)}
          options={Object.entries(SOURCE).map(([k, v]) => ({ value: k, label: v.label }))} />
      </Space>
      <Table rowKey="vuln_id" size="small" loading={loading} dataSource={data.items} scroll={{ x: 1100 }}
        onRow={(r) => ({ onClick: () => onOpenVuln(r.vuln_id), style: { cursor: 'pointer' } })}
        pagination={{ current: page, pageSize, total: data.total, showSizeChanger: true, pageSizeOptions: [25, 50, 100, 200],
          onChange: (p, s) => { setPage(p); setPageSize(s) }, showTotal: (t) => `${fmtN(t)} vulnerabilities` }}
        locale={{ emptyText: isCve(f.search.trim()) ? (
          <Space direction="vertical">
            <span>No VM here has {f.search.trim().toUpperCase()} open.</span>
            <Button onClick={() => onOpenVuln(f.search.trim().toUpperCase())}>Look up {f.search.trim().toUpperCase()} anyway</Button>
          </Space>
        ) : 'No open vulnerabilities match these filters.' }}
        columns={[
          {
            title: 'Vulnerability', dataIndex: 'vuln_id', width: 380,
            render: (v, r) => (
              <Space direction="vertical" size={0} style={{ maxWidth: 360 }}>
                <Typography.Link strong>{v}</Typography.Link>
                {r.title && <Typography.Text type="secondary" ellipsis={{ tooltip: r.title }} style={{ fontSize: 12, maxWidth: 360 }}>{r.title}</Typography.Text>}
              </Space>
            ),
          },
          { title: 'Severity', dataIndex: 'severity', width: 100, render: (s) => <SevTag severity={s} /> },
          { title: <HelpLabel tip="On CISA's Known Exploited Vulnerabilities list">Exploited</HelpLabel>, dataIndex: 'kev', width: 120, render: (k, r) => (k ? <KevTag due={r.kev_due} /> : '') },
          { title: 'VMs', dataIndex: 'hosts', width: 70, align: 'right' },
          { title: 'Packages', dataIndex: 'packages', width: 220, ellipsis: true, render: (p) => p.join(', ') },
          { title: 'Fix', dataIndex: 'fix_available', width: 110, render: (v) => (v ? <Tag color="success">available</Tag> : <Tag>not yet</Tag>) },
          { title: 'Source', dataIndex: 'source', width: 150, render: (s) => <Tooltip title={SOURCE[s]?.tip}>{SOURCE[s]?.label || s}</Tooltip> },
          { title: 'First seen', dataIndex: 'first_seen', width: 120, render: (v) => <Tooltip title={fmtDate(v)}>{fmtAgo(v)}</Tooltip> },
        ]} />
    </Card>
  )
}

// -- hosts / packages ----------------------------------------------------------------------------------

function Hosts() {
  const { can } = useAuth()
  const [data, setData] = useState(null)
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState([])
  const [patching, setPatching] = useState(false)
  useEffect(() => { api.get('/api/vulns/hosts').then((d) => setData(d.items)) }, [])
  const rows = (data || []).filter((h) => !search || h.name.toLowerCase().includes(search.toLowerCase()))
  const num = (k, color) => ({ title: SEVERITY[k].label, dataIndex: k, width: 90, align: 'right', sorter: (a, b) => a[k] - b[k],
    render: (v) => (v ? <span style={{ color, fontWeight: 600 }}>{fmtN(v)}</span> : <Typography.Text type="secondary">0</Typography.Text>) })
  return (
    <Card size="small"
      extra={(
        <Space wrap>
          {can('admin', 'operator') && (
            <Tooltip title="Install security (or all) updates on the selected VMs through their agents, with approval and an optional maintenance window.">
              <Button type="primary" disabled={!selected.length} onClick={() => setPatching(true)}>
                Install updates{selected.length ? ` (${selected.length})` : ''}
              </Button>
            </Tooltip>
          )}
          <Input.Search allowClear placeholder="Find a VM" style={{ width: 220 }} onChange={(e) => setSearch(e.target.value)} />
        </Space>
      )}
      title={<Typography.Text type="secondary">VMs with a vCentral agent. Tick VMs to patch them; click a VM for its full list.</Typography.Text>}>
      {patching && <PatchModal open vmIds={selected} onClose={() => setPatching(false)} />}
      <Table rowKey="vm_id" size="small" loading={!data} dataSource={rows} scroll={{ x: 1200 }} pagination={{ pageSize: 50, hideOnSinglePage: true }}
        rowSelection={can('admin', 'operator') ? { selectedRowKeys: selected, onChange: setSelected, preserveSelectedRowKeys: true } : undefined}
        columns={[
          { title: 'VM', dataIndex: 'name', width: 220, sorter: (a, b) => a.name.localeCompare(b.name), render: (v, h) => <Link to={`/vms/${h.vm_id}?tab=vulns`}>{v}</Link> },
          { title: <HelpLabel tip="Where the findings for this VM come from. 'Package manager only' means advisory data does not cover this Linux release, so only updates the VM itself flags as security count.">Coverage</HelpLabel>, dataIndex: 'coverage', width: 190, ellipsis: true,
            render: (v) => (v === 'windows-update' ? 'Windows Update' : v) },
          num('critical', SEVERITY.critical.hex), num('high', SEVERITY.high.hex), num('medium', '#b07d00'), num('low', SEVERITY.low.hex),
          { title: 'Exploited', dataIndex: 'kev', width: 100, align: 'right', sorter: (a, b) => a.kev - b.kev, render: (v) => (v ? <Tag color="magenta">{v}</Tag> : '') },
          { title: <HelpLabel tip="Findings for which a fixed package version / update exists">Fixable</HelpLabel>, dataIndex: 'fixable', width: 90, align: 'right' },
          {
            title: <HelpLabel tip="Updates the VM's package manager / Windows Update reports as pending (security ones in brackets).">Pending updates</HelpLabel>, key: 'u', width: 160,
            render: (_, h) => (!h.updates ? <Tooltip title="This agent does not report updates yet (needs agent 0.7.0)."><Typography.Text type="secondary">—</Typography.Text></Tooltip>
              : h.updates.error ? <Tooltip title={h.updates.error}><Tag color="warning">check failed</Tag></Tooltip>
                : <Tooltip title={`${h.updates.manager}, checked ${fmtAgo(h.updates.checked_at)}`}>{fmtN(h.updates.available)} ({fmtN(h.updates.security)} security)</Tooltip>),
          },
          { title: 'Checked', dataIndex: 'matched_at', width: 120, render: (v) => (v ? <Tooltip title={fmtDate(v)}>{fmtAgo(v)}</Tooltip> : 'not yet') },
        ]} />
    </Card>
  )
}

function Packages() {
  const { can } = useAuth()
  const [patch, setPatch] = useState(null)
  const [data, setData] = useState(null)
  const [search, setSearch] = useState('')
  useEffect(() => { api.get('/api/vulns/packages').then((d) => setData(d.items)) }, [])
  const rows = (data || []).filter((p) => !search || p.package.toLowerCase().includes(search.toLowerCase()))
  return (
    <Card size="small" extra={<Input.Search allowClear placeholder="Find a package" style={{ width: 220 }} onChange={(e) => setSearch(e.target.value)} />}
      title={<Typography.Text type="secondary">Packages (and Windows updates) with open vulnerabilities. Updating one package often fixes many findings.</Typography.Text>}>
      <Table rowKey="package" size="small" loading={!data} dataSource={rows} scroll={{ x: 900 }} pagination={{ pageSize: 50, hideOnSinglePage: true }}
        columns={[
          { title: 'Package', dataIndex: 'package', width: 320, ellipsis: true, render: (v, p) => <Space>{v}{p.kev && <KevTag />}</Space> },
          { title: 'Worst severity', dataIndex: 'severity', width: 130, render: (s) => <SevTag severity={s} /> },
          { title: 'Vulnerabilities', dataIndex: 'vulns', width: 130, align: 'right', sorter: (a, b) => a.vulns - b.vulns },
          { title: 'VMs', dataIndex: 'hosts', width: 90, align: 'right', sorter: (a, b) => a.hosts - b.hosts, defaultSortOrder: 'descend' },
          { title: 'Findings', dataIndex: 'findings', width: 100, align: 'right', sorter: (a, b) => a.findings - b.findings },
          { title: <HelpLabel tip="Highest fixed version seen across advisories; update to at least this.">Fixed in</HelpLabel>, dataIndex: 'fixed_version', ellipsis: true, render: (v) => v || '—' },
          ...(can('admin', 'operator') ? [{
            title: '', key: 'u', width: 150,
            render: (_, p) => p.fixed_version && p.source !== 'windows-update' && (
              <Tooltip title={`Update ${p.package} on every VM that has this vulnerable package (${p.vm_ids.length})`}>
                <Button size="small" onClick={() => setPatch(p)}>Update on {p.vm_ids.length} VM{p.vm_ids.length > 1 ? 's' : ''}</Button>
              </Tooltip>
            ),
          }] : []),
        ]} />
      {patch && <PatchModal open vmIds={patch.vm_ids} packages={[patch.package]} onClose={() => setPatch(null)} />}
    </Card>
  )
}

// -- data sources --------------------------------------------------------------------------------------

function Sources() {
  const { can } = useAuth()
  const { message } = App.useApp()
  const [data, setData] = useState(null)
  const load = useCallback(() => api.get('/api/vulns/sources').then(setData), [])
  useEffect(() => { load() }, [load])
  if (!data) return <Skeleton active />
  const families = Object.entries(data.families || {})
  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Card size="small" title="How it works">
        <Typography.Paragraph style={{ margin: 0 }}>
          Nothing scans your VMs. Each vCentral agent already sends its installed packages and pending updates every hour.
          Once a day vCentral downloads public advisory data (OSV.dev for Ubuntu, Debian, AlmaLinux, Rocky Linux and Red Hat;
          CISA's Known Exploited Vulnerabilities list), only for the Linux releases your VMs run, and matches the package
          versions against it. Windows VMs report the security updates Windows Update says are missing, with their CVEs and
          Microsoft severity. Findings that disappear after patching are counted as fixed.
        </Typography.Paragraph>
      </Card>
      {data.agents_without_new_data > 0 && (
        <Alert type="warning" showIcon message={`${data.agents_without_new_data} agents run a version older than 0.7.0`}
          description="They report packages but not their source package, OS release or pending updates, so many vulnerabilities are missed. Update them on the Agents page (Update outdated agents)." />
      )}
      {data.unsupported?.length > 0 && (
        <Alert type="info" showIcon message="Linux releases without advisory data"
          description={`${data.unsupported.join(', ')}: only security updates their package manager reports are counted.`} />
      )}
      <Card size="small" title="Advisory data"
        extra={can('admin') && (
          <Tooltip title="Download the latest advisory data now instead of waiting for the daily refresh.">
            <Button size="small" icon={<CloudDownloadOutlined />} onClick={async () => {
              try { message.success((await api.post('/api/vulns/sources/refresh')).message); load() } catch (e) { message.error(e.message) }
            }}>Refresh now</Button>
          </Tooltip>
        )}>
        <Descriptions size="small" column={{ xs: 1, md: 3 }} style={{ marginBottom: 12 }}>
          <Descriptions.Item label="Last run">{data.updated_at ? `${fmtDate(data.updated_at)} (${fmtAgo(data.updated_at)})` : 'not yet'}</Descriptions.Item>
          <Descriptions.Item label="CISA KEV">{data.kev?.error ? <Tooltip title={data.kev.error}><Tag color="error">failed</Tag></Tooltip> : `${fmtN(data.kev?.count)} CVEs`}</Descriptions.Item>
          <Descriptions.Item label="Refresh">{data.refresh_requested ? <Tag color="processing">requested</Tag> : 'daily'}</Descriptions.Item>
        </Descriptions>
        <Table size="small" rowKey={(r) => r[0]} pagination={false} dataSource={families}
          locale={{ emptyText: 'No Linux advisory data downloaded yet.' }}
          columns={[
            { title: 'Distribution', key: 'f', render: (_, [f]) => <Typography.Text strong>{f}</Typography.Text> },
            { title: 'Releases', key: 'p', render: (_, [, s]) => (s.prefixes || []).join(', ') || '—' },
            { title: 'Advisories kept', key: 'a', align: 'right', render: (_, [, s]) => fmtN(s.advisories) },
            { title: 'Imported', key: 'i', render: (_, [, s]) => (s.imported_at ? <Tooltip title={fmtDate(s.imported_at)}>{fmtAgo(s.imported_at)}</Tooltip> : '—') },
            { title: 'Status', key: 's', render: (_, [, s]) => (s.error ? <Tooltip title={s.error}><Tag color="error">failed</Tag></Tooltip> : <Tag color="success">ok</Tag>) },
          ]} />
      </Card>
      <Card size="small" title="Coverage by operating system">
        <Table size="small" rowKey="system" pagination={false} dataSource={data.coverage || []}
          columns={[{ title: 'Operating system', dataIndex: 'system' }, { title: 'VMs with agent', dataIndex: 'vms', align: 'right', width: 160 }]} />
      </Card>
    </Space>
  )
}

export default function Vulnerabilities() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') || 'overview'
  const [vuln, setVuln] = useState(null)
  const goTab = (k) => setParams({ tab: k })
  return (
    <>
      <PageHeader title={<Space><SafetyCertificateOutlined />Vulnerabilities</Space>}
        description="Known vulnerabilities (CVEs) in the packages and missing updates of every VM with a vCentral agent, with severity, known-exploited status and fixed versions. Built from what agents report: no scanning."
        extra={<Tooltip title="Reload this page's data"><Button icon={<ReloadOutlined />} onClick={() => window.location.reload()} /></Tooltip>} />
      <Tabs activeKey={tab} onChange={goTab} destroyInactiveTabPane items={[
        { key: 'overview', label: 'Overview', children: <Overview onOpenVuln={setVuln} goTab={goTab} /> },
        { key: 'list', label: 'Vulnerabilities', children: <VulnList onOpenVuln={setVuln} /> },
        { key: 'hosts', label: 'VMs', children: <Hosts /> },
        { key: 'packages', label: 'Packages', children: <Packages /> },
        { key: 'sources', label: 'Data sources', children: <Sources /> },
      ]} />
      <VulnDrawer vulnId={vuln} onClose={() => setVuln(null)} />
    </>
  )
}
