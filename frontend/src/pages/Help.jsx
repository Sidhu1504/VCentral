import { Fragment, useEffect, useMemo, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Anchor, Card, Col, Empty, Grid, Input, Row, Table, Typography } from 'antd'
import PageHeader from '../components/PageHeader'
import guide from '@docs/USER_GUIDE.md?raw'

/*
 * The user guide (docs/USER_GUIDE.md) rendered inside vCentral, with a contents list and a search.
 * A small Markdown reader on purpose: the guide only uses headings, paragraphs, lists, tables, rules, bold,
 * italics, code and links, and no Markdown library (or raw HTML) is needed for that.
 */

export const slug = (s) => s.toLowerCase().replace(/[`*]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')

// -- inline: **bold**, *italic*, `code`, [text](url) -------------------------------------------------
function inline(text, key = 'i') {
  const out = []
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)|\*([^*\s][^*]*)\*)/g
  let last = 0
  let m
  let n = 0
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index))
    const k = `${key}-${n++}`
    if (m[2] !== undefined) out.push(<strong key={k}>{inline(m[2], k)}</strong>)
    else if (m[3] !== undefined) out.push(<Typography.Text key={k} code>{m[3]}</Typography.Text>)
    else if (m[4] !== undefined) {
      const href = m[5]
      if (href.startsWith('#')) out.push(<a key={k} href={href}>{m[4]}</a>)
      else if (href.startsWith('/')) out.push(<Link key={k} to={href}>{m[4]}</Link>)
      else if (/^https?:\/\//.test(href)) out.push(<a key={k} href={href} target="_blank" rel="noreferrer noopener">{m[4]}</a>)
      else out.push(m[4])
    } else out.push(<em key={k}>{inline(m[6], k)}</em>)
    last = re.lastIndex
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

// -- blocks --------------------------------------------------------------------------------------------
function parse(md) {
  const lines = md.replace(/\r/g, '').split('\n')
  const blocks = []
  let i = 0
  const isList = (l) => /^\s*(?:[-*]|\d+\.)\s+/.test(l)
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    let m
    if ((m = /^(#{1,4})\s+(.*)$/.exec(line))) {
      blocks.push({ type: 'h', level: m[1].length, text: m[2].trim() }); i++
    } else if (/^---+\s*$/.test(line)) {
      blocks.push({ type: 'hr' }); i++
    } else if (line.startsWith('```')) {
      const body = []
      i++
      while (i < lines.length && !lines[i].startsWith('```')) body.push(lines[i++])
      i++
      blocks.push({ type: 'code', text: body.join('\n') })
    } else if (line.trim().startsWith('|')) {
      const rows = []
      while (i < lines.length && lines[i].trim().startsWith('|')) rows.push(lines[i++].trim())
      const cells = (r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
      blocks.push({ type: 'table', head: cells(rows[0]), rows: rows.slice(2).map(cells) })
    } else if (isList(line)) {
      const items = []
      while (i < lines.length && (isList(lines[i]) || (/^\s+\S/.test(lines[i]) && items.length))) {
        const l = lines[i]
        const lm = /^(\s*)([-*]|\d+\.)\s+(.*)$/.exec(l)
        if (lm) items.push({ indent: lm[1].length, ordered: /\d/.test(lm[2]), text: lm[3] })
        else items[items.length - 1].text += ` ${l.trim()}` // continuation line
        i++
      }
      blocks.push({ type: 'list', items })
    } else {
      const para = []
      while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|---|```|\s*\|)/.test(lines[i]) && !isList(lines[i])) para.push(lines[i++].trim())
      blocks.push({ type: 'p', text: para.join(' ') })
    }
  }
  return blocks
}

// Turn the flat list of (indent, text) into nested lists.
function nest(items) {
  const root = { children: [], ordered: items[0]?.ordered }
  const stack = [{ indent: -1, node: root }]
  for (const it of items) {
    while (stack.length > 1 && it.indent <= stack[stack.length - 1].indent) stack.pop()
    const parent = stack[stack.length - 1].node
    const node = { text: it.text, ordered: it.ordered, children: [] }
    if (!parent.children.length) parent.childOrdered = it.ordered
    parent.children.push(node)
    stack.push({ indent: it.indent, node })
  }
  return root
}

function ListView({ node, k }) {
  const Tag = node.childOrdered ? 'ol' : 'ul'
  return (
    <Tag style={{ paddingInlineStart: 22, margin: '4px 0 10px' }}>
      {node.children.map((c, i) => (
        <li key={`${k}-${i}`} style={{ margin: '3px 0' }}>
          {inline(c.text, `${k}-${i}`)}
          {c.children.length > 0 && <ListView node={c} k={`${k}-${i}`} />}
        </li>
      ))}
    </Tag>
  )
}

function Block({ b, k }) {
  switch (b.type) {
    case 'h': {
      if (b.level === 1) return null // the page title
      const Title = Typography.Title
      return <Title id={slug(b.text)} level={b.level + 1} style={{ scrollMarginTop: 80, marginTop: b.level === 2 ? 28 : 18 }}>{inline(b.text, k)}</Title>
    }
    case 'hr': return null
    case 'code': return <pre style={{ background: 'rgba(128,128,128,0.1)', padding: 12, borderRadius: 6, overflowX: 'auto' }}>{b.text}</pre>
    case 'table':
      return (
        <Table size="small" pagination={false} bordered style={{ margin: '8px 0 16px' }} tableLayout="auto" scroll={b.head.length > 3 ? { x: 720 } : undefined}
          rowKey={(_, i) => i} dataSource={b.rows.map((r) => Object.fromEntries(r.map((c, i) => [i, c])))}
          columns={b.head.map((h, i) => ({
            title: inline(h, `${k}-h${i}`), dataIndex: i, key: i,
            onCell: () => ({ style: { whiteSpace: i === 0 ? 'nowrap' : 'normal', verticalAlign: 'top' } }),
            render: (v) => inline(v || '', `${k}-${i}`),
          }))} />
      )
    case 'list': return <ListView node={nest(b.items)} k={k} />
    default: return <Typography.Paragraph>{inline(b.text, k)}</Typography.Paragraph>
  }
}

// Split the guide into sections (by ## / ### heading) so search can show only matching ones.
function sections(blocks) {
  const out = []
  let cur = { blocks: [], title: null, level: 0 }
  for (const b of blocks) {
    if (b.type === 'h' && b.level >= 2) {
      out.push(cur)
      cur = { title: b.text, level: b.level, blocks: [b] }
    } else cur.blocks.push(b)
  }
  out.push(cur)
  return out
}

const text = (b) => (b.type === 'table' ? [...b.head, ...b.rows.flat()].join(' ') : b.type === 'list' ? b.items.map((i) => i.text).join(' ') : b.text || '')

export default function Help() {
  const blocks = useMemo(() => parse(guide), [])
  const all = useMemo(() => sections(blocks), [blocks])
  const [q, setQ] = useState('')
  const { hash } = useLocation()
  const screens = Grid.useBreakpoint()
  useEffect(() => {
    if (hash) setTimeout(() => document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView({ behavior: 'smooth' }), 50)
  }, [hash])
  const query = q.trim().toLowerCase()
  const shown = query
    ? all.filter((s) => s.title && s.blocks.some((b) => text(b).toLowerCase().includes(query)))
    : all
  const intro = all[0]
  const toc = all.filter((s) => s.title).map((s) => ({ key: slug(s.title), href: `#${slug(s.title)}`, title: s.title.replace(/[*`]/g, ''), level: s.level }))
  const tree = []
  for (const t of toc) {
    if (t.level === 2) tree.push({ ...t, children: [] })
    else if (tree.length) tree[tree.length - 1].children.push(t)
  }
  return (
    <>
      <PageHeader title="Help" description="How every part of vCentral works and how to do the everyday jobs. The same guide is in the repository as docs/USER_GUIDE.md." />
      <Row gutter={24}>
        <Col xs={0} lg={6}>
          <div style={{ position: 'sticky', top: 72 }}>
            <Input.Search allowClear placeholder="Search the guide" onChange={(e) => setQ(e.target.value)} style={{ marginBottom: 12 }} />
            <Anchor offsetTop={72} targetOffset={80} items={tree} style={{ maxHeight: 'calc(100vh - 160px)', overflowY: 'auto' }}
              onClick={(e, link) => { e.preventDefault(); document.getElementById(link.href.slice(1))?.scrollIntoView({ behavior: 'smooth' }); window.history.replaceState(null, '', link.href) }} />
          </div>
        </Col>
        <Col xs={24} lg={18}>
          {!screens.lg && <Input.Search allowClear placeholder="Search the guide" onChange={(e) => setQ(e.target.value)} style={{ marginBottom: 12 }} />}
          <Card style={{ maxWidth: 980 }}>
            {!query && intro.blocks.map((b, i) => <Block key={`intro-${i}`} b={b} k={`intro-${i}`} />)}
            {query && <Typography.Text type="secondary">{shown.length ? `${shown.length} section${shown.length > 1 ? 's' : ''} mention “${q.trim()}”.` : ''}</Typography.Text>}
            {query && !shown.length && <Empty description={`Nothing in the guide mentions “${q.trim()}”.`} />}
            {shown.filter((s) => s.title).map((s, si) => (
              <Fragment key={s.title}>
                {s.blocks.map((b, i) => <Block key={`${si}-${i}`} b={b} k={`${si}-${i}`} />)}
              </Fragment>
            ))}
          </Card>
        </Col>
      </Row>
    </>
  )
}
