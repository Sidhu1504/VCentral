# vCentral user guide

This guide explains every part of vCentral: what each page shows, where its numbers come from, and how to do the
everyday jobs. It is written for the admin team that uses vCentral. Installing and configuring the server is covered
in the README.

---

## 1. What vCentral is

vCentral is one web console for every VM in your vSphere environment. It answers questions like these:

- Which VMs exist, who owns them, and are they on?
- What IP does each VM hold, and which addresses are free?
- Is a VM too big or too small for what it does?
- Which VMs have known vulnerabilities, and how do we fix them?
- How do we run a script, install software or install patches on many VMs at once, safely?

It gets its information from two places:

| Source | What it gives | Needs |
|---|---|---|
| **vCenter** | Every VM, its power state, size, host, IPs (through VMware Tools), CPU and memory figures, and events such as who created it | Only a vCenter service account. Nothing is installed in the VMs |
| **vCentral agent** (optional, per VM) | Real memory use, every disk, processes, installed software, services, open ports, pending updates and vulnerabilities. It also lets you run tasks, install updates and install software | A small service on the VM that sends data to vCentral over HTTPS |

A VM without the agent is still listed, monitored and right-sized from vCenter's data. The agent adds the details
from inside the VM and the ability to act on it.

---

## 2. Signing in, roles and sessions

- Sign in with your vCentral account. The theme switch on the login page toggles light and dark mode.
- **Roles:**

| Role | Can do |
|---|---|
| **Viewer** | See everything: VMs, reports, vulnerabilities. Sees task status but not scripts or output |
| **Operator** | Everything a viewer can, plus: run library scripts, start installs and patch runs, set owners, mark VMs critical, connect over SSH/RDP |
| **Admin** | Everything, plus: write ad-hoc scripts, approve patch and install requests, upload software, manage users, settings, networks and vCenter services |

- **Sessions** end after **30 minutes without activity** and after 8 hours at most. **Sign out** ends the session
  on every browser.
- **Lockout:** after 10 wrong passwords the account is locked for 15 minutes (longer if it continues) and the admins
  are emailed. An admin can unlock it on **Users**.
- **Sign-up** is off by default. An admin can turn it on in **Settings → Sign-up**. New accounts are always
  Viewers and, by default, need an admin's approval.
- **Quick search:** press **Ctrl+K** (⌘K on Mac) on any page and type a VM name, IP, hostname, owner or folder.
- **Help on screen:** most labels with a small ⓘ explain themselves when you hover over them.
- Click the **vCentral logo** to return to the Dashboard.

---

## 3. A suggested daily routine

1. **Dashboard:** look at critical problems and the "Needs attention" list.
2. **Approvals:** approve or reject waiting patch and install requests (the menu shows a red count).
3. **Vulnerabilities → Overview:** check new *Exploited* findings first, then *Critical*.
4. **Agents → Offline:** see which agents stopped reporting and why. Use **Wake up** for sleeping Windows VMs.
5. Once a week, check **Deep dive** for VMs that have been off a long time, VMs without an owner, and right-sizing.

---

## 4. Page by page

### 4.1 Dashboard

- **Critical problems and warnings**, for example a VM with no IP, an agent that stopped reporting, or a critical VM
  that is powered off.
- **Needs attention:** the VMs to look at first.
- VM totals, VMs created and deleted in the last 30 days, the operating system mix, top CPU / memory / disk users,
  IP usage and recent changes.

**Health problems vCentral raises** (re-checked every 10 seconds):

| Problem | Meaning |
|---|---|
| No IP address | A running VM has no usable IP (none, or only a 169.254.x.x fallback) |
| Agent stopped reporting | The agent missed three reports in a row |
| Critical VM is off / suspended / deleted | Only for VMs marked **Critical** |
| Not monitored | A critical VM has neither VMware Tools nor an agent, so vCentral cannot see it |

Mark a VM as **Critical** with the switch on its page, for machines that must always be up. Their problems are raised
as *critical* instead of *warning*.

### 4.2 Deep dive

Deep dive gives the whole estate at a glance. Every number is a link to the matching list.

**Fleet tab**
- Totals: VMs, running, powered off, templates, vCPU, RAM, storage, and VMs new in the last 30 days.
- **Operating system families** (Linux / Windows / FreeBSD) and a table of **every distribution and version**. The
  version comes from the agent when there is one, otherwise from vCenter.
- **Agents:**
  - **Reporting.**
  - **Installed, not reporting:** the service stopped, the VM is asleep, or the network is blocked.
  - **No agent:** VMs that are running without one.
  - **Outdated:** agents older than the version vCentral carries, plus a count per version.
- **VMware Tools** states, **VMs per ESXi host**, and **VMs powered off for 10 / 15 / 30 / 90+ days**.
- **Housekeeping:** VMs whose owner is unknown, VMs marked critical, and the number of clusters.

**Right-sizing tab** (works without an agent)

vCentral looks at the hourly CPU and memory figures vCenter keeps for every running VM over 7, 14, 30 or 90 days.
It uses the **95th percentile**: the level the VM stays under 95% of the time, so short spikes don't count.

| Finding | Rule | What to do |
|---|---|---|
| **Over-utilised** | CPU above 80% or memory above 90% most of the time | Give it more vCPU / RAM (the suggestion aims at about 60% CPU and 70% memory) |
| **Under-utilised** | CPU below 20% or memory below 30% almost always | It can be made smaller |
| **Idle** | Almost no CPU at all (95th percentile below 3%, never above 20%) | Ask the owner whether it is still needed |
| **Right-sized** | In between | Nothing |

- A VM needs **3 days** of data before it is judged.
- **Reclaimable** shows what shrinking the under-utilised and idle VMs would free.
- vCenter's memory figure ("active memory") usually **understates** what a VM really needs. Without an agent,
  memory suggestions are therefore kept cautious. With an agent, the agent's real memory figure is used instead.
- Resizing a VM needs a restart. Treat suggestions as a starting point and check with the owner first.
- Each VM page has a **Right-sizing** card, and **Reports → Right-sizing** exports the whole list.

### 4.3 Virtual machines

The list of every VM: power, agent, OS, IP (or last known IP), owner, CPU / memory / fullest disk, host and folder.

**Filters** (all saved in the address bar, so you can bookmark or share a view; **Export CSV** exports exactly what
you see):

| Question | Filter |
|---|---|
| Which VMs have been **off for 10 / 15 / 30 days** or more? | *Off for…* (7–180+ days); the *Off since* column shows the date |
| Which VMs were **created recently**? | *Created within…* (1–90 days) |
| **Who created** this VM? | The *Created by* column / filter: the vCenter user from the VM's creation, clone or deploy event |
| VMs without an owner, critical VMs, VMs without an agent | The matching filters |
| Linux / Windows, running / off, health problems | The matching filters |

*Created by* is kept even if the owner changes later. VMs older than vCenter's event history (about 30 days by
default) show it only if it was recorded while vCentral was running.

**Columns** can be resized by dragging their edge, like in a spreadsheet.

**VM page** (click a VM):
- Usage graphs from 1 hour to 90 days, network and disk I/O, disks, top processes.
- Installed software, services and listening ports (with an agent).
- IPs and MACs, **owner and notes**, the **Critical** switch, and the full **change history**.
- **Right-sizing** and **Vulnerabilities** cards, and the **Patching** policy.
- **Connect (SSH / RDP)** in the browser, and **Run a script**.
- VMware Tools status with **Install / Start / Upgrade**, and **Wake up** for a sleeping Windows VM.

**How the owner is found:** the first one available of:
1. Set by hand in vCentral.
2. The vCenter custom attribute `Owner`.
3. The account that created the VM in vCenter.

### 4.4 Infrastructure

vCenter and the ESXi hosts, kept separate from the VM list.

- **vCenter Server:**
  - Version, uptime, appliance health (CPU, memory, storage, database).
  - Its **services** with **Start / Restart / Stop** (admins).
  - Core services (vpxd, database, SSO…) ask you to type the service name first, because restarting them takes vCenter
    offline for a few minutes.
  - Every action is in the audit log.
- **ESXi hosts** (monitoring only): connection and maintenance state, version, CPU / memory, datastores, VMs,
  alarms, hardware sensors and host services.

New ESXi hosts added to vCenter appear here automatically with the next sync.

### 4.5 Vulnerabilities

Known vulnerabilities (CVEs) on every VM **with an agent**, found **without scanning**:

- **Linux:** the agent reports its installed packages. Once a day vCentral downloads the security advisories for the
  distributions you run (Ubuntu, Debian, AlmaLinux, Rocky, RHEL) and compares versions. Other distributions use the
  security updates their own package manager reports.
- **Windows:** the agent asks Windows Update which security updates are missing, each with its CVEs and severity.
- **FreeBSD / pfSense:** `pkg audit`.
- When a package is updated, the finding is marked **fixed**. It is kept rather than deleted, so trends show progress.

**Tabs:**

| Tab | Shows |
|---|---|
| **Overview** | Open findings by severity, **Exploited** (on CISA's list of vulnerabilities attackers are using), fixes available, the 30-day trend, the most at-risk VMs and the most affected packages |
| **Vulnerabilities** | Every CVE / advisory / KB. Filter by severity, *Exploited only*, *Fix available*, source. Search by CVE, package or KB |
| **VMs** | Per VM: counts by severity, exploited, fixable, pending updates. Tick VMs to **Install updates** |
| **Packages** | Per package: worst severity, VMs affected, version that fixes it, and **Update on N VMs** |
| **Data sources** | Which advisory feeds are loaded, when, and how many VMs each covers |

**Click a CVE to understand it.** The CVE panel shows:
- **What it is:** the official description, plus **one plain-words line** such as *"can be attacked over the
  network without logging in and without anyone clicking anything"*.
- **Warnings:**
  - When attackers are **already exploiting it**, with CISA's fix-by date.
  - When **exploit code is public**.
- **Severity score (CVSS)** with each part explained, for example *Attack vector: Network*, *Privileges required:
  None*. Risky parts are highlighted.
- **Exploit likelihood (EPSS):** the chance it is exploited anywhere in the next 30 days, and how that compares with
  other CVEs.
- **Weakness (CWE):** the kind of programming mistake.
- **In this estate:** every VM that has or had it, the installed version and the version that fixes it.
- **Distribution advisories** and **references**: patches and vendor advisories first, then exploit write-ups.

You can open it from the list, from a VM's vulnerabilities, or from the CVE numbers inside an advisory or Windows KB.
To look up any CVE, type it in the search box. If no VM has it, click **Look up anyway**.

**Which to fix first:**
1. **Exploited** (pink tag).
2. **Critical / High** with a **fix available** and high exploit likelihood.
3. The rest, by severity.

Many Linux findings have **no fix yet** from the distribution. Use *Fix available* to see what updating will actually
remove.

### 4.6 Patching and updating packages

**Ways to start a patch run:**

| Want to… | Do this |
|---|---|
| Install all security updates on some VMs | Vulnerabilities → **VMs**, tick the VMs, **Install updates** |
| Update **one package on one VM** | VM page → Vulnerabilities → **Update** on that row |
| Update **one package on every VM that has it** | Vulnerabilities → **Packages** → **Update on N VMs** |

**Options in the patch window:**
- **What:** *Security updates*, *All updates*, or *Only these packages*.
  - On Ubuntu/Debian, naming `openssl` also updates the libraries built from it (`libssl3`…).
  - On Windows you can name KB numbers.
- **Reboot:** *never*, *if needed*, or *always*. A reboot happens 2 minutes after the run, so the result reaches
  vCentral first.
- **Exclusions:** packages or KBs never to touch (wildcards allowed, e.g. `nginx*`).
- **Start time:** wait for a maintenance window.
- **Preview:** for each VM, the updater that will run, how many updates are pending, and why a VM is skipped.

**Safety rules built in:**
- **Vendor appliances are monitor-only:** pfSense, OPNsense and QRadar are never patched by vCentral (use the
  vendor's tools). An admin can override this per VM (VM page → Patching → *Allow*).
- **Products are protected:** on Wazuh and Splunk hosts the product packages are excluded automatically, and OS
  patches still apply. Each VM can have its own *never update* list.
- **Approval:** patch runs and software installs wait on **Approvals** until an admin approves. By default, the
  approver must be a different admin than the one who asked.

After a run, the agent reports its packages again, so fixed vulnerabilities close within minutes.

### 4.7 Approvals

Patch runs and software installs that are waiting for approval.

- Approvers see **who asked, which VMs, the options, and the exact script** (under *Show the script*).
- **Approve** (with an optional note) or **Reject** (with a reason, which the requester sees).
- A run with a start time waits until then after approval, shown as *Scheduled*.
- Settings → *Approval for patching and software installs* and *Who may approve* control this. Every admin is
  emailed when these rules change.

### 4.8 Software

A library of installers that vCentral can install on VMs through their agents.

1. **Upload** a file (up to 4 GB): MSI, MSU, EXE, PS1, BAT/CMD, DEB, RPM, SH, RUN/BIN, FreeBSD pkg, or ZIP/TAR with
   your own install command.
2. vCentral writes a **silent install script** for the type, for example `msiexec /i … /qn /norestart` or
   `apt-get install ./file.deb`.
   - For **EXE** files, enter the vendor's silent switch (`/S`, `/quiet`, `/VERYSILENT`…).
3. **Deploy** to chosen VMs.
   - Each agent downloads the file from vCentral, checks it was not changed, installs it and deletes the file.
   - VMs with the wrong OS are skipped with a reason.

Installs need approval like patch runs. Windows exit codes 3010/1641 ("reboot needed") count as success.

### 4.9 IP & subnets

A map of every address in your networks and what holds it, so you never hand out an address that is in use.

| Shown as | Meaning |
|---|---|
| VM | A VM holds it (reported by VMware Tools or seen by the network scan) |
| Infrastructure | Gateways, DNS servers, ESXi hosts, vCenter: never offered as free |
| Template | Used by a VM template |
| Reserved | Set aside by hand (e.g. a DHCP pool or a printer) |
| Powered-off VM | The last IP of a VM that is off: it takes it back when started. Shows how long it has been off |
| Other device | Something answered the network scan in the last 24 hours but is not a VM |
| **Free** | Nothing claims it |
| **Probably free** (dashed outline) | Counted as free, with only old evidence: a device that has not answered for over 24 hours, or a VM powered off for longer than *Settings → Powered-off VMs keep their IP for*. Hover to see which |

- **Networks tab** (admins): add or edit networks: CIDR, name, gateway, DNS, VLAN. Currently 192.168.14.0/24
  (gateway .14.1) and 192.168.15.0/24 (gateway .15.1). A new network or host subnet needs no restart.
- **Conflicts** are highlighted, for example something answering on a powered-off VM's address.
- The **network scan** (every 15 minutes by default, can be switched off in Settings) pings the addresses in your
  networks and checks which devices the vCentral server can see on the local network right now. Only devices
  confirmed live count; one that has left stops holding its address after 24 hours. Tell your security team, as their
  tools may notice the scan.
- **Powered-off VMs** keep their address as long as they exist by default. If old powered-off VMs block addresses
  you want to reuse, set *Settings → Powered-off VMs keep their IP for* to 30–180 days. Before reusing such an
  address, check the VM does not have a static IP configured, or it will clash when started.

### 4.10 Agents

Every agent, whether it is reporting, which VM it belongs to, and its version.

- **Offline agents** show **why**: VM powered off, VM asleep (with a **Wake up** button), service stopped, or not
  heard from for some time.
- **Enrollment tokens:** create a token and copy the ready-made install command (Linux, Windows, FreeBSD/pfSense).
  - Tokens always expire: choose 1, 7, 30 or 90 days.
  - *Template* tokens last up to a year: install on a VM template once, and every VM deployed from it enrols
    itself.
- **Agents update themselves automatically.** When vCentral carries a newer agent, outdated agents that are online
  update in batches of 20, every few minutes, with no clicks. Agents that are offline update when they come back.
  - The *Version* column shows the progress: *updating soon*, *updating*, *will retry* (after a failure, within the
    hour), or *update by hand* (failed 3 times, too old to update itself, or installed with `--disable-tasks`).
  - **Update all now** updates every outdated agent immediately.
  - Switch to manual updates in *Settings → Agent updates*.
  - Agents only need updating when the agent itself changes, not every time vCentral is upgraded.
- **Revoke** stops accepting an agent's reports immediately. **Link VM** attaches an agent to its VM by hand.

### 4.11 Onboarding

Running VMs that do not have the agent yet, with their owner, how long they have been without one, VMware Tools
status and the last install attempt.

**Install the agent:**
- **Through VMware Tools:** type the VM's admin login once. It is used for this install only and never saved.
  This works even when the VM's network is blocked.
- **One-time command:** copy it and run it on the VM.

**When an install fails**, the window explains *what happened, why and how to fix it*, with the technical error
underneath. Common causes:
- The VM cannot reach vCentral on port 443.
- A wrong password.
- sudo is not allowed, or a broken sudoers file on the VM.
- Security software inspecting HTTPS (a "certificate mismatch").

The **onboarding digest** (Settings) regularly sends the admin team a list of VMs still without an agent, grouped by
owner.

### 4.12 Owners

Suggestions for the owners of VMs whose owner is unknown, based on vCenter's recent events: who created, powered on,
or used the console of each VM.
- Every suggestion has a confidence level (**High / Medium / Low**) and a reason.
- Accept suggestions one by one, all high-confidence ones at once, or set an owner for selected VMs.

### 4.13 Tasks, Script library and Schedules

Run scripts on VMs through their agents.

- **Tasks → Run a task:**
  - Pick VMs: one VM, a selection, or a filter (Linux/Windows, critical, name, folder).
  - Write a **bash** script (runs as root on Linux) and/or a **PowerShell** script (runs as SYSTEM on Windows).
  - Watch live output, the exit code and the duration per VM.
  - Cancel, **re-run on the failed VMs**, or delete old tasks.
- **Script library:**
  - Saved scripts. Includes starter scripts: disk usage, top processes, pending updates, failed services, restart a
    service, install VMware Tools…
  - Upload `.sh`, `.py`, `.ps1`, `.bat` files, and export or import the whole library.
- **Variables:** write `{{NAME}}` in a script (without quotes around it), and vCentral asks for the value when it
  runs. Values are always inserted safely, so they can never add commands. Scripts that place a variable where it
  could run as code are refused when saved.
- **Schedules:** run a library script on a cron schedule (UTC) on VMs chosen by a filter.

**Why this is safe:**
- Every task is **signed** when a person creates or approves it.
- Agents only run tasks with a valid signature, meant for them, not expired and not run before.
- Someone who can only change the database cannot make agents run anything.

### 4.14 Remote access (SSH / RDP in the browser)

On a VM page, **Connect** opens SSH or RDP in the browser, with no client software. It includes Ctrl+Alt+Del,
clipboard and full screen.
- Type the VM's own login. It is used for that session only and never saved.
- Sessions can only go to the VM's own addresses inside your networks.
- Every session is recorded in the audit log.
- For a VM with no IP, use **VMware Remote Console** (link in the same window).

### 4.15 Reports

Open any report to view, filter and sort it, then **Download CSV** (opens in Excel) or **Print / PDF**:

- VM inventory and VMs by owner.
- Current problems and agent coverage.
- New and deleted VMs, and powered-off VMs.
- Resource usage, Right-sizing and VMware Tools.
- IP address usage and task history.
- Vulnerabilities.

Every download is recorded in the audit log.

### 4.16 Activity, Audit log, Users, Settings

- **Activity:** VMs created, deleted, powered on/off, renamed, resized or changing IP.
- **Audit log** (admins): every sign-in (and failed attempt), task, approval, patch, install, upload, setting and user
  change.
- **Users** (admins): accounts and roles, sign-up requests, unlocking accounts.
- **Settings:**
  - Agent metrics interval (10 s – 1 min) and inventory interval (15 min – 6 h).
  - vCenter sync interval and the network scan.
  - How long powered-off VMs keep their IP, and automatic or manual agent updates.
  - Sign-up, and approval rules.
  - Onboarding digest, email and Google Chat tests.

---

## 5. How-to recipes

**Find VMs that have been off for 30 days and export them**
Deep dive → *Powered off for* → **30+ days** (or Virtual machines → *Off for 30+ days*) → **Export CSV**.

**Find out who created a VM**
Virtual machines → *Created by* column (or the filter). On the VM page, see **History**.

**Fix one dangerous CVE everywhere**
1. Vulnerabilities → search the CVE → click it.
2. Read *What it is*, check the exploit warnings, and look at **In this estate**.
3. Go to **Packages**, find the package and click **Update on N VMs**.
4. Choose *Reboot: if needed* and a start time.
5. Another admin approves it on **Approvals**.
6. When the run finishes, the findings move to *fixed*.

**Install an MSI on 20 Windows VMs**
1. Software → **Upload** the MSI.
2. **Deploy**: pick the VMs.
3. Another admin approves the install.
4. Follow progress on Tasks.

**Get the agent onto a new VM**
Onboarding → the VM → **Install** (through VMware Tools, or copy the one-time command).

**A Windows VM shows "Tools not running" and no IP**
It is probably asleep. Click **Wake up** (Agents → Offline, or the VM page). Agent 0.6.1 and later keeps Windows
from falling asleep on its own.

**Decide which VMs to shrink**
Deep dive → Right-sizing → *Under* and *Idle*. Check with the owner, then resize in vCenter during a maintenance
window.

---

## 6. Words used in vCentral

| Term | Meaning |
|---|---|
| **Agent** | The small vCentral service inside a VM |
| **VMware Tools** | VMware's own guest service. Gives vCenter the VM's IP and disk usage |
| **CVE** | A public ID for one vulnerability, e.g. CVE-2024-6387 |
| **CVSS** | A 0–10 severity score: 9+ critical, 7+ high, 4+ medium, below 4 low |
| **Exploited / KEV** | On CISA's Known Exploited Vulnerabilities list: attackers are using it now |
| **EPSS** | The probability a CVE is exploited in the next 30 days |
| **CWE** | The type of programming mistake behind a vulnerability |
| **Fixable** | A fixed version of the package exists |
| **Advisory** | A distribution's security notice (e.g. USN, DSA, ALSA, RHSA), often covering several CVEs |
| **95th percentile (p95)** | The level a VM stays under 95% of the time; ignores short spikes |
| **Monitor-only** | vCentral watches but never patches it (vendor appliances) |
| **Template token** | A long-lived enrolment token for VM templates |
| **Critical VM** | A VM marked as must-always-be-up; its problems are raised as critical |

---

## 7. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| A VM has no CPU/disk figures | VMware Tools is not running. Use **Install / Start** next to the Tools status |
| Agent shows *not reporting* | The service stopped, the VM is asleep, or a firewall blocks port 443 to vCentral. On the VM: `vcentral-agent status` |
| Agent install: *certificate mismatch* | Security software on the VM inspects HTTPS. Exclude vCentral's address from inspection, or use *Try again without certificate pinning* |
| Agent install: sudo error | The VM's sudoers configuration is broken or the user is not allowed sudo. Fix it on the VM (see the error details) |
| A task shows *Not sealed* | It was waiting while vCentral was upgraded. Re-run it |
| A VM is skipped by patching | The preview says why: appliance (monitor-only), policy *Block*, no agent, or agent too old |
| A CVE panel says details are not available | The vCentral server cannot reach NVD / OSV.dev. Your own findings still show |
| *Wake up* says a privilege is missing | Give vCentral's vCenter role *Virtual machine → Interaction → Inject USB HID scan codes* |
| An address you know is free is shown as taken | Hover it on the map: it names what holds it. A powered-off VM: shorten *Settings → Powered-off VMs keep their IP for*. A template or reservation: change it there. An *Other device*: something really answered in the last 24 hours |
| An agent shows *update by hand* | Hover the tag for the reason. Use **Update** on its row for a one-line command to run on the VM |
| Right-sizing says "needs 3 days of data" | The VM is new or was off. Wait until vCenter has 3 days of hourly figures |

---

## 8. Data, privacy and security

- **What vCentral stores:**
  - VM data from vCenter and the agents (names, IPs, MAC addresses, software, processes).
  - Owner and creator account names.
  - User accounts and the audit log.
- **What leaves the vCentral server:**
  - Advisory feeds and CVE look-ups. Only the CVE number is sent.
  - Email and Google Chat messages you configure.
  - Nothing about your VMs is sent to these services.
- Owner names, account names, IP and MAC addresses can be **personal data** under GDPR and CCPA. Limit Viewer accounts
  to people who need them, keep sign-up approval on, and apply your normal retention rules. Metrics are kept for 7
  days in full and 180 days as hourly averages.
- **Built-in protections:**
  - Approval for patching and installs, and signed tasks.
  - Account lockout and idle sign-out.
  - Remote access limited to each VM's own addresses.
  - Strict browser security headers.
  - A full audit log.
