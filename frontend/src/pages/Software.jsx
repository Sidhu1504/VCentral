import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Popconfirm, Progress, Space, Tooltip, Typography, theme } from 'antd'
import { CloudDownloadOutlined, CodeOutlined, DeleteOutlined, EditOutlined, InboxOutlined, UploadOutlined } from '@ant-design/icons'
import Table from '../components/ResizableTable'
import { api } from '../api'
import { useAuth } from '../auth'
import PageHeader, { HelpLabel } from '../components/PageHeader'
import {
  DeployModal, fmtSize, InstallScriptModal, NEEDS_COMMAND, PlatformTag, ShortHash, SoftwareEditDrawer,
} from '../components/SoftwareModals'
import { fmtAgo, fmtDate } from '../format'

const ACCEPT = '.msi,.msu,.exe,.ps1,.bat,.cmd,.deb,.rpm,.sh,.run,.bin,.pkg,.txz,.zip,.tar,.tgz,.gz,.xz'

/** Upload a file with progress. Resolves with the new package; rejects with an Error (name 'AbortError' if cancelled). */
function uploadFile(file, onProgress, xhrRef) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhrRef.current = xhr
    xhr.open('POST', `/api/software/upload?filename=${encodeURIComponent(file.name)}`)
    xhr.setRequestHeader('X-Requested-With', 'vcentral')
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded, e.total) }
    xhr.onload = () => {
      let data = null
      try { data = JSON.parse(xhr.responseText) } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data)
      if (xhr.status === 401) window.dispatchEvent(new Event('vcentral:unauthorized'))
      const detail = typeof data?.detail === 'string' ? data.detail : Array.isArray(data?.detail) ? data.detail[0]?.msg : null
      reject(new Error(detail || (xhr.status === 413 ? 'The file is too large' : `Upload failed (${xhr.status} ${xhr.statusText})`)))
    }
    xhr.onerror = () => reject(new Error('Upload failed: the connection to vCentral was lost'))
    xhr.onabort = () => { const e = new Error('Upload cancelled'); e.name = 'AbortError'; reject(e) }
    xhr.send(file)
  })
}

export default function Software() {
  const { can } = useAuth()
  const { message } = App.useApp()
  const { token } = theme.useToken()
  const admin = can('admin')
  const [data, setData] = useState({ items: [], kinds: {}, max_mb: null })
  const [loading, setLoading] = useState(true)
  const [upload, setUpload] = useState(null) // {name, loaded, total}
  const [dragging, setDragging] = useState(false)
  const [editing, setEditing] = useState(null)
  const [deploying, setDeploying] = useState(null)
  const [viewing, setViewing] = useState(null)
  const fileInput = useRef(null)
  const xhrRef = useRef(null)
  const dragDepth = useRef(0)

  const load = useCallback(() => api.get('/api/software').then(setData, (e) => message.error(e.message)).finally(() => setLoading(false)), [message])
  useEffect(() => { load() }, [load])
  useEffect(() => () => xhrRef.current?.abort(), [])

  const start = async (file) => {
    if (!file || upload) return
    if (!file.size) return message.error(`${file.name} is empty`)
    if (data.max_mb && file.size > data.max_mb * 1048576) {
      return message.error(`${file.name} is ${fmtSize(file.size)}; the limit is ${data.max_mb} MB (VCENTRAL_SOFTWARE_MAX_MB on the server).`, 8)
    }
    setUpload({ name: file.name, loaded: 0, total: file.size })
    try {
      const pkg = await uploadFile(file, (loaded, total) => setUpload({ name: file.name, loaded, total }), xhrRef)
      message.success(`${file.name} uploaded. Check its name, version and install arguments.`)
      await load()
      setEditing(pkg)
    } catch (e) {
      if (e.name === 'AbortError') message.info('Upload cancelled')
      else message.error(e.message, 8)
    } finally {
      xhrRef.current = null
      setUpload(null)
    }
  }

  const remove = async (p) => {
    try {
      await api.del(`/api/software/${p.id}`)
      message.success(`${p.name} deleted`)
      load()
    } catch (e) {
      message.error(e.message, 8)
    }
  }

  const dropProps = admin ? {
    onDragEnter: (e) => { if ([...e.dataTransfer.types].includes('Files')) { e.preventDefault(); dragDepth.current += 1; setDragging(true) } },
    onDragOver: (e) => { if ([...e.dataTransfer.types].includes('Files')) e.preventDefault() },
    onDragLeave: () => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false) },
    onDrop: (e) => {
      e.preventDefault()
      dragDepth.current = 0
      setDragging(false)
      const files = e.dataTransfer.files
      if (files?.length > 1) message.warning('Drop one file at a time; uploading the first one')
      start(files?.[0])
    },
  } : {}

  const pct = upload ? Math.floor((upload.loaded / upload.total) * 100) : 0
  const mb = (b) => (b / 1048576).toFixed(1)

  return (
    <div {...dropProps} style={{ position: 'relative', minHeight: '60vh' }}>
      <PageHeader title="Software library"
        description="Installers and packages to deploy to VMs. Each agent downloads the file over its own authenticated connection, checks its SHA-256 (part of the signed task) and runs the install script."
        extra={admin && (
          <Tooltip title={`Upload an installer (MSI, MSU, EXE, PS1, BAT, DEB, RPM, SH, RUN, FreeBSD PKG, ZIP or TAR)${data.max_mb ? `, up to ${data.max_mb} MB` : ''}. You can also drop a file onto this page.`}>
            <Button type="primary" icon={<UploadOutlined />} disabled={!!upload} onClick={() => fileInput.current?.click()}>Upload</Button>
          </Tooltip>
        )} />
      <input ref={fileInput} type="file" style={{ display: 'none' }} accept={ACCEPT}
        onChange={(e) => { start(e.target.files?.[0]); e.target.value = '' }} />

      {upload && (
        <Alert type="info" style={{ marginBottom: 16 }}
          message={<>Uploading <b>{upload.name}</b>{pct >= 100 ? ' (the server is checking the file…)' : ''}</>}
          description={(
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <Progress percent={pct} status="active" style={{ flex: '1 1 220px', margin: 0 }} />
              <Typography.Text type="secondary" style={{ fontVariantNumeric: 'tabular-nums' }}>{mb(upload.loaded)} of {mb(upload.total)} MB</Typography.Text>
              <Button size="small" onClick={() => xhrRef.current?.abort()}>Cancel</Button>
            </div>
          )} />
      )}

      <Card size="small">
        <Table rowKey="id" size="small" loading={loading} dataSource={data.items} scroll={{ x: 1100 }}
          pagination={{ pageSize: 50, hideOnSinglePage: true }}
          locale={{
            emptyText: (
              <div style={{ padding: '24px 8px' }}>
                <InboxOutlined style={{ fontSize: 40, opacity: 0.45 }} />
                <Typography.Paragraph style={{ marginTop: 8 }}>No software yet.</Typography.Paragraph>
                <Typography.Paragraph type="secondary" style={{ maxWidth: 560, margin: '0 auto' }}>
                  {admin
                    ? <>Upload an installer: MSI, MSU, EXE, PowerShell or batch script for Windows; DEB, RPM, shell script or .run installer for Linux; a FreeBSD / pfSense package; or a ZIP / TAR archive with your own install command. You can also drop the file here.</>
                    : 'An admin can upload installers here; you can then deploy them to VMs.'}
                </Typography.Paragraph>
              </div>
            ),
          }}
          columns={[
            {
              title: 'Name', dataIndex: 'name', width: 240,
              render: (v, p) => (
                <Space direction="vertical" size={0}>
                  <Typography.Text strong>{v}{p.version && <Typography.Text type="secondary"> {p.version}</Typography.Text>}</Typography.Text>
                  {p.description && <Typography.Text type="secondary" ellipsis={{ tooltip: p.description }} style={{ maxWidth: 220, fontSize: 12 }}>{p.description}</Typography.Text>}
                </Space>
              ),
            },
            { title: 'Platform', dataIndex: 'platform', width: 100, render: (v) => <PlatformTag platform={v} /> },
            {
              title: <HelpLabel tip="How vCentral installs the file. Guessed from the extension when uploaded; an admin can change it.">Kind</HelpLabel>,
              dataIndex: 'kind_label', width: 200, ellipsis: true,
              render: (v, p) => (
                <Space size={4} wrap>
                  <span>{v}</span>
                  {p.install_command && <Tooltip title="Installed with a custom install command"><CodeOutlined style={{ opacity: 0.6 }} /></Tooltip>}
                  {NEEDS_COMMAND.includes(p.kind) && !p.install_command && <Tooltip title="Needs an install command before it can be deployed (Edit)"><Typography.Text type="warning">needs command</Typography.Text></Tooltip>}
                </Space>
              ),
            },
            { title: 'File', dataIndex: 'filename', width: 200, ellipsis: true, render: (v) => <Tooltip title={v}><span>{v}</span></Tooltip> },
            { title: 'Size', dataIndex: 'size', width: 90, align: 'right', render: fmtSize, sorter: (a, b) => a.size - b.size },
            {
              title: <HelpLabel tip="Fingerprint of the uploaded file. Every agent checks it before installing, so a changed or corrupted file is never run. Compare it with the vendor's published checksum.">SHA-256</HelpLabel>,
              dataIndex: 'sha256', width: 170, render: (v) => <ShortHash sha={v} />,
            },
            {
              title: 'Uploaded', dataIndex: 'created_at', width: 170,
              render: (v, p) => <Tooltip title={fmtDate(v)}><span>{fmtAgo(v)} by {p.uploaded_by || '—'}</span></Tooltip>,
            },
            {
              title: '', key: 'a', width: admin ? 330 : 190, fixed: 'right',
              render: (_, p) => (
                <Space size={4} wrap>
                  <Tooltip title="Install this on VMs you choose, now or in a maintenance window">
                    <Button size="small" type="primary" icon={<CloudDownloadOutlined />} onClick={() => setDeploying(p)}>Deploy</Button>
                  </Tooltip>
                  {admin && <Tooltip title="Name, version, kind, install arguments or a custom install command"><Button size="small" icon={<EditOutlined />} onClick={() => setEditing(p)}>Edit</Button></Tooltip>}
                  <Tooltip title="Show the script the agents run to install it">
                    <Button size="small" icon={<CodeOutlined />} onClick={() => setViewing(p)} aria-label="Install script">Script</Button>
                  </Tooltip>
                  {admin && (
                    <Popconfirm title={`Delete ${p.name}?`} description="Removes the file from vCentral. Past deployments keep their history."
                      okText="Delete" okButtonProps={{ danger: true }} onConfirm={() => remove(p)}>
                      <Tooltip title="Delete the package and its file">
                        <Button size="small" danger icon={<DeleteOutlined />} aria-label="Delete package" />
                      </Tooltip>
                    </Popconfirm>
                  )}
                </Space>
              ),
            },
          ]} />
      </Card>

      {dragging && (
        <div style={{
          position: 'absolute', inset: 0, zIndex: 10, display: 'flex', alignItems: 'center', justifyContent: 'center',
          border: `2px dashed ${token.colorPrimary}`, borderRadius: token.borderRadiusLG, background: token.colorBgMask,
          pointerEvents: 'none',
        }}>
          <div style={{ background: token.colorBgElevated, padding: '24px 32px', borderRadius: token.borderRadiusLG, textAlign: 'center', boxShadow: token.boxShadow }}>
            <InboxOutlined style={{ fontSize: 40, color: token.colorPrimary }} />
            <Typography.Paragraph style={{ margin: '8px 0 0' }}>Drop the file to upload it{data.max_mb ? ` (up to ${data.max_mb} MB)` : ''}</Typography.Paragraph>
          </div>
        </div>
      )}

      {editing && <SoftwareEditDrawer pkg={editing} kinds={data.kinds} onClose={() => setEditing(null)} onSaved={load} />}
      {deploying && <DeployModal pkg={deploying} onClose={() => setDeploying(null)} />}
      {viewing && <InstallScriptModal pkg={viewing} onClose={() => setViewing(null)} />}
    </div>
  )
}
