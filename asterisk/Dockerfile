FROM alpine:3.24
RUN apk add --no-cache asterisk asterisk-sounds-en tzdata \
    && mkdir -p /run/asterisk /var/spool/asterisk /var/log/asterisk /var/lib/asterisk /var/lib/pbx-config \
    && chown -R asterisk:asterisk /run/asterisk /var/spool/asterisk /var/log/asterisk /var/lib/asterisk \
    && chown 10001:10001 /var/lib/pbx-config \
    && mkdir -p /var/log/asterisk/cdr-csv && chmod 1777 /var/log/asterisk/cdr-csv
COPY asterisk.conf pjsip.conf extensions.conf rtp.conf modules.conf logger.conf manager.conf http.conf ari.conf voicemail.conf queues.conf confbridge.conf cdr.conf /etc/asterisk/
USER asterisk
EXPOSE 5060/udp 10000-10200/udp
CMD ["asterisk","-f","-C","/etc/asterisk/asterisk.conf"]
