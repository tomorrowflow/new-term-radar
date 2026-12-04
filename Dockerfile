# The tech radar page (docs/tech-radar.md): Thoughtworks' build-your-own-radar, built once per
# radar because it compiles the quadrant and ring names in. They must match radar/techradar.py
# RADARS (tests/test_techradar.py checks). BYOR is AGPL-3.0, pinned to a tag; the sed below is our only change.
FROM node:20-bookworm-slim AS byor
ARG BYOR_TAG=v1.2.1
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/* \
 && git clone --depth 1 --branch "$BYOR_TAG" https://github.com/thoughtworks/build-your-own-radar /byor
WORKDIR /byor
ENV CYPRESS_INSTALL_BINARY=0
# The one change to BYOR: keep our "Hold" ring. With this toggle on it renames "hold" to "Caution",
# which is not one of our rings. Its README names this switch for custom ring names.
RUN sed -i 's/normalizeRingNameHoldToCaution: true/normalizeRingNameHoldToCaution: false/' src/config.js \
 && grep -q 'normalizeRingNameHoldToCaution: false' src/config.js \
 && npm ci --no-audit --no-fund
RUN ASSET_PATH=/radar/app/self-hosted-ai/ \
    QUADRANTS='["Models","Platforms & Runtimes","Tools & Apps","Techniques & Standards"]' \
    RINGS='["Adopt","Trial","Assess","Hold"]' \
    npm run build:prod && mv dist /out-self-hosted-ai
RUN ASSET_PATH=/radar/app/ai-keywords/ \
    QUADRANTS='["Video","Voice & Audio","Image & 3D","Text & Code"]' \
    RINGS='["Prioritize","Watch","Early","Skip"]' \
    npm run build:prod && mv dist /out-ai-keywords

FROM python:3.12-slim

# The radar needs only the standard library; markdown is for --mail, yt-dlp for the
# video context (radar/youtube.py). yt-dlp is pinned: bump it when YouTube breaks it.
RUN pip install --no-cache-dir "markdown>=3.5" "yt-dlp==2026.10.26" \
 && useradd --create-home --uid 1000 radar \
 && mkdir /data && chown radar /data

WORKDIR /app
COPY --from=byor /out-self-hosted-ai /app/byor/self-hosted-ai
COPY --from=byor /out-ai-keywords /app/byor/ai-keywords
COPY radar/ radar/
COPY config.example.json .

USER radar
ENV RADAR_CONFIG=/data/config.json \
    RADAR_STATE=/data/state \
    RADAR_HTTP_PORT=8787 \
    RADAR_BYOR_DIR=/app/byor \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health')"
CMD ["python", "-m", "radar.http_api"]
