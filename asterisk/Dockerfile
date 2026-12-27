FROM alpine:3.24
RUN apk upgrade --no-cache && apk add --no-cache asterisk asterisk-srtp asterisk-sounds-en asterisk-sounds-moh tzdata python3 ca-certificates \
    && test -r /usr/share/asterisk/sounds/en/beep.gsm \
    && test -n "$(find /usr/share/asterisk/moh -type f -name '*.wav' -print -quit)" \
    && mkdir -p /run/asterisk /var/spool/asterisk /var/log/asterisk /var/lib/asterisk /var/lib/pbx-config \
    && chown -R asterisk:asterisk /run/asterisk /var/spool/asterisk /var/log/asterisk /var/lib/asterisk \
    && chown 10001:10001 /var/lib/pbx-config \
    && mkdir -p /var/log/asterisk/cdr-csv && chmod 1777 /var/log/asterisk/cdr-csv \
    && mkdir -p /telemetry /voice && chmod 1777 /telemetry /voice
COPY asterisk.conf pjsip.conf extensions.conf rtp.conf modules.conf logger.conf manager.conf http.conf ari.conf voicemail.conf queues.conf confbridge.conf cdr.conf features.conf res_parking.conf musiconhold.conf /etc/asterisk/
COPY start.sh /usr/local/bin/pbx-start
COPY stage_snapshot.py /usr/local/bin/stage_snapshot.py
COPY voice_mirror.py /usr/local/bin/voice_mirror.py
COPY queue_wallboard_worker.py /usr/local/bin/queue_wallboard_worker.py
COPY parking_worker.py /usr/local/bin/parking_worker.py
COPY queue_summary.py /usr/local/bin/queue_summary.py
COPY queue_history.py /usr/local/bin/queue_history.py
COPY queue_cohort.py /usr/local/bin/queue_cohort.py
COPY queue_staffing.py /usr/local/bin/queue_staffing.py
COPY supervisor_worker.py /usr/local/bin/supervisor_worker.py
COPY conference_worker.py /usr/local/bin/conference_worker.py
COPY live_call_worker.py /usr/local/bin/live_call_worker.py
COPY voicemail_actions.py /usr/local/bin/voicemail_actions.py
COPY voicemail_mail.py /usr/local/bin/pbx-voicemail-mail
COPY recording_delete_worker.py /usr/local/bin/recording_delete_worker.py
COPY recording_worker.py /usr/local/bin/pbx-recordings
RUN chmod 755 /usr/local/bin/pbx-start /usr/local/bin/pbx-voicemail-mail /usr/local/bin/pbx-recordings
USER asterisk
EXPOSE 5060/udp 5061/tcp 5063/tcp 8089/tcp 10000-10200/udp
CMD ["/usr/local/bin/pbx-start"]
