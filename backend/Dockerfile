FROM node:22-bookworm-slim AS webphone
WORKDIR /build
COPY webphone/package.json webphone/package-lock.json ./
RUN npm ci --ignore-scripts
COPY webphone/src ./src
RUN npm run build

FROM python:3.12-alpine3.24
WORKDIR /app
RUN apk upgrade --no-cache && apk add --no-cache tzdata ca-certificates espeak-ng \
    && addgroup -g 10001 pbx && adduser -D -u 10001 -G pbx pbx \
    && mkdir -p /state /generated /inbox /delivery-receipts && chown pbx:pbx /state /generated /inbox /delivery-receipts
RUN mkdir -p /cdr /telemetry /voice && chmod 1777 /cdr /telemetry /voice
COPY pip-bootstrap.txt requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps --require-hashes -r pip-bootstrap.txt \
    && python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check \
    && python -m pip uninstall --yes pip \
    && python -c "import sysconfig, shutil; from pathlib import Path; shutil.rmtree(Path(sysconfig.get_path('stdlib')) / 'ensurepip', ignore_errors=False)" \
    && python -c "import importlib.util; assert importlib.util.find_spec('pip') is None and importlib.util.find_spec('ensurepip') is None"
COPY *.py ./
COPY static/app.js static/calendar-busy.js static/greeting-audio.js static/index.html static/install-app.js static/manifest.webmanifest static/style.css static/sw.js static/workspace-board.js ./static/
RUN python make_icons.py
COPY --from=webphone /build/dist/phone.js /app/static/webphone.js
COPY --from=webphone /build/node_modules/sip.js/LICENSE.md /app/static/sipjs-license.txt
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn","main:from_env","--factory","--host","0.0.0.0","--port","8080","--no-access-log"]
