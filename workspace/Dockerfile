# Workspace: T3 Code server in the foreground plus git and the agent CLIs.
# T3 ships a glibc-only self-contained runtime, hence Debian instead of Alpine.
FROM node:22-bookworm-slim

# Pinned upstream versions. T3 comes from the official GitHub release that the
# npm launcher package "t3" also downloads; checksums from the release's SHA256SUMS.
ARG T3_VERSION=0.1.16
ARG T3_SHA256_AMD64=f1ba7ef3a640126cfdffd328e2ddbc3d634aa251189889f10b2242a481d413ca
ARG T3_SHA256_ARM64=44663d582c950774ef9fb1507349d96102dd3e71f5b728a88e20acf67b447c04
ARG CODEX_VERSION=0.177.3
ARG CLAUDE_CODE_VERSION=2.1.346
ARG CONTEXT7_VERSION=4.9.9
ARG TARGETARCH

# Base tools plus Bookworm libraries for T3's on-demand Chrome Headless Shell
# (aligned with DEBIAN_PACKAGES in T3's preview/PreviewBrowserHost.ts).
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git openssh-client procps python3 ripgrep tini \
      fontconfig-config fonts-liberation \
      libnss3 libglib2.0-0 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 \
      libdbus-1-3 libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6 \
      libxfixes3 libxrandr2 libxkbcommon0 libgbm1 libasound2 libexpat1 \
 && rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) key=linux-x64; sum=$T3_SHA256_AMD64 ;; \
      arm64) key=linux-arm64; sum=$T3_SHA256_ARM64 ;; \
      *) echo "unsupported arch $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    archive="t3-$T3_VERSION-$key.tar.gz"; \
    curl -fsSL -o "/tmp/$archive" "https://github.com/pingdotgg/t3code/releases/download/v$T3_VERSION/$archive"; \
    echo "$sum  /tmp/$archive" | sha256sum -c -; \
    mkdir -p /opt/t3; \
    tar -xzf "/tmp/$archive" -C /opt/t3 --strip-components=1 --no-same-owner; \
    rm "/tmp/$archive"; \
    ln -s /opt/t3/t3 /usr/local/bin/t3; \
    t3 --version

# T3 resolves npm's update prefix from each executable's real path.
# Keep the pinned seed out of PATH; only the per-installation copy runs.
RUN npm install -g --prefix /opt/aidev-cli --omit=dev --no-fund --no-audit \
      "@openai/codex@$CODEX_VERSION" "@anthropic-ai/claude-code@$CLAUDE_CODE_VERSION" \
 && npm cache clean --force \
 && /opt/aidev-cli/bin/codex --version && /opt/aidev-cli/bin/claude --version

RUN npm install -g --omit=dev --ignore-scripts --no-fund --no-audit "@upstash/context7-mcp@$CONTEXT7_VERSION" \
 && npm cache clean --force \
 && test "$(/usr/local/bin/context7-mcp --version)" = "$CONTEXT7_VERSION"

# Keep the complete, immutable upstream distribution separate from the Hub adapter.
ARG PONYTAIL_COMMIT=4b36f09c2754e7663f93afe1ee8b79b684e59356
RUN set -eu; \
    git init -q /tmp/ponytail; \
    git -C /tmp/ponytail fetch -q --depth=1 https://github.com/DietrichGebert/ponytail.git "$PONYTAIL_COMMIT"; \
    test "$(git -C /tmp/ponytail rev-parse FETCH_HEAD)" = "$PONYTAIL_COMMIT"; \
    git -C /tmp/ponytail archive --output=/tmp/ponytail.tar FETCH_HEAD; \
    mkdir /opt/ponytail; tar -xf /tmp/ponytail.tar -C /opt/ponytail; \
    rm -rf /tmp/ponytail /tmp/ponytail.tar

COPY pair.mjs /opt/pair.mjs
COPY bridge.mjs import-projects.mjs project-folders.mjs artifacts.mjs /opt/
COPY --chmod=0755 seed-demo.sh /usr/local/bin/seed-demo
COPY skills/ /opt/skills/
COPY ponytail_plugins.py ponytail-hook.mjs global-instructions.md /opt/
RUN python3 /opt/ponytail_plugins.py
ENV PONYTAIL_DEFAULT_MODE=off
COPY --chmod=0755 sync-tools.py /opt/sync-tools.py
RUN ln -s /opt/sync-tools.py /usr/local/bin/sync-tools
COPY --chmod=0755 entrypoint.sh /usr/local/bin/workspace-entrypoint

ARG AIDEV_UID=1000
ARG AIDEV_GID=1000
# Debian resets PATH in login shells, including terminals opened from T3.
RUN test "$AIDEV_UID" -gt 0 && test "$AIDEV_GID" -gt 0 \
 && echo 'export PATH="$PATH:$NPM_CONFIG_PREFIX/bin"' > /etc/profile.d/aidev-cli.sh \
 && mkdir -p /data/task-files /data/projects /run/pairing \
 && { getent group "$AIDEV_GID" >/dev/null || groupadd -g "$AIDEV_GID" app; } \
 && usermod -l app -u "$AIDEV_UID" -g "$AIDEV_GID" -d /data/work-state -m -s /bin/bash node \
 && chown -R app:"$AIDEV_GID" /data/task-files /data/projects /data/work-state /run/pairing
USER app
# HOME holds the per-installation provider profiles (~/.codex, ~/.claude).
ENV HOME=/data/work-state \
    NPM_CONFIG_PREFIX=/data/work-state/.aidev-cli \
    PATH="${PATH}:/data/work-state/.aidev-cli/bin" \
    T3CODE_HOME=/data/work-state/t3 \
    T3_PORT=3773 \
    T3CODE_TELEMETRY_ENABLED=false \
    DO_NOT_TRACK=1 \
    DISABLE_AUTOUPDATER=1
WORKDIR /data/projects
EXPOSE 3773
ENTRYPOINT ["/usr/bin/tini", "--", "workspace-entrypoint"]
