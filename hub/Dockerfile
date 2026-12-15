FROM python:3.12-alpine
RUN apk add --no-cache git
ARG AIDEV_UID=1000
ARG AIDEV_GID=1000
# Match the project owner and reuse an existing image group if its numeric ID is taken.
RUN test "$AIDEV_UID" -gt 0 && test "$AIDEV_GID" -gt 0 \
 && group="$(awk -F: -v gid="$AIDEV_GID" '$3 == gid {print $1; exit}' /etc/group)" \
 && { test -n "$group" || addgroup -g "$AIDEV_GID" app; } \
 && adduser -D -u "$AIDEV_UID" -G "${group:-app}" app \
 && mkdir -p /data/task-files /data/projects /data/hub-state /run/pairing /run/hub-auth \
 && chown app:"$AIDEV_GID" /data/task-files /data/projects /data/hub-state /run/pairing /run/hub-auth
COPY app.py tasks.py live.py reviews.py dispatch.py artifacts.py uploads.py /app/
COPY static /app/static
USER app
ENV PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
CMD ["python3", "/app/app.py"]
