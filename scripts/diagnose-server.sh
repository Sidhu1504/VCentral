#!/bin/sh
# vCentral server health report (native install). Read-only: changes nothing, restarts nothing.
#   sudo sh diagnose-server.sh [hours]        default: the last 24 hours
# Prints a summary and saves it to /tmp/vcentral-diagnose-<time>.txt.
# Secrets are never printed (only the names of the settings in /etc/vcentral/vcentral.env). Client addresses are
# counted, not listed. Review the file before sharing it outside your team.
HOURS=${1:-24}
case "$HOURS" in ''|*[!0-9]*) echo "usage: sudo sh $0 [hours]"; exit 2 ;; esac
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo (journal, nginx logs and PostgreSQL need root)."; exit 2; }
OUT=/tmp/vcentral-diagnose-$(date +%Y%m%d-%H%M%S).txt
SINCE="$HOURS hours ago"
ACCESS=/var/log/nginx/access.log
ERRLOG=/var/log/nginx/error.log

section() { printf '\n===== %s =====\n' "$*"; }
logs_since() {  # nginx access log lines (current and rotated .1) newer than $HOURS
    { [ -f "$ACCESS.1" ] && cat "$ACCESS.1"; cat "$ACCESS" 2>/dev/null; } | awk -v since="$(date -d "$SINCE" +%s)" '
        BEGIN { split("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec", m, " "); for (i = 1; i <= 12; i++) mon[m[i]] = i }
        match($0, /\[[0-9]+\/[A-Za-z]+\/[0-9]+:[0-9:]+/) {
            t = substr($0, RSTART + 1, RLENGTH - 1); split(t, a, "[/:]")
            ts = mktime(a[3] " " mon[a[2]] " " a[1] " " a[4] " " a[5] " " a[6])
            if (ts >= since) print
        }'
}

{
echo "vCentral diagnosis $(date -Is) on $(hostname), last $HOURS hours"

section "Services"
for s in vcentral-api vcentral-worker postgresql nginx; do
    systemctl show "$s" -p ActiveState -p SubState -p NRestarts -p Result -p ActiveEnterTimestamp -p MemoryCurrent 2>/dev/null \
        | tr '\n' ' ' | sed "s/^/$s: /"; echo
done

section "Starts and stops (from systemd)"
# systemd's own messages are few, so this is fast however much the services log.
journalctl _PID=1 --since "$SINCE" -o short-iso 2>/dev/null \
    | grep -E "vcentral-(api|worker)\.service|Reached target|Startup finished|Shutting down|Powering off|Rebooting" \
    | grep -E "Started|Stopping|Stopped|Main process exited|Failed with result|Killed|Scheduled restart|Deactivated|Consumed|Startup finished|Shutting down|Rebooting" \
    | tail -40
echo "-- reboots --"
last -x reboot shutdown 2>/dev/null | head -8

section "Out-of-memory kills (kernel)"
journalctl -k --since "$SINCE" -o short-iso 2>/dev/null | grep -iE "out of memory|oom-kill|killed process" | tail -10 || true
echo "(nothing above = no OOM kills)"

section "Machine"
uptime; nproc | sed 's/^/CPUs: /'; free -m; df -h / /var/lib/postgresql /var/log 2>/dev/null | sort -u
journalctl --disk-usage 2>/dev/null
echo "API process:"; ps -o pid,rss,nlwp,pcpu,etime,args -C uvicorn 2>/dev/null
echo "Worker process:"; ps -eo pid,rss,nlwp,pcpu,etime,args | grep "[a]pp.worker"
for p in $(pgrep -f "uvicorn app.main" 2>/dev/null); do echo "API open files: $(ls /proc/$p/fd 2>/dev/null | wc -l) (limit $(awk '/open files/ {print $4}' /proc/$p/limits))"; done

# The API's journal is mostly one access line per HTTP request (uvicorn), which makes it huge. Read each service's
# journal ONCE (at most 5 minutes), count the access lines per hour and keep everything else for the error summary.
TMPD=$(mktemp -d); trap 'rm -rf "$TMPD"' EXIT
for s in vcentral-api vcentral-worker; do
    echo "(reading the $s journal; this can take a few minutes)" >&2
    t0=$(date +%s)
    timeout 300 journalctl -u "$s" --since "$SINCE" -o short-iso --no-pager 2>/dev/null | awk -v rest="$TMPD/$s" -v hours="$TMPD/$s.hours" '
        / HTTP\/1\.[01]" [0-9][0-9][0-9]/ {
            n++; h[substr($1, 1, 13)]++
            if ($0 ~ /" 5[0-9][0-9] /) print >> rest   # server errors stay in the summary
            next
        }
        { print >> rest }
        END { for (k in h) print k, h[k] > hours; print n + 0 > (hours ".total") }'
    [ $(( $(date +%s) - t0 )) -ge 299 ] && echo "NOTE: stopped reading the $s journal after 5 minutes; the summary below is partial."
    touch "$TMPD/$s" "$TMPD/$s.hours" "$TMPD/$s.hours.total"
done
section "API request volume (uvicorn access lines in the journal)"
echo "total: $(cat "$TMPD/vcentral-api.hours.total") requests; per hour (UTC):"
sort "$TMPD/vcentral-api.hours" | tail -"$HOURS"

section "API errors: most frequent (journal)"
grep -E "ERROR|Error|Exception|Timeout|QueuePool|OperationalError|too many|refused|WARNING| 5[0-9][0-9] " "$TMPD/vcentral-api" \
    | cut -d' ' -f3- \
    | sed -E 's/[0-9a-f]{8}-[0-9a-f-]{27}/<uuid>/g; s/([0-9]{1,3}\.){3}[0-9]{1,3}(:[0-9]+)?/<ip>/g; s/[0-9]+/N/g' \
    | sort | uniq -c | sort -rn | head -25
echo "-- last traceback --"
grep -B2 -A25 "Traceback" "$TMPD/vcentral-api" | tail -40

section "Worker errors: most frequent (journal)"
grep -E "ERROR|Exception|raised|missed by|skipped|Timeout|OperationalError|WARNING" "$TMPD/vcentral-worker" \
    | cut -d' ' -f3- \
    | sed -E 's/([0-9]{1,3}\.){3}[0-9]{1,3}/<ip>/g; s/[0-9]+/N/g' \
    | sort | uniq -c | sort -rn | head -20
echo "-- last traceback --"
grep -B2 -A25 "Traceback" "$TMPD/vcentral-worker" | tail -40

section "Requests through nginx (status codes)"
if [ -r "$ACCESS" ]; then
    logs_since > /tmp/.vc_access.$$
    echo "requests: $(wc -l < /tmp/.vc_access.$$), agent reports: $(grep -c 'POST /api/agent/report' /tmp/.vc_access.$$), distinct clients: $(awk '{print $1}' /tmp/.vc_access.$$ | sort -u | wc -l)"
    echo "-- by status --"
    awk '{print $9}' /tmp/.vc_access.$$ | sort | uniq -c | sort -rn | head
    echo "-- failures (4xx except 401/404, 5xx, 499 client gave up) by endpoint --"
    awk '$9 ~ /^(5..|499|408|413|429)$/ {split($7, u, "?"); p = u[1]; gsub(/\/[0-9]+/, "/N", p); gsub(/\/[0-9a-f-]{36}/, "/<id>", p); print $9, $6, p}' /tmp/.vc_access.$$ \
        | tr -d '"' | sort | uniq -c | sort -rn | head -20
    echo "-- failures per hour (5xx and 499) --"
    awk '$9 ~ /^(5..|499)$/ {print substr($4, 2, 14)}' /tmp/.vc_access.$$ | sort | uniq -c | tail -$HOURS
    echo "-- agent reports per hour (a dip = agents could not report) --"
    grep 'POST /api/agent/report' /tmp/.vc_access.$$ | awk '{print substr($4, 2, 14)}' | sort | uniq -c | tail -$HOURS
    rm -f /tmp/.vc_access.$$
else
    echo "no $ACCESS"
fi
echo "-- nginx error log (upstream problems) --"
grep -E "upstream timed out|connect\(\) failed|upstream prematurely closed|no live upstreams|worker_connections" "$ERRLOG" 2>/dev/null \
    | sed -E 's/client: [0-9.]+/client: <ip>/; s/^[0-9\/ :]+//; s/, server.*//' | sort | uniq -c | sort -rn | head -10

section "PostgreSQL"
psql_q() { sudo -u postgres psql -X -q -tA -F ' | ' -d vcentral -c "$1" 2>&1; }
echo "-- connections by state (vcentral) / max --"
psql_q "select coalesce(state,'?'), count(*) from pg_stat_activity where datname='vcentral' group by 1 order by 2 desc"
psql_q "show max_connections"
echo "-- queries running > 10 s --"
psql_q "select pid, now()-query_start as running, state, wait_event_type, left(regexp_replace(query,'\s+',' ','g'),120) from pg_stat_activity where datname='vcentral' and state<>'idle' and now()-query_start > interval '10 seconds' order by 2 desc limit 10"
echo "-- sessions waiting for a lock --"
psql_q "select count(*) from pg_stat_activity where datname='vcentral' and wait_event_type='Lock'"
echo "-- database size and largest tables --"
psql_q "select pg_size_pretty(pg_database_size('vcentral'))"
psql_q "select relname, pg_size_pretty(pg_total_relation_size(relid)), n_live_tup, n_dead_tup, last_autovacuum from pg_stat_user_tables order by pg_total_relation_size(relid) desc limit 8"
echo "-- PostgreSQL log (errors) --"
for f in /var/log/postgresql/postgresql-*-main.log; do [ -f "$f" ] && grep -E "FATAL|ERROR|too many|deadlock|out of memory" "$f" | sed -E 's/^[0-9-]+ [0-9:.]+ [A-Z]+ //; s/[0-9]+/N/g' | sort | uniq -c | sort -rn | head -10; done

section "Response time right now"
for path in /api/health /api/agent/manifest; do
    curl -sk -o /dev/null -w "$path via nginx: HTTP %{http_code} in %{time_total}s\n" --max-time 30 "https://127.0.0.1$path"
    curl -s -o /dev/null -w "$path direct to API: HTTP %{http_code} in %{time_total}s\n" --max-time 30 "http://127.0.0.1:8000$path"
done

section "Settings in /etc/vcentral/vcentral.env (names only)"
sed -n 's/^\([A-Z_][A-Z0-9_]*\)=.*/\1/p' /etc/vcentral/vcentral.env 2>/dev/null | tr '\n' ' '; echo
} 2>&1 | tee "$OUT"
chmod 600 "$OUT"
echo
echo "Saved to $OUT"
