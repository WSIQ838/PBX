#!/usr/bin/env bash
# This script only operates on an ephemeral GitHub-hosted WebRTC job. It must
# never configure the owner's Windows or Linux server.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${PBX_DISPOSABLE_BROWSER:-}" == 1 &&
   "${COMPOSE_PROJECT_NAME:-}" =~ ^pbx-ci-webphone-[0-9]+-[0-9]+$ &&
   "${PBX_TURN_URL:-}" == 'turns:relay.example.test:5349?transport=tcp' ]] ||
  { echo 'Refusing non-disposable TURN setup' >&2; exit 1; }
folder=/tmp/pbx-ci-turn
relay=10.77.88.2
listener=127.0.0.1
peer=10.77.88.1
case "${1:-}" in
 stop)
   if sudo test -f "$folder/runtime/pid"; then
     pid=$(sudo cat "$folder/runtime/pid")
     if [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$(ps -p "$pid" -o comm= 2>/dev/null || true)" == turnserver ]]; then
       sudo kill "$pid" || true
     fi
   fi
   if id turnserver >/dev/null 2>&1; then
     uid=$(id -u turnserver)
     for dst in "$peer" 172.29.88.10; do
       sudo iptables -D OUTPUT -p udp -d "$dst" --dport 10000:10200 -m owner ! --uid-owner "$uid" -j REJECT 2>/dev/null || true
     done
     sudo iptables -D OUTPUT -m owner --uid-owner "$uid" -j PBX_CI_TURN 2>/dev/null || true
     sudo iptables -F PBX_CI_TURN 2>/dev/null || true
     sudo iptables -X PBX_CI_TURN 2>/dev/null || true
     sudo ip6tables -D OUTPUT -m owner --uid-owner "$uid" -j REJECT 2>/dev/null || true
   fi
   sudo ip addr del "$relay/32" dev lo 2>/dev/null || true
   sudo ip addr del 10.77.88.3/32 dev lo 2>/dev/null || true
   sudo sed -i '/# pbx-ci-turn$/d' /etc/hosts
   if command -v certutil >/dev/null; then
     for db in "$HOME/.pki/nssdb" "$HOME/.local/share/pki/nssdb"; do
       if [[ -d "$db" ]]; then certutil -D -d "sql:$db" -n pbx-ci-turn-root 2>/dev/null || true; fi
     done
   fi
   if [[ -e /usr/local/share/ca-certificates/pbx-ci-turn.crt ]]; then
     sudo rm -f /usr/local/share/ca-certificates/pbx-ci-turn.crt
     sudo update-ca-certificates >/dev/null
   fi
   sudo rm -rf "$folder"
   exit 0;;
 start) ;;
 *) echo 'Expected start or stop' >&2; exit 1;;
esac
[[ ! -e "$folder" && -f /tmp/pbx-ci-turn-secret ]]
# Prevent the distro package from ever starting an unrestricted default service.
sudo systemctl mask coturn.service
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends coturn libnss3-tools
! systemctl is-active --quiet coturn.service
uid=$(id -u turnserver)
# A distinct non-loopback relay address carries UDP to Asterisk. TCP/TLS
# listens on true loopback so Chromium's TURN socket/interface consistency
# check accepts the local TCP source rather than rejecting a synthetic alias.
sudo ip addr add "$relay/32" dev lo
sudo ip addr add 10.77.88.3/32 dev lo # synthetic denied peer remains runner-local
printf '%s relay.example.test # pbx-ci-turn\n' "$listener" | sudo tee -a /etc/hosts >/dev/null
mkdir -m 700 "$folder"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=PBX CI TURN Root' \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -keyout "$folder/ca.key" -out "$folder/ca.crt" 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=relay.example.test' \
  -keyout "$folder/relay.key" -out "$folder/relay.csr" 2>/dev/null
printf 'subjectAltName=DNS:relay.example.test\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n' > "$folder/leaf.ext"
openssl x509 -req -in "$folder/relay.csr" -CA "$folder/ca.crt" -CAkey "$folder/ca.key" \
  -CAcreateserial -days 1 -extfile "$folder/leaf.ext" -out "$folder/relay.crt" 2>/dev/null
rm -f "$folder/ca.key" "$folder/ca.srl"
sudo install -m 644 "$folder/ca.crt" /usr/local/share/ca-certificates/pbx-ci-turn.crt
sudo update-ca-certificates >/dev/null
# Chromium M146+ may use the newer NSS directory; cover both supported
# locations on this disposable runner, while leaving certificate checks on.
for db in "$HOME/.pki/nssdb" "$HOME/.local/share/pki/nssdb"; do
  mkdir -p "$db"
  if [[ ! -e "$db/cert9.db" ]]; then certutil -N --empty-password -d "sql:$db"; fi
  certutil -A -d "sql:$db" -n pbx-ci-turn-root -t 'C,,' -i "$folder/ca.crt"
done
# Isolate the dedicated daemon's entire IP egress at the firewall as well as
# TURN's own peer ACL. Docker may DNAT the exact published PBX RTP port.
sudo iptables -N PBX_CI_TURN
sudo iptables -A PBX_CI_TURN -o lo -p tcp -s "$listener" --sport 5349 -m conntrack --ctstate ESTABLISHED -j ACCEPT
sudo iptables -A PBX_CI_TURN -p udp -d "$peer" --dport 10000:10200 -j ACCEPT
sudo iptables -A PBX_CI_TURN -p udp -d 172.29.88.10 --dport 10000:10200 -m conntrack --ctorigdst "$peer" --ctorigdstport 10000:10200 -j ACCEPT
sudo iptables -A PBX_CI_TURN -j REJECT
sudo iptables -I OUTPUT 1 -m owner --uid-owner "$uid" -j PBX_CI_TURN
sudo ip6tables -I OUTPUT 1 -m owner --uid-owner "$uid" -j REJECT
# The relay phase must not succeed by sending browser UDP directly to the
# published PBX address or its container. Block that path for every other UID.
for dst in "$peer" 172.29.88.10; do
  sudo iptables -I OUTPUT 1 -p udp -d "$dst" --dport 10000:10200 -m owner ! --uid-owner "$uid" -j REJECT
done
python3 - <<'PYBLOCK'
import errno,socket
for destination in (("10.77.88.1",10000),("172.29.88.10",10000)):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        try:sock.sendto(b"pbx ci direct path refusal",destination)
        except OSError as exc:assert exc.errno in (errno.EPERM,errno.EACCES,errno.ECONNREFUSED),exc
        else:raise AssertionError("Non-relay process was able to send direct media")
print("Verified direct media refusal for non-relay processes")
PYBLOCK
# Verify the UID-level egress filter independently of coturn using two
# runner-local synthetic destinations: wrong peer, and right peer/wrong port.
sudo -u turnserver python3 - <<'PYBLOCK'
import errno,socket
for destination in (("10.77.88.3",10000),("10.77.88.1",9999)):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        try:sock.sendto(b"pbx ci synthetic firewall check",destination)
        except OSError as exc:assert exc.errno in (errno.EPERM,errno.EACCES,errno.ECONNREFUSED),exc
        else:raise AssertionError("Relay UID was able to send outside approved media scope")
print("Verified relay UID egress refusal for both wrong peer and wrong port")
PYBLOCK
# Keep the generated secret out of arguments and logs. Only the daemon user
# can read the config and leaf key.
secret=$(cat /tmp/pbx-ci-turn-secret)
[[ "$secret" =~ ^[A-Za-z0-9_-]{32,128}$ ]]
umask 077
cat > "$folder/relay.conf" <<EOF
listening-ip=$listener
relay-ip=$relay
tls-listening-port=5349
realm=relay.example.test
cert=$folder/relay.crt
pkey=$folder/relay.key
use-auth-secret
static-auth-secret=$secret
no-udp
no-tcp
no-dtls
no-tcp-relay
no-cli
no-stun
no-multicast-peers
no-tlsv1
no-tlsv1_1
denied-peer-ip=0.0.0.0-255.255.255.255
denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff
allowed-peer-ip=$peer
min-port=49160
max-port=49200
user-quota=4
total-quota=10
relay-threads=1
pidfile=$folder/runtime/pid
log-file=stdout
EOF
unset secret
# Folder must stay writable to the runner for its CA read and teardown, but
# only the dedicated daemon may read its private config/key.
chmod 711 "$folder"
chmod 644 "$folder/ca.crt" "$folder/relay.crt"
sudo chown turnserver "$folder/relay.conf" "$folder/relay.key"
sudo install -d -o turnserver -m 700 "$folder/runtime"
# Daemon is unprivileged; foreground process exits with runner cleanup.
sudo -u turnserver turnserver -c "$folder/relay.conf" > "$folder/relay.log" 2>&1 &
for i in $(seq 1 40); do
  if timeout 2 openssl s_client -connect "$listener:5349" -servername relay.example.test \
     -verify_hostname relay.example.test -verify_return_error -CAfile "$folder/ca.crt" </dev/null >/dev/null 2>&1; then
    echo 'Restricted private TURN TLS listener is ready'
    exit 0
  fi
  sleep 1
done
echo 'Restricted TURN TLS listener did not become ready' >&2
tail -40 "$folder/relay.log" >&2
exit 1
