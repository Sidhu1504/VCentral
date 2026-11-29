import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Alert, Card, Col, Empty, Progress, Row, Segmented, Skeleton, Space, Statistic, Tabs, Tag, Tooltip, Typography } from 'antd'
import { ArrowDownOutlined, ArrowUpOutlined, PauseCircleOutlined } from '@ant-design/icons'
import Table from '../components/ResizableTable'
import Chart, { axisStyle, baseOption, useViz } from '../components/Chart'
import PageHeader, { HelpLabel } from '../components/PageHeader'
import { api } from '../api'

const FAMILY = { linux: 'Linux', windows: 'Windows', bsd: 'FreeBSD / pfSense', other: 'Other' }
const FINDING = {
  over: { label: 'Over-utilised', color: 'red', icon: <ArrowUpOutlined /> },
  under: { label: 'Under-utilised', color: 'blue', icon: <ArrowDownOutlined /> },
  idle: { label: 'Idle', color: 'default', icon: <PauseCircleOutlined /> },
  ok: { label: 'Right-sized', color: 'success' },
}

function Donut({ data, onClick }) {
  const viz = useViz()
  const colors = [...viz.series, '#a8a8a8', '#8e6bd6', '#d6a21e']
  const option = useMemo(() => ({
    ...baseOption(viz),
    legend: { ...baseOption(viz).legend, bottom: 0, top: 'auto' },
    tooltip: { ...baseOption(viz).tooltip, trigger: 'item', formatter: '{b}: {c} ({d}%)' },
    series: [{
      type: 'pie', radius: ['48%', '72%'], center: ['50%', '45%'], avoidLabelOverlap: true, label: { show: false },
      itemStyle: { borderColor: viz.surface, borderWidth: 2 },
      data: data.filter((d) => d.value > 0).map((d, i) => ({ ...d, itemStyle: { color: d.color || colors[i % colors.length] } })),
    }],
  }), [data, viz])
  return <div onClick={onClick}><Chart option={option} height={230} /></div>
}

function Bars({ rows, label, value }) {
  const viz = useViz()
  const top = rows.slice(0, 12).reverse()
  const option = useMemo(() => ({
    ...baseOption(viz),
    grid: { left: 8, right: 24, top: 8, bottom: 8, containLabel: true },
    tooltip: { ...baseOption(viz).tooltip, trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'value', ...axisStyle(viz), minInterval: 1 },
    yAxis: { type: 'category', data: top.map((r) => r[label]), ...axisStyle(viz), axisLabel: { color: viz.textSecondary, width: 200, overflow: 'truncate' } },
    series: [{ type: 'bar', data: top.map((r) => r[value]), itemStyle: { color: viz.series[0], borderRadius: [0, 3, 3, 0] }, barMaxWidth: 18 }],
  }), [rows, label, value, viz])
  return <Chart option={option} height={Math.max(160, top.length * 26 + 30)} />
}

function Stat({ title, value, tip, to, suffix }) {
  const navigate = useNavigate()
  return (
    <Card size="small" hoverable={!!to} onClick={to ? () => navigate(to) : undefined} style={{ height: '100%' }}>
      <Statistic title={tip ? <HelpLabel tip={tip}>{title}</HelpLabel> : title} value={value} suffix={suffix} />
    </Card>
  )
}

function Fleet() {
  const [f, setF] = useState(null)
  const [error, setError] = useState(null)
  const navigate = useNavigate()
  useEffect(() => { api.get('/api/insights/fleet').then(setF, (e) => setError(e.message)) }, [])
  if (error) return <Alert type="error" showIcon message={error} />
  if (!f) return <Skeleton active />
  const a = f.agents
  const coverage = f.power.on ? Math.round((100 * (a.online + a.stopped)) / Math.max(1, f.power.on)) : 0
  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Row gutter={[12, 12]}>
        <Col xs={12} md={6} xl={3}><Stat title="VMs" value={f.total} to="/vms" /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="Running" value={f.power.on} to="/vms?power=poweredOn" /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="Powered off" value={f.power.off + f.power.suspended} to="/vms?power=poweredOff" /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="Templates" value={f.templates} tip="VM templates in vCenter (not counted as VMs)." /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="vCPU (running)" value={f.resources.vcpu_on} tip={`${f.resources.vcpu} vCPU across all VMs`} /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="RAM" value={f.resources.ram_gb} suffix="GB" tip="Configured memory of all VMs" /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="Storage" value={f.resources.storage_gb} suffix="GB" tip="Storage used (committed) by all VMs" /></Col>
        <Col xs={12} md={6} xl={3}><Stat title="New in 30 days" value={f.created["30d"]} tip={`${f.created["7d"]} in the last 7 days`} to="/vms?created_days=30" /></Col>
      </Row>
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={8}>
          <Card size="small" title="Operating system families" style={{ height: '100%' }}>
            <Donut data={Object.entries(f.family).map(([k, v]) => ({ name: FAMILY[k] || k, value: v }))} />
          </Card>
        </Col>
        <Col xs={24} lg={8}>
          <Card size="small" title={<HelpLabel tip="Agents of running VMs: reporting, or installed but silent (service stopped, VM asleep or network blocked).">Agents</HelpLabel>} style={{ height: '100%' }}>
            <Donut data={[
              { name: 'Reporting', value: a.online, color: '#0ca30c' },
              { name: 'Installed, not reporting', value: a.stopped, color: '#ec835a' },
              { name: 'Installed, VM off', value: a.vm_off, color: '#a8a8a8' },
              { name: 'No agent (VM running)', value: a.missing_on, color: '#d03b3b' },
              { name: 'No agent (VM off)', value: a.missing_off, color: '#dadada' },
            ]} />
          </Card>
        </Col>
        <Col xs={24} lg={8}>
          <Card size="small" title="Agent health" style={{ height: '100%' }}>
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              <div>
                <Typography.Text type="secondary">Running VMs with an agent</Typography.Text>
                <Progress percent={coverage} strokeColor="#2a78d6" />
              </div>
              <Space wrap>
                <Tooltip title="Open the agents that stopped reporting"><Tag color="orange" style={{ cursor: 'pointer' }} onClick={() => navigate('/agents?state=offline')}>{a.stopped} not reporting</Tag></Tooltip>
                <Tooltip title="Running VMs without an agent"><Tag color="red" style={{ cursor: 'pointer' }} onClick={() => navigate('/onboarding')}>{a.missing_on} running without agent</Tag></Tooltip>
                <Tooltip title={`Older than ${a.latest || 'the current version'}`}><Tag color="gold">{a.outdated} outdated</Tag></Tooltip>
              </Space>
              <Typography.Text type="secondary">Versions</Typography.Text>
              <Space wrap>{a.versions.map((v) => <Tag key={v.version}>{v.version}: {v.count}</Tag>)}</Space>
              <Typography.Text type="secondary">VMware Tools</Typography.Text>
              <Space wrap>
                {Object.entries(f.tools).map(([k, v]) => <Tag key={k} color={k === 'running' ? 'success' : k === 'off' ? 'default' : 'warning'}>{k.replace('_', ' ')}: {v}</Tag>)}
              </Space>
            </Space>
          </Card>
        </Col>
      </Row>
      <Row gutter={[16, 16]}>
        <Col xs={24} xl={14}>
          <Card size="small" title={<HelpLabel tip="From the agent (exact distribution and version) or vCenter's guest OS when there is no agent.">Distributions and versions</HelpLabel>}>
            <Table size="small" rowKey="os" dataSource={f.distros} pagination={f.distros.length > 12 ? { pageSize: 12, size: 'small' } : false}
              columns={[
                { title: 'Operating system', dataIndex: 'os', ellipsis: true, render: (v) => <Link to={`/vms?search=${encodeURIComponent(v.split(' (')[0])}`}>{v}</Link> },
                { title: 'Family', dataIndex: 'family', width: 150, render: (v) => FAMILY[v] || v },
                { title: 'VMs', dataIndex: 'total', width: 80, align: 'right', sorter: (x, y) => x.total - y.total, defaultSortOrder: 'descend' },
                { title: 'Running', dataIndex: 'on', width: 90, align: 'right' },
              ]} />
          </Card>
        </Col>
        <Col xs={24} xl={10}>
          <Card size="small" title="VMs per ESXi host">
            {f.hosts.length ? <Bars rows={f.hosts} label="host" value="vms" /> : <Empty />}
          </Card>
        </Col>
      </Row>
      <Row gutter={[16, 16]}>
        <Col xs={24} md={12}>
          <Card size="small" title={<HelpLabel tip="Powered-off VMs still use storage and hold their IP. Click to list them.">Powered off for</HelpLabel>}>
            <Space wrap size={[8, 8]}>
              {['10+', '15+', '30+', '90+'].map((k) => (
                <Card key={k} size="small" hoverable onClick={() => navigate(`/vms?off_days=${parseInt(k, 10)}`)} style={{ minWidth: 120 }}>
                  <Statistic title={`${k} days`} value={f.off_age[k] || 0} />
                </Card>
              ))}
            </Space>
          </Card>
        </Col>
        <Col xs={24} md={12}>
          <Card size="small" title="Housekeeping">
            <Space wrap size={[8, 8]}>
              <Card size="small" hoverable onClick={() => navigate('/vms?owner_unknown=1')} style={{ minWidth: 150 }}><Statistic title="Owner unknown" value={f.owners_unknown} /></Card>
              <Card size="small" hoverable onClick={() => navigate('/vms?critical=1')} style={{ minWidth: 150 }}><Statistic title="Marked critical" value={f.critical} /></Card>
              <Card size="small" style={{ minWidth: 150 }}><Statistic title="Clusters" value={f.clusters.length} /></Card>
            </Space>
          </Card>
        </Col>
      </Row>
    </Space>
  )
}

function Rightsizing() {
  const [days, setDays] = useState(30)
  const [filter, setFilter] = useState('problems')
  const [r, setR] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => { setR(null); api.get('/api/insights/rightsizing', { days }).then(setR, (e) => setError(e.message)) }, [days])
  if (error) return <Alert type="error" showIcon message={error} />
  if (!r) return <Skeleton active />
  const rows = r.items.filter((i) => (filter === 'all' ? true : filter === 'problems' ? i.status !== 'ok' : i.status === filter))
  const pct = (v) => (v === null || v === undefined ? '—' : `${v}%`)
  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert type="info" showIcon
        message="Works without an agent"
        description={`Based on the hourly CPU and memory figures vCenter reports for every running VM over the last ${days} days (95th percentile, so short spikes do not count). When a VM has an agent its memory figure is used instead, because vCenter's "active memory" understates real use. VMs need at least ${r.min_days} days of data; ${r.not_enough_data} running VMs do not have enough yet. Resizing needs a VM restart: check with the owner first.`} />
      <Row gutter={[12, 12]}>
        <Col xs={12} md={6}><Stat title="Over-utilised" value={r.summary.over} tip={`CPU or memory above ${r.thresholds.cpu_high}% / ${r.thresholds.mem_high}% most of the time: slow, give it more.`} /></Col>
        <Col xs={12} md={6}><Stat title="Under-utilised" value={r.summary.under} tip={`CPU below ${r.thresholds.cpu_low}% or memory below ${r.thresholds.mem_low}% almost always: it can be made smaller.`} /></Col>
        <Col xs={12} md={6}><Stat title="Idle" value={r.summary.idle} tip="Almost no CPU use at all: possibly not needed any more." /></Col>
        <Col xs={12} md={6}><Stat title="Reclaimable" value={`${r.reclaimable.vcpu} vCPU · ${r.reclaimable.ram_gb} GB`} tip="What shrinking the under-utilised and idle VMs to the suggestion would free." /></Col>
      </Row>
      <Card size="small"
        title={(
          <Space wrap>
            <Segmented size="small" value={filter} onChange={setFilter} options={[
              { value: 'problems', label: 'Needs attention' }, { value: 'over', label: 'Over' }, { value: 'under', label: 'Under' },
              { value: 'idle', label: 'Idle' }, { value: 'all', label: 'All' }]} />
          </Space>
        )}
        extra={<Segmented size="small" value={days} onChange={setDays} options={[7, 14, 30, 90].map((d) => ({ value: d, label: `${d} days` }))} />}>
        <Table size="small" rowKey="vm_id" dataSource={rows} scroll={{ x: 1100 }} pagination={{ pageSize: 50, hideOnSinglePage: true }}
          locale={{ emptyText: 'Nothing to show for this filter.' }}
          columns={[
            { title: 'VM', dataIndex: 'name', width: 200, ellipsis: true, render: (v, i) => <Link to={`/vms/${i.vm_id}`}>{v}</Link> },
            { title: 'Finding', dataIndex: 'status', width: 150, render: (s) => <Tag color={FINDING[s].color} icon={FINDING[s].icon}>{FINDING[s].label}</Tag> },
            {
              title: <HelpLabel tip="Current → suggested. Suggestions aim at about 60% CPU and 70% memory at the 95th percentile.">vCPU</HelpLabel>, key: 'cpu', width: 110,
              render: (_, i) => (i.rec_vcpu !== i.vcpu ? <b>{i.vcpu} → {i.rec_vcpu}</b> : i.vcpu),
            },
            { title: 'RAM GB', key: 'ram', width: 120, render: (_, i) => (i.rec_ram_gb !== i.ram_gb ? <b>{i.ram_gb} → {i.rec_ram_gb}</b> : i.ram_gb) },
            { title: <HelpLabel tip="95th percentile of hourly CPU averages">CPU p95</HelpLabel>, dataIndex: 'cpu_p95', width: 100, align: 'right', render: pct, sorter: (x, y) => (x.cpu_p95 || 0) - (y.cpu_p95 || 0) },
            { title: 'CPU peak', dataIndex: 'cpu_peak', width: 100, align: 'right', render: pct },
            { title: <HelpLabel tip="95th percentile of hourly memory use: from the agent when installed, otherwise vCenter's active memory">Memory p95</HelpLabel>, key: 'mem', width: 130, align: 'right', render: (_, i) => <Tooltip title={i.mem_source === 'agent' ? 'From the agent' : "vCenter's active memory"}>{pct(i.mem_p95)}</Tooltip> },
            { title: 'Why', dataIndex: 'reasons', ellipsis: true, render: (v) => <Tooltip title={v.join('. ')}>{v.join('; ') || '—'}</Tooltip> },
            { title: 'Owner', dataIndex: 'owner', width: 150, ellipsis: true, render: (v) => v || '—' },
          ]} />
      </Card>
    </Space>
  )
}

export default function DeepDive() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'rightsizing' ? 'rightsizing' : 'fleet'
  return (
    <>
      <PageHeader title="Deep dive" description="Your whole estate at a glance: operating systems and versions, agent coverage, power and age, and which VMs are too big or too small." />
      <Tabs activeKey={tab} onChange={(k) => setParams({ tab: k })} destroyInactiveTabPane items={[
        { key: 'fleet', label: 'Fleet', children: <Fleet /> },
        { key: 'rightsizing', label: 'Right-sizing', children: <Rightsizing /> },
      ]} />
    </>
  )
}

export { FINDING }
