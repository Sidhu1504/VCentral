import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, theme } from 'antd'
import {
  ApartmentOutlined, CheckCircleFilled, CloudServerOutlined, DeploymentUnitOutlined, IdcardOutlined, LockOutlined,
  MailOutlined, MoonOutlined, SafetyCertificateOutlined, SecurityScanOutlined, SunOutlined, UserOutlined, WarningFilled,
} from '@ant-design/icons'
import { api } from '../api'
import { useAuth } from '../auth'
import { useThemeMode } from '../theme'
import './login.css'

const POINTS = [
  [<CloudServerOutlined key="i" />, 'VM inventory & health', 'Every VM from vCenter with power, IP, owner and health.'],
  [<DeploymentUnitOutlined key="i" />, 'Agents & deployment', 'Live metrics from Windows and Linux agents; push software to many VMs.'],
  [<SecurityScanOutlined key="i" />, 'Patching with approvals', 'Find vulnerabilities and roll out patches once approved.'],
  [<ApartmentOutlined key="i" />, 'Network & remote access', 'Track IPs and subnets; open SSH or RDP from the browser.'],
]

/* Static topology: vCenter -> hosts -> VMs. Positions are fixed so the picture is stable between loads. */
const HOSTS = [80, 200, 320]
const VM_OFFSETS = [-36, -12, 12, 36]
const VM_STATE = ['on', 'on', 'idle', 'on', 'on', 'warn', 'on', 'idle', 'on', 'on', 'on', 'idle']

/** Decorative network picture for the brand panel: lines carry a slow "flow" and VMs blink like a live inventory. */
function Topology() {
  return (
    <svg className="auth-topo" viewBox="0 0 400 250" aria-hidden focusable="false">
      {HOSTS.map((x, h) => (
        <g key={x}>
          <path className="link flow" d={`M200 52 C200 92 ${x} 82 ${x} 118`} style={{ animationDelay: `${-h * 0.9}s` }} />
          {VM_OFFSETS.map((dx, v) => <path key={dx} className="link" d={`M${x} 142 L${x + dx} 196`} />)}
        </g>
      ))}
      <g className="node core">
        <rect x="158" y="18" width="84" height="34" rx="10" />
        <text x="200" y="40">vCenter</text>
      </g>
      {HOSTS.map((x, h) => (
        <g key={x} className="node host" style={{ animationDelay: `${h * 0.6}s` }}>
          <rect x={x - 30} y="118" width="60" height="24" rx="8" />
          <rect className="led" x={x - 22} y="127" width="22" height="6" rx="3" />
        </g>
      ))}
      {HOSTS.flatMap((x, h) => VM_OFFSETS.map((dx, v) => {
        const i = h * 4 + v
        return (
          <circle key={i} className={`vm ${VM_STATE[i]}`} cx={x + dx} cy="206" r="8"
            style={{ animationDelay: `${-((i * 1.7) % 6).toFixed(1)}s`, animationDuration: `${5 + (i % 3)}s` }} />
        )
      }))}
    </svg>
  )
}

/** Small light/dark switch so people can pick a theme before signing in. */
function ThemeToggle() {
  const { dark, toggle } = useThemeMode()
  return (
    <button type="button" className="auth-theme" onClick={toggle} aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'} title={dark ? 'Light theme' : 'Dark theme'}>
      {dark ? <SunOutlined /> : <MoonOutlined />}
    </button>
  )
}

/** Page shell shared by the sign-in and password-change screens. */
export function AuthShell({ children, brand = true }) {
  const { token } = theme.useToken()
  const vars = {
    '--auth-primary': token.colorPrimary,
    '--auth-text': token.colorText,
    '--auth-muted': token.colorTextSecondary,
    '--auth-border': token.colorBorderSecondary,
  }
  return (
    <div className={`auth${brand ? '' : ' single'}`} style={vars}>
      <span className="auth-orb one" aria-hidden />
      <span className="auth-orb two" aria-hidden />
      <ThemeToggle />
      <main className="auth-main">{children}</main>
      {brand && (
        <aside className="auth-brand" aria-label="About vCentral">
          <div className="auth-brand-head"><img src="/favicon.svg" alt="" />vCentral</div>
          <Topology />
          <h1>All your vSphere VMs, managed from one place.</h1>
          <p className="lead">See what is running, who owns it and what needs attention, then act on it.</p>
          <ul className="auth-points">
            {POINTS.map(([icon, title, text]) => (
              <li key={title}>
                <span className="ico">{icon}</span>
                <span><b>{title}</b><span>{text}</span></span>
              </li>
            ))}
          </ul>
          <div className="auth-brand-foot">Admin team access only</div>
        </aside>
      )}
    </div>
  )
}

/** Card used on its own by the password-change screen (kept for its existing import). */
export function CenteredCard({ children }) {
  return (
    <AuthShell brand={false}>
      <div className="auth-card">{children}</div>
    </AuthShell>
  )
}

/** Input.Password that shows a warning while Caps Lock is on. */
function PasswordInput(props) {
  const [caps, setCaps] = useState(false)
  const check = (e) => {
    if (typeof e.getModifierState === 'function') setCaps(e.getModifierState('CapsLock'))
  }
  const capsId = `${props.id || 'password'}-caps`
  const describedBy = [props['aria-describedby'], caps && capsId].filter(Boolean).join(' ') || undefined
  return (
    <>
      <Input.Password
        {...props}
        aria-describedby={describedBy}
        onKeyDown={(e) => { check(e); props.onKeyDown?.(e) }}
        onKeyUp={(e) => { check(e); props.onKeyUp?.(e) }}
        onBlur={(e) => { setCaps(false); props.onBlur?.(e) }}
      />
      <div className="auth-caps" role="status" aria-live="polite">
        {caps && <span id={capsId}><WarningFilled aria-hidden /> Caps Lock is on</span>}
      </div>
    </>
  )
}

/* The card shakes after a failed attempt. Alternating between two identical keyframes restarts the
   animation without remounting the form, so what the user typed is kept. */
const cardClass = (attempt) => `auth-card${attempt ? ` shake-${attempt % 2}` : ''}`

function SignInForm({ onSignup, signupEnabled }) {
  const { login } = useAuth()
  const [error, setError] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [loading, setLoading] = useState(false)

  const onFinish = async ({ username, password }) => {
    setLoading(true)
    setError(null)
    try {
      await login(username, password)
    } catch (e) {
      setError(e.message)
      setAttempt((n) => n + 1)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className={cardClass(attempt)}>
      <div className="mark"><img src="/favicon.svg" alt="" /></div>
      <h2>Welcome back</h2>
      <p className="sub">Sign in to vCentral</p>
      {error && <Alert className="auth-error" type="error" message={error} showIcon role="alert" />}
      <Form layout="vertical" onFinish={onFinish} requiredMark={false}>
        <Form.Item name="username" label="Username" rules={[{ required: true, message: 'Enter your username' }]}>
          <Input prefix={<UserOutlined aria-hidden />} placeholder="Your username" autoComplete="username" autoFocus size="large" />
        </Form.Item>
        <Form.Item name="password" label="Password" rules={[{ required: true, message: 'Enter your password' }]}>
          <PasswordInput prefix={<LockOutlined aria-hidden />} placeholder="Your password" autoComplete="current-password" size="large" />
        </Form.Item>
        <Button className="auth-submit" type="primary" htmlType="submit" block size="large" loading={loading}>
          {loading ? 'Signing in…' : 'Sign in'}
        </Button>
      </Form>
      {signupEnabled && (
        <div className="auth-switch">New here? <button type="button" onClick={onSignup}>Create an account</button></div>
      )}
      <div className="auth-note"><SafetyCertificateOutlined aria-hidden /> Every sign-in is recorded in the audit log</div>
    </div>
  )
}

function SignUpForm({ onSignin, needsApproval }) {
  const { setUser } = useAuth()
  const [error, setError] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [loading, setLoading] = useState(false)
  const [done, setDone] = useState(null)

  const onFinish = async ({ confirm, ...values }) => {
    setLoading(true)
    setError(null)
    try {
      const r = await api.post('/api/auth/signup', values)
      if (r.pending_approval) setDone(values.username)
      else setUser(r.user) // signed in straight away
    } catch (e) {
      setError(e.message)
      setAttempt((n) => n + 1)
    } finally {
      setLoading(false)
    }
  }

  if (done) {
    return (
      <div className="auth-card" role="status">
        <div className="auth-done"><CheckCircleFilled aria-hidden /></div>
        <h2>Request sent</h2>
        <p className="sub">
          Your account <b>{done}</b> has been created with view-only access. You can sign in with the password you
          chose once an admin approves it.
        </p>
        <Button className="auth-submit" type="primary" block size="large" onClick={onSignin} autoFocus>Back to sign in</Button>
      </div>
    )
  }
  return (
    <div className={cardClass(attempt)}>
      <div className="mark"><img src="/favicon.svg" alt="" /></div>
      <h2>Create an account</h2>
      <p className="sub">
        You get <b>view-only</b> access{needsApproval ? ' once an admin approves it' : ''}. An admin can give you more later.
      </p>
      {error && <Alert className="auth-error" type="error" message={error} showIcon role="alert" />}
      <Form layout="vertical" onFinish={onFinish} requiredMark={false} className="auth-compact">
        <Form.Item name="full_name" label="Full name (optional)">
          <Input prefix={<IdcardOutlined aria-hidden />} placeholder="Jane Doe" autoComplete="name" autoFocus size="large" maxLength={128} />
        </Form.Item>
        <Form.Item name="username" label="Username" rules={[
          { required: true, message: 'Choose a username' },
          { min: 3, message: 'At least 3 characters' },
          { pattern: /^[A-Za-z0-9._@-]+$/, message: 'Letters, numbers and . _ @ - only' },
        ]}>
          <Input prefix={<UserOutlined aria-hidden />} placeholder="Letters, numbers and . _ @ -" autoComplete="username" size="large" maxLength={64} />
        </Form.Item>
        <Form.Item name="email" label="Email (optional)" rules={[{ type: 'email', message: 'Enter a valid email' }]}>
          <Input prefix={<MailOutlined aria-hidden />} placeholder="name@company.com" autoComplete="email" size="large" />
        </Form.Item>
        <Form.Item name="password" label="Password" rules={[{ required: true, message: 'Choose a password' }, { min: 10, message: 'At least 10 characters' }]}>
          <PasswordInput prefix={<LockOutlined aria-hidden />} placeholder="10+ characters" autoComplete="new-password" size="large" />
        </Form.Item>
        <Form.Item name="confirm" label="Repeat password" dependencies={['password']} rules={[
          { required: true, message: 'Repeat the password' },
          ({ getFieldValue }) => ({ validator: (_, v) => (!v || v === getFieldValue('password') ? Promise.resolve() : Promise.reject(new Error('The passwords do not match'))) }),
        ]}>
          <PasswordInput prefix={<LockOutlined aria-hidden />} placeholder="Repeat password" autoComplete="new-password" size="large" />
        </Form.Item>
        <Button className="auth-submit" type="primary" htmlType="submit" block size="large" loading={loading}>
          {loading ? 'Creating…' : needsApproval ? 'Request access' : 'Create account'}
        </Button>
      </Form>
      <div className="auth-switch">Already have an account? <button type="button" onClick={onSignin}>Sign in</button></div>
    </div>
  )
}

export default function Login() {
  const [mode, setMode] = useState('signin')
  const [signup, setSignup] = useState({ enabled: false, requires_approval: true })
  useEffect(() => { api.get('/api/auth/signup').then(setSignup, () => {}) }, [])

  return (
    <AuthShell>
      <div className="auth-flip" key={mode}>
        {mode === 'signup' && signup.enabled
          ? <SignUpForm needsApproval={signup.requires_approval} onSignin={() => setMode('signin')} />
          : <SignInForm signupEnabled={signup.enabled} onSignup={() => setMode('signup')} />}
      </div>
    </AuthShell>
  )
}
