FROM node:22-bookworm-slim AS webphone
WORKDIR /build
COPY webphone/package.json webphone/package-lock.json ./
RUN npm ci --ignore-scripts
COPY webphone/src ./src
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
RUN groupadd -g 10001 pbx && useradd -m -u 10001 -g 10001 pbx \
    && mkdir -p /state /generated /inbox && chown pbx:pbx /state /generated /inbox
RUN mkdir -p /cdr /telemetry /voice && chmod 1777 /cdr /telemetry /voice
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY static/app.js static/greeting-audio.js static/index.html static/install-app.js static/manifest.webmanifest static/style.css static/sw.js ./static/
RUN python make_icons.py
COPY --from=webphone /build/dist/phone.js /app/static/webphone.js
COPY --from=webphone /build/node_modules/sip.js/LICENSE.md /app/static/sipjs-license.txt
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn","main:from_env","--factory","--host","0.0.0.0","--port","8080","--no-access-log"]
