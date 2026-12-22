#!/bin/sh
# Snapshot the exact read-only configuration inputs before starting Asterisk.
# Never print either file or its credentials.
set -eu
umask 077
sha256sum /etc/asterisk/pjsip.conf /etc/asterisk/extensions.conf > /run/asterisk/pbx-config-boot.sha256
exec asterisk -f -C /etc/asterisk/asterisk.conf
