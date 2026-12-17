#!/bin/sh
# Publish a bounded, read-only engine status report. It has no control interface.
set -eu
umask 022
started_revision="$(cat /var/lib/pbx-config/current/revision.json 2>/dev/null || printf '{}')"
rm -f /telemetry/status.txt || true
report() {
    while :; do
        if uptime="$(timeout 5 asterisk -rx "core show uptime" 2>/dev/null)"; then
            if printf '%s' "$uptime" | grep -q "System uptime" && tmp="$(mktemp /telemetry/.status.XXXXXX)"; then
                {
                    printf '%s\n' "$(date +%s)"
                    printf '\nSnapshot metadata at startup: %s\n\n' "$started_revision"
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
        sleep 15
    done
}
report &
exec asterisk -f -C /etc/asterisk/asterisk.conf
