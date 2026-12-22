FROM postgres:17-alpine
RUN apk upgrade --no-cache
COPY --chmod=755 init-cdr.sh /docker-entrypoint-initdb.d/10-pbx-cdr.sh
