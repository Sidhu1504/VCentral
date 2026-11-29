import { useEffect, useState } from 'react'
import { Alert, Tabs, Typography } from 'antd'
import { api } from '../api'

/**
 * Ready-to-paste install commands. With a fingerprint, both commands verify vCentral's certificate
 * before downloading anything, so a self-signed certificate is safe to use. With a task key fingerprint
 * (taskKeyFp), the agent accepts only vCentral's task signing key instead of trusting the first key it sees.
 */

/**
 * sh/bash prefix that saves vCentral's certificate to a new private temp file "$f" (mktemp: random name, mode 600,
 * so no other local user can pre-create or swap it) and checks its fingerprint. Callers end the command with
 * `; rm -f "$f"`.
 */
function fetchCertificate(hostPort, hostname, fingerprint) {
  return `f=$(mktemp) && echo | openssl s_client -connect ${hostPort} -servername ${hostname} 2>/dev/null | openssl x509 > "$f" && ` +
    `[ "$(openssl x509 -in "$f" -outform DER | openssl dgst -sha256 | sed 's/.*= //')" = "${fingerprint}" ] && `
}

/** FreeBSD / pfSense / OPNsense: run as root in sh (no sudo, fetch instead of curl). */
function bsdCommand(server, hostPort, hostname, fingerprint, args, failure) {
  return fingerprint
    ? fetchCertificate(hostPort, hostname, fingerprint) +
      `fetch -q --ca-cert="$f" -o - ${server}/api/agent/install.sh | sh -s -- --server ${server} ${args} --cacert "$f" ` +
      `|| echo "${failure}"; rm -f "$f"`
    : `fetch -q -o - ${server}/api/agent/install.sh | sh -s -- --server ${server} ${args}`
}

export function buildCommands(token, fingerprint, serverUrl, template = false, taskKeyFp = null) {
  const t = template ? ' --template' : ''
  const k = taskKeyFp ? ` --task-key-fp ${taskKeyFp}` : ''
  const server = (serverUrl || window.location.origin).replace(/\/$/, '')
  const u = new URL(server)
  const host = u.host
  const hostname = u.hostname
  const hostPort = u.port ? host : `${host}:443`
  const linux = fingerprint
    ? fetchCertificate(hostPort, hostname, fingerprint) +
      `curl -fsSL --cacert "$f" ${server}/api/agent/install.sh | sudo sh -s -- --server ${server} --token ${token} --fingerprint ${fingerprint}${k} --cacert "$f"${t} ` +
      `|| echo "vCentral agent was not installed (see the message above; no message = certificate check failed)"; rm -f "$f"`
    : `curl -fsSL ${server}/api/agent/install.sh | sudo sh -s -- --server ${server} --token ${token}${k}${t}`
  const pin = fingerprint
    ? `$fp='${fingerprint}'; [Net.ServicePointManager]::ServerCertificateValidationCallback = { param($s, $c) (-join ([Security.Cryptography.SHA256]::Create().ComputeHash($c.GetRawCertData()) | ForEach-Object { $_.ToString('x2') })) -eq $fp }; `
    : ''
  const windows =
    `[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072; ${pin}` +
    `iex ((New-Object Net.WebClient).DownloadString('${server}/api/agent/install.ps1')); ` +
    `Install-VCentralAgent -Server '${server}' -Token '${token}'${fingerprint ? ' -Fingerprint $fp' : ''}` +
    `${taskKeyFp ? ` -TaskKeyFp '${taskKeyFp}'` : ''}${template ? ' -Template' : ''}`
  const manual = `vcentral-agent install --server ${server} --token ${token}${fingerprint ? ` --fingerprint ${fingerprint}` : ''}${k}${t}`
  const bsd = bsdCommand(server, hostPort, hostname, fingerprint, `--token ${token}${fingerprint ? ` --fingerprint ${fingerprint}` : ''}${k}${t}`,
    'vCentral agent was not installed (see the message above; no message = certificate check failed)')
  return { linux, windows, manual, bsd }
}

/**
 * Commands that replace an installed agent (any version, including ones too old to update themselves) with the
 * version on this vCentral. No token: the agent keeps its identity, settings and history.
 */
export function buildUpgradeCommands(fingerprint, serverUrl) {
  const server = (serverUrl || window.location.origin).replace(/\/$/, '')
  const u = new URL(server)
  const hostPort = u.port ? u.host : `${u.host}:443`
  const linux = fingerprint
    ? fetchCertificate(hostPort, u.hostname, fingerprint) +
      `curl -fsSL --cacert "$f" ${server}/api/agent/install.sh | sudo sh -s -- --server ${server} --upgrade --cacert "$f" ` +
      `|| echo "vCentral agent was not updated (see the message above; no message = certificate check failed)"; rm -f "$f"`
    : `curl -fsSL ${server}/api/agent/install.sh | sudo sh -s -- --server ${server} --upgrade`
  const pin = fingerprint
    ? `$fp='${fingerprint}'; [Net.ServicePointManager]::ServerCertificateValidationCallback = { param($s, $c) (-join ([Security.Cryptography.SHA256]::Create().ComputeHash($c.GetRawCertData()) | ForEach-Object { $_.ToString('x2') })) -eq $fp }; `
    : ''
  const windows =
    `[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072; ${pin}` +
    `iex ((New-Object Net.WebClient).DownloadString('${server}/api/agent/install.ps1')); Update-VCentralAgent -Server '${server}'`
  const bsd = bsdCommand(server, hostPort, u.hostname, fingerprint, '--upgrade',
    'vCentral agent was not updated (see the message above; no message = certificate check failed)')
  return { linux, windows, bsd }
}

const codeStyle = { display: 'block', whiteSpace: 'pre-wrap', wordBreak: 'break-all', padding: 12, fontSize: 12 }

export default function InstallCommands({ token, fingerprint, server, template = false, taskKeyFp }) {
  // Task key fingerprint: from the caller, else from the install info (null when task signing is not configured).
  const [fetchedTaskKeyFp, setFetchedTaskKeyFp] = useState(null)
  useEffect(() => {
    if (taskKeyFp !== undefined) return
    let live = true
    api.get('/api/agents/install-info').then((info) => { if (live) setFetchedTaskKeyFp(info?.task_key_fp || null) }).catch(() => {})
    return () => { live = false }
  }, [taskKeyFp])
  const cmd = buildCommands(token, fingerprint, server, template, taskKeyFp !== undefined ? taskKeyFp : fetchedTaskKeyFp)
  const block = (text) => (
    <Typography.Paragraph copyable={{ text }} style={{ marginBottom: 8 }}>
      <code style={codeStyle}>{text}</code>
    </Typography.Paragraph>
  )
  return (
    <>
      <Tabs
        items={[
          {
            key: 'linux', label: 'Linux',
            children: (
              <>
                <Typography.Paragraph type="secondary">Run on the VM as a user with sudo. Needs systemd, curl (or wget) and openssl.</Typography.Paragraph>
                {block(cmd.linux)}
              </>
            ),
          },
          {
            key: 'windows', label: 'Windows',
            children: (
              <>
                <Typography.Paragraph type="secondary">
                  Paste into PowerShell opened with <b>Run as administrator</b>. Picks the right build for Windows Server 2008 R2 to 2022.
                  Old systems without .NET 4.5 cannot use TLS 1.2 from PowerShell; use the manual install below instead.
                </Typography.Paragraph>
                {block(cmd.windows)}
              </>
            ),
          },
          {
            key: 'bsd', label: 'FreeBSD / pfSense',
            children: (
              <>
                <Typography.Paragraph type="secondary">
                  For pfSense, OPNsense and FreeBSD (64-bit, FreeBSD 13 or later: pfSense 2.7+). Run as <b>root</b>. On pfSense,
                  open the console or SSH shell (menu option 8) and type <code>sh</code> first: the default shell is tcsh,
                  which cannot run this command. The agent starts automatically at boot.
                </Typography.Paragraph>
                {block(cmd.bsd)}
              </>
            ),
          },
          {
            key: 'manual', label: 'Manual',
            children: (
              <>
                <Typography.Paragraph type="secondary">
                  Copy the agent file for the VM's platform from the Downloads tab, then run (as root / Administrator):
                </Typography.Paragraph>
                {block(cmd.manual)}
              </>
            ),
          },
        ]}
      />
      {!fingerprint && (
        <Alert type="info" showIcon message="Certificate pinning is off: VMs must trust vCentral's HTTPS certificate (a certificate from your CA)." />
      )}
    </>
  )
}
