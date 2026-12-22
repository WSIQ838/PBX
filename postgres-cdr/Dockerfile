FROM postgres:17-alpine
# The upstream gosu binary is only used by the root entrypoint branch.
# Run as the existing postgres UID with a fresh named volume and remove the
# unnecessary privileged-user switching executable from the runtime filesystem.
RUN apk upgrade --no-cache && rm -f /usr/local/bin/gosu
COPY --chmod=755 init-cdr.sh /docker-entrypoint-initdb.d/10-pbx-cdr.sh
USER postgres
