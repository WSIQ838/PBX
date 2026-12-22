FROM postgres:17-alpine
RUN apk upgrade --no-cache && rm -f /usr/local/bin/gosu
COPY --chmod=755 init-core.sh /docker-entrypoint-initdb.d/10-pbx-core.sh
USER postgres
