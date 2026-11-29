import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Alert, Button, Card, Col, Descriptions, Drawer, Empty, Progress, Row, Skeleton, Space, Statistic, Tag, Tooltip, Typography,
} from 'antd'
import { ExportOutlined, FireOutlined, ReloadOutlined } from '@ant-design/icons'
import Table from './ResizableTable'
import { HelpLabel } from './PageHeader'
import { api } from '../api'
import { fmtAgo, fmtDate } from '../format'

export const isCve = (id) => /^CVE-\d{4}-\d{4,8}$/i.test(id || '')

const SEV = {
  critical: { label: 'Critical', color: 'red', hex: '#d03b3b' },
  high: { label: 'High', color: 'volcano', hex: '#ec835a' },
  medium: { label: 'Medium', color: 'gold', hex: '#d6a21e' },
  low: { label: 'Low', color: 'blue', hex: '#2a78d6' },
  none: { label: 'None', color: 'default', hex: '#a8a8a8' },
  unknown: { label: 'Unknown', color: 'default', hex: '#a8a8a8' },
}
const sev = (s) => SEV[(s || 'unknown').toLowerCase()] || SEV.unknown

// What each part of a CVSS vector means for us, in plain words.
const RISKY = { 'Attack vector': 'Network', 'Attack complexity': 'Low', 'Privileges required': 'None', 'User interaction': 'None' }
const REF_TAGS = { Patch: 'success', 'Vendor Advisory': 'processing', Exploit: 'magenta', 'Third Party Advisory': 'default', 'Issue Tracking': 'default', Mitigation: 'cyan' }

function host(url) {
  try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url }
}

function Score({ s }) {
  const v = sev(s.severity)
  return (
    <Card size="small" style={{ height: '100%' }}>
      <Space align="start" size={16} wrap>
        <Progress type="circle" size={76} percent={(s.score ?? 0) * 10} strokeColor={v.hex}
          format={() => <span style={{ fontSize: 20, fontWeight: 600 }}>{s.score ?? '—'}</span>} />
        <Space direction="vertical" size={2}>
          <Space size={6} wrap>
            <Tag color={v.color} style={{ marginInlineEnd: 0 }}>{v.label}</Tag>
            <Typography.Text type="secondary">CVSS {s.version}{s.source && s.source !== 'osv' ? ` · ${s.primary ? 'NVD' : s.source}` : ''}</Typography.Text>
          </Space>
          {s.vector && <Typography.Text code copyable style={{ fontSize: 11 }}>{s.vector}</Typography.Text>}
          {(s.exploitability != null || s.impact != null) && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>Exploitability {s.exploitability ?? '—'} · Impact {s.impact ?? '—'}</Typography.Text>
          )}
        </Space>
      </Space>
      {s.parts?.length > 0 && (
        <Space wrap size={[6, 6]} style={{ marginTop: 10 }}>
          {s.parts.map((p) => (
            <Tag key={p.key} color={RISKY[p.metric] === p.value || (p.metric.endsWith('impact') && p.value === 'High') ? 'orange' : 'default'}>
              {p.metric}: <b>{p.value}</b>
            </Tag>
          ))}
        </Space>
      )}
    </Card>
  )
}

function Summary({ score }) {
  // One sentence a non-specialist can act on, built from the vector.
  if (!score?.parts?.length) return null
  const p = Object.fromEntries(score.parts.map((x) => [x.metric, x.value]))
  const bits = []
  if (p['Attack vector'] === 'Network') bits.push('can be attacked over the network')
  else if (p['Attack vector']) bits.push(`needs ${p['Attack vector'].toLowerCase()} access`)
  if (p['Privileges required'] === 'None') bits.push('without logging in')
  else if (p['Privileges required']) bits.push(`by someone with ${p['Privileges required'].toLowerCase()} privileges`)
  if (p['User interaction'] === 'None') bits.push('and without anyone clicking anything')
  else if (p['User interaction']) bits.push('but needs a user to do something (open a file, click a link)')
  return bits.length ? <Typography.Text>In plain words: this {bits.join(' ')}.</Typography.Text> : null
}

function References({ refs, total }) {
  const [all, setAll] = useState(false)
  const shown = all ? refs : refs.slice(0, 8)
  return (
    <Card size="small" title={<HelpLabel tip="Patches and vendor advisories first, then public exploits. 'Exploit' means exploit code is published.">References</HelpLabel>}
      extra={<Typography.Text type="secondary">{total} in total</Typography.Text>}>
      {shown.map((r) => (
        <div key={r.url} style={{ padding: '4px 0', display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
          <a href={r.url} target="_blank" rel="noreferrer noopener" style={{ wordBreak: 'break-all' }}>{host(r.url)}</a>
          <Typography.Text type="secondary" ellipsis style={{ fontSize: 12, maxWidth: 420 }}>{r.url}</Typography.Text>
          {r.tags.map((t) => <Tag key={t} color={REF_TAGS[t] || 'default'} style={{ fontSize: 11 }}>{t}</Tag>)}
        </div>
      ))}
      {refs.length > 8 && (
        <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show ${refs.length - 8} more`}{!all && total > refs.length ? ` (NVD lists ${total})` : ''}
        </Button>
      )}
    </Card>
  )
}

export default function CveDrawer({ cve, onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(false)
  const load = (refresh) => {
    setLoading(true)
    setError(null)
    api.get(`/api/vulns/cve/${encodeURIComponent(cve)}`, refresh ? { refresh: true } : undefined)
      .then(setData, (e) => setError(e.message)).finally(() => setLoading(false))
  }
  useEffect(() => { setData(null); if (cve) load(false) }, [cve]) // eslint-disable-line react-hooks/exhaustive-deps
  const pub = data?.public
  const main = pub?.scores?.[0]
  const others = pub?.scores?.slice(1) || []
  const open = data?.hosts.filter((h) => h.status === 'open') || []
  return (
    <Drawer open={!!cve} onClose={onClose} width={Math.min(960, window.innerWidth)} destroyOnClose
      title={(
        <Space wrap>
          {cve}
          {main && <Tag color={sev(main.severity).color}>{sev(main.severity).label} {main.score}</Tag>}
          {data?.kev && <Tag color="magenta" icon={<FireOutlined />}>Exploited in the wild</Tag>}
        </Space>
      )}
      extra={data && <Tooltip title="Fetch the latest details from NVD now"><Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={() => load(true)} /></Tooltip>}>
      {error && <Alert type="error" showIcon message={error} />}
      {!data && !error && <Skeleton active paragraph={{ rows: 10 }} />}
      {data && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          {data.lookup_error && (
            <Alert type="warning" showIcon message="Public CVE details are not available right now" description={data.lookup_error} />
          )}
          {pub?.stale && <Alert type="info" showIcon message="Showing the last saved copy: NVD and OSV.dev could not be reached." />}

          {pub?.description && (
            <Card size="small" title="What it is">
              <Typography.Paragraph style={{ margin: 0, whiteSpace: 'pre-line' }} ellipsis={{ rows: 8, expandable: true, symbol: 'more' }}>{pub.description}</Typography.Paragraph>
              {main && <div style={{ marginTop: 8 }}><Summary score={main} /></div>}
            </Card>
          )}

          {data.kev && (
            <Alert type="error" showIcon icon={<FireOutlined />} message="Attackers are using this right now: patch it first"
              description={`${data.kev.name || ''} Added to CISA's Known Exploited Vulnerabilities list ${data.kev.added || ''}; CISA's fix-by date is ${data.kev.due || '—'}.${data.kev.ransomware ? ' Known to be used in ransomware campaigns.' : ''}`} />
          )}

          {pub?.public_exploit && !data.kev && (
            <Alert type="warning" showIcon message="Public exploit code exists"
              description="Working exploit code has been published for this CVE (see the 'Exploit' references below), so it is easier to attack. Treat it as more urgent than its score alone suggests." />
          )}

          <Row gutter={[12, 12]}>
            {main && <Col xs={24} lg={14}><Score s={main} /></Col>}
            <Col xs={24} lg={main ? 10 : 24}>
              <Row gutter={[12, 12]}>
                <Col span={12}>
                  <Card size="small" style={{ height: '100%' }}>
                    <Statistic title={<HelpLabel tip="VMs in this estate where it is still open (fixed ones are listed below too).">VMs affected here</HelpLabel>}
                      value={new Set(open.map((h) => h.vm_id)).size} valueStyle={{ color: open.length ? '#d03b3b' : undefined }} />
                  </Card>
                </Col>
                <Col span={12}>
                  <Card size="small" style={{ height: '100%' }}>
                    <Statistic title={<HelpLabel tip="FIRST EPSS: the probability this CVE is exploited somewhere in the next 30 days. The percentile compares it to all other CVEs.">Exploit likelihood</HelpLabel>}
                      value={pub?.epss ? pub.epss.probability : '—'} suffix={pub?.epss ? '%' : ''} precision={pub?.epss?.probability < 1 ? 2 : 1} />
                    {pub?.epss && <Typography.Text type="secondary" style={{ fontSize: 12 }}>Higher than {pub.epss.percentile}% of CVEs</Typography.Text>}
                  </Card>
                </Col>
              </Row>
            </Col>
          </Row>

          {pub && (
            <Descriptions size="small" bordered column={{ xs: 1, sm: 2 }}>
              <Descriptions.Item label="Published">{pub.published ? fmtDate(pub.published) : '—'}</Descriptions.Item>
              <Descriptions.Item label="Last changed">{pub.modified ? fmtDate(pub.modified) : '—'}</Descriptions.Item>
              <Descriptions.Item label={<HelpLabel tip="The kind of programming mistake (Common Weakness Enumeration).">Weakness</HelpLabel>}>
                {pub.cwes?.length ? pub.cwes.map((c) => (
                  <a key={c} href={`https://cwe.mitre.org/data/definitions/${c.replace('CWE-', '')}.html`} target="_blank" rel="noreferrer" style={{ marginInlineEnd: 8 }}>{c}</a>
                )) : '—'}
              </Descriptions.Item>
              <Descriptions.Item label="NVD status">{pub.status || '—'}</Descriptions.Item>
              {others.map((s) => (
                <Descriptions.Item key={`${s.version}-${s.source}`} label={`CVSS ${s.version} (${s.source === 'osv' ? 'OSV' : s.primary ? 'NVD' : s.source})`} span={2}>
                  {s.score != null && <Tag color={sev(s.severity).color}>{s.score} {sev(s.severity).label}</Tag>}
                  <Typography.Text code style={{ fontSize: 11 }}>{s.vector}</Typography.Text>
                </Descriptions.Item>
              ))}
            </Descriptions>
          )}

          <Card size="small" title={`In this estate (${data.hosts.length})`}>
            {data.hosts.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No VM with an agent has (or had) this CVE." /> : (
              <Table size="small" rowKey={(h) => `${h.vm_id}-${h.package}-${h.vuln_id}`} dataSource={data.hosts} pagination={data.hosts.length > 15 ? { pageSize: 15 } : false}
                columns={[
                  { title: 'VM', dataIndex: 'vm_name', width: 180, ellipsis: true, render: (v, h) => <Link to={`/vms/${h.vm_id}?tab=vulns`}>{v}</Link> },
                  { title: 'Package / update', dataIndex: 'package', width: 180, ellipsis: true },
                  { title: 'Installed', dataIndex: 'installed_version', ellipsis: true, render: (v) => v || '—' },
                  { title: 'Fixed in', dataIndex: 'fixed_version', ellipsis: true, render: (v) => v || <Typography.Text type="secondary">no fix yet</Typography.Text> },
                  { title: 'Status', dataIndex: 'status', width: 100, render: (s, h) => (s === 'open' ? <Tooltip title={`Seen since ${fmtDate(h.first_seen)}`}><Tag color="error">open</Tag></Tooltip> : <Tooltip title={`Fixed ${fmtDate(h.fixed_at)}`}><Tag color="success">fixed</Tag></Tooltip>) },
                ]} />
            )}
          </Card>

          {data.advisories.length > 0 && (
            <Card size="small" title="Distribution advisories">
              {data.advisories.map((a) => (
                <div key={a.id} style={{ padding: '6px 0', borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
                  <Space wrap size={6}><Typography.Text strong>{a.id}</Typography.Text><Tag>{a.family}</Tag><Tag color={sev(a.severity).color}>{sev(a.severity).label}{a.cvss ? ` ${a.cvss}` : ''}</Tag></Space>
                  {a.summary && <Typography.Paragraph type="secondary" style={{ margin: '2px 0 0', fontSize: 12 }} ellipsis={{ rows: 2, expandable: true, symbol: 'more' }}>{a.summary}</Typography.Paragraph>}
                </div>
              ))}
            </Card>
          )}

          {pub?.references?.length > 0 && <References refs={pub.references} total={pub.references_total} />}

          <Space wrap>
            {data.links.map((l) => <Button key={l.url} size="small" href={l.url} target="_blank" rel="noreferrer" icon={<ExportOutlined />}>{l.label}</Button>)}
          </Space>
          {pub?.fetched_at && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              Public details from {pub.source === 'nvd' ? 'NVD (NIST)' : 'OSV.dev'}{pub.epss ? ' and FIRST EPSS' : ''}, fetched {fmtAgo(pub.fetched_at)}. Only the CVE number is sent to these services.
            </Typography.Text>
          )}
        </Space>
      )}
    </Drawer>
  )
}
