# Separate Linux branch appliance. It never mounts the central PBX state.
FROM alpine:3.24
RUN apk upgrade --no-cache && apk add --no-cache asterisk asterisk-srtp ca-certificates tzdata \
    && mkdir -p /run/asterisk /var/lib/asterisk /var/spool/asterisk /var/log/asterisk \
    && chown -R asterisk:asterisk /run/asterisk /var/lib/asterisk /var/spool/asterisk /var/log/asterisk
COPY asterisk.conf modules.conf manager.conf ari.conf http.conf rtp.conf logger.conf /etc/asterisk/
COPY entrypoint.sh /usr/local/bin/pbx-branch-start
USER asterisk
ENTRYPOINT ["/bin/sh","/usr/local/bin/pbx-branch-start"]
