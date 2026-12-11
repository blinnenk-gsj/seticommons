#!/bin/sh
# Watchdog, run by root from cron every 5 minutes (deploy/openseti.cron). It writes a short status report that
# people and the monitoring agent read, heals the safe cases by itself, and appends every alert and action to a log.
#   status:  /var/lib/openseti-status/status.txt   (world-readable; no secrets, no client addresses)
#   history: /var/log/openseti-watchdog.log        (one line per alert or action)
# Self-healing is limited to restarts: an unhealthy app copy is restarted only while the other copy is healthy,
# and Caddy is restarted only when the app copies are healthy but the site does not answer through it.
set -u
cd "${OPENSETI_DIR:-/opt/openseti}"
OUT=/var/lib/openseti-status
LOG=/var/log/openseti-watchdog.log
DOMAIN=$(sed -n 's/^OPENSETI_DOMAIN=//p' deploy/.env | tail -1)
mkdir -p "$OUT"
dc() { docker compose -f deploy/docker-compose.yml --env-file deploy/.env "$@"; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
note() { echo "$(now) $*" >> "$LOG"; }
alerts=""
warn() { alerts="$alerts
- $*"; }

health() {   # 0 when the app copy answers /healthz from inside its container
	dc exec -T "$1" python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=5)" >/dev/null 2>&1
}

# 1. containers and self-healing
app_ok=0; app2_ok=0
health app && app_ok=1
health app2 && app2_ok=1
if [ $app_ok = 0 ] && [ $app2_ok = 1 ]; then note "ACTION restart app (unhealthy; app2 healthy)"; dc restart app >/dev/null 2>&1; warn "app was unhealthy and was restarted"; fi
if [ $app2_ok = 0 ] && [ $app_ok = 1 ]; then note "ACTION restart app2 (unhealthy; app healthy)"; dc restart app2 >/dev/null 2>&1; warn "app2 was unhealthy and was restarted"; fi
if [ $app_ok = 0 ] && [ $app2_ok = 0 ]; then warn "BOTH app copies are unhealthy: the site is down (not restarted automatically)"; note "ALERT both app copies unhealthy"; fi
db_state=$(dc ps --format '{{.Service}} {{.Status}}' 2>/dev/null)
echo "$db_state" | grep -q '^db .*healthy' || { warn "database container is not healthy"; note "ALERT db not healthy"; }

# 2. the public site through Caddy (resolved locally, so DNS problems show separately)
site=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/healthz")
if [ "$site" != 200 ] && [ $app_ok = 1 ] && [ $app2_ok = 1 ]; then
	note "ACTION restart caddy (site answered $site, app copies healthy)"; dc restart caddy >/dev/null 2>&1
	warn "site answered $site through Caddy; Caddy was restarted"
elif [ "$site" != 200 ]; then warn "site answered $site through Caddy"; fi
dns=$(getent hosts "$DOMAIN" | awk '{print $1}' | head -1)
myip=$(curl -s --max-time 5 -H 'Metadata-Flavor: Google' http://169.254.169.254/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)
[ -n "$myip" ] && [ "$dns" != "$myip" ] && warn "DNS for $DOMAIN gives '$dns', this VM is $myip"

# 3. machine
disk=$(df -P / | awk 'NR==2{print $5}' | tr -d %)
[ "$disk" -ge 85 ] && warn "disk ${disk}% full"
mem=$(free -m | awk '/^Mem:/{printf "%d", 100*($2-$7)/$2}')
[ "$mem" -ge 90 ] && warn "memory ${mem}% used"
load=$(cut -d' ' -f1 /proc/loadavg); cpus=$(nproc)
awk -v l="$load" -v c="$cpus" 'BEGIN{exit !(l > 2*c)}' && warn "load $load on $cpus CPUs"

# 4. certificate, backups, maintenance
exp=$(echo | timeout 10 openssl s_client -servername "$DOMAIN" -connect 127.0.0.1:443 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)
days=""
[ -n "$exp" ] && days=$(( ($(date -d "$exp" +%s) - $(date +%s)) / 86400 ))
[ -n "$days" ] && [ "$days" -lt 14 ] && warn "TLS certificate expires in $days days"
last=$(ls -t /var/backups/openseti/openseti-db-*.dump 2>/dev/null | head -1)
bk_h=""
[ -n "$last" ] && bk_h=$(( ($(date +%s) - $(stat -c %Y "$last")) / 3600 ))
{ [ -z "$bk_h" ] || [ "$bk_h" -gt 30 ]; } && warn "last database backup is ${bk_h:-missing} hours old"
hz=$(curl -s --max-time 10 --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/healthz")
echo "$hz" | grep -q '"maintenance_stale":true' && warn "maintenance loop is stale"

# 5. errors in the last 10 minutes (counts only; the agent reads details with dc logs)
errs=$(dc logs --since 10m app app2 2>/dev/null | grep -cE 'ERROR|Traceback|CRITICAL')
[ "$errs" -ge 20 ] && warn "$errs error lines in app logs in the last 10 minutes"
st=$(curl -s --max-time 10 --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/api/v1/status")

state=OK
[ -n "$alerts" ] && state=ALERT
{
	echo "SETI Commons watchdog: $state at $(now)"
	echo "release $(cat RELEASE 2>/dev/null)  site $site  app $app_ok  app2 $app2_ok"
	echo "$db_state" | sed 's/^/container /'
	echo "disk ${disk}%  memory ${mem}%  load $load/$cpus  cert ${days:-?} days  backup ${bk_h:-?} h old  errors/10min $errs"
	echo "healthz $hz"
	echo "status $st" | cut -c1-600
	if [ -n "$alerts" ]; then printf 'alerts:%s\n' "$alerts"; fi
} > "$OUT/status.txt.tmp"
mv "$OUT/status.txt.tmp" "$OUT/status.txt"
chmod 644 "$OUT/status.txt"
[ -n "$alerts" ] && note "STATE ALERT:$(echo "$alerts" | tr '\n' ' ')"
exit 0
