#!/bin/sh
# Publish bounded status and optionally execute only approved queue membership actions.
set -eu
umask 022
rm -f /telemetry/status.txt /telemetry/queues.json /telemetry/queue-wallboard.json /telemetry/parking-status.json /telemetry/queue-history.json /telemetry/queue-hourly.json /telemetry/supervisor.json /telemetry/conferences.json /telemetry/recording-control.json /telemetry/live-calls.json /telemetry/voicemail-actions.json || true
startup_snapshot="$(python3 /usr/local/bin/stage_snapshot.py)"
started_revision="$(cat /run/asterisk/pbx-active/revision.json 2>/dev/null || printf '{}')"
snapshot_identity="${startup_snapshot##*/}"
# Do not start a plaintext snapshot in a TLS-only deployment or the reverse.
mode="${PBX_SIP_SECURITY:-udp}"
case "$mode" in
  tls-srtp)
    if ! printf '%s' "$started_revision" | grep -q '"sip_security"[[:space:]]*:[[:space:]]*"tls-srtp"' ||
       [ ! -r /run/pbx-tls/sip.crt ] || [ ! -r /run/pbx-tls/sip.key ]; then
      echo "TLS/SRTP requires a matching generated snapshot and readable SIP certificate/key." >&2; exit 1
    fi
    if [ "${PBX_SECURE_CARRIERS:-0}" = 1 ] && { [ ! -s /run/pbx-tls/carrier-ca.pem ] || [ ! -r /run/pbx-tls/carrier-ca.pem ]; }; then
      echo "Secure carrier mode requires the approved readable CA bundle." >&2; exit 1
    fi ;;
  wss-dtls)
    if ! printf '%s' "$started_revision" | grep -q '"sip_security"[[:space:]]*:[[:space:]]*"wss-dtls"' ||
       [ ! -r /run/pbx-tls/sip.crt ] || [ ! -r /run/pbx-tls/sip.key ] ||
       [ ! -r /run/asterisk/pbx-active/http-pbx.conf ] || [ ! -r /run/asterisk/pbx-active/rtp-ice.conf ]; then
      echo "WebRTC requires a matching generated snapshot, ICE mapping and readable WSS certificate/key." >&2; exit 1
    fi ;;
  udp)
    if printf '%s' "$started_revision" | grep -Eq '"sip_security"[[:space:]]*:[[:space:]]*"(tls-srtp|wss-dtls)"'; then
      echo "Generate a UDP-mode snapshot before starting the UDP engine." >&2; exit 1
    fi ;;
  *) echo "Unknown SIP security mode." >&2; exit 1 ;;
esac
report() {
    while :; do
        if uptime="$(timeout 5 asterisk -rx "core show uptime" 2>/dev/null)"; then
            if printf '%s' "$uptime" | grep -q "System uptime" && tmp="$(mktemp /telemetry/.status.XXXXXX)"; then
                {
                    printf '%s\n' "$(date +%s)"
                    printf '\nSnapshot identity at startup: %s\n' "$snapshot_identity"
                    printf 'Snapshot metadata at startup: %s\n\n' "$started_revision"
                    printf '=== Engine uptime ===\n%s\n\n' "$uptime"
                    printf '=== Active channels ===\n'
                    timeout 5 asterisk -rx "core show channels count" || true
                    printf '\n=== SIP endpoints ===\n'
                    timeout 5 asterisk -rx "pjsip show endpoints" || true
                    printf '\n=== SIP contacts ===\n'
                    timeout 5 asterisk -rx "pjsip show contacts" || true
                    printf '\n=== Queues (bounded) ===\n'
                    timeout 5 asterisk -rx "queue show" | head -c 32768 || true
                    printf '\n=== Outbound registrations ===\n'
                    timeout 5 asterisk -rx "pjsip show registrations" || true
                } > "$tmp" 2>&1
                chmod 644 "$tmp" && mv -f "$tmp" /telemetry/status.txt || rm -f "$tmp"
            fi
        fi
        python3 /usr/local/bin/queue_summary.py || true
        python3 /usr/local/bin/queue_history.py || true
        sleep 15
    done
}
/usr/local/bin/pbx-recordings prepare
report &
python3 /usr/local/bin/voice_mirror.py &
if [ -n "$startup_snapshot" ] && [ -r /run/asterisk/pbx-active/queue-wallboard-policy.json ]; then
    python3 /usr/local/bin/queue_wallboard_worker.py "$startup_snapshot" &
fi
if [ -n "$startup_snapshot" ] && [ -r /run/asterisk/pbx-active/parking-status-policy.json ]; then
    python3 /usr/local/bin/parking_worker.py "$startup_snapshot" &
fi
if [ -n "$startup_snapshot" ] && [ -r "$startup_snapshot/supervisor-policy.json" ]; then
    python3 /usr/local/bin/supervisor_worker.py "$startup_snapshot" &
fi
if [ -n "$startup_snapshot" ] && [ -r /run/asterisk/pbx-active/conference-policy.json ]; then
    python3 /usr/local/bin/conference_worker.py "$startup_snapshot" &
fi
if [ -n "$startup_snapshot" ] && [ -r /run/asterisk/pbx-active/live-call-policy.json ]; then
    python3 /usr/local/bin/live_call_worker.py "$startup_snapshot" &
fi
if [ -n "$startup_snapshot" ] && [ -r "$startup_snapshot/voicemail-management.json" ]; then
    python3 /usr/local/bin/voicemail_actions.py "$startup_snapshot" &
fi
/usr/local/bin/pbx-recordings worker "$startup_snapshot" &
exec asterisk -f -C /etc/asterisk/asterisk.conf
