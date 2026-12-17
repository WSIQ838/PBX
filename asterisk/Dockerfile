FROM alpine:3.24
RUN apk add --no-cache asterisk asterisk-srtp asterisk-sounds-en asterisk-sounds-moh tzdata \
    && mkdir -p /run/asterisk /var/spool/asterisk /var/log/asterisk /var/lib/asterisk /var/lib/pbx-config \
    && chown -R asterisk:asterisk /run/asterisk /var/spool/asterisk /var/log/asterisk /var/lib/asterisk \
    && chown 10001:10001 /var/lib/pbx-config \
    && mkdir -p /var/log/asterisk/cdr-csv && chmod 1777 /var/log/asterisk/cdr-csv \
    && mkdir -p /telemetry && chmod 1777 /telemetry
COPY asterisk.conf pjsip.conf extensions.conf rtp.conf modules.conf logger.conf manager.conf http.conf ari.conf voicemail.conf queues.conf confbridge.conf cdr.conf features.conf res_parking.conf /etc/asterisk/
COPY start.sh /usr/local/bin/pbx-start
RUN chmod 755 /usr/local/bin/pbx-start
USER asterisk
EXPOSE 5060/udp 5061/tcp 10000-10200/udp
CMD ["/usr/local/bin/pbx-start"]
