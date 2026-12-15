# Source before resolving host paths. A remote daemon sees a different filesystem.
if [ -n "${DOCKER_CONTEXT:-}" ] || [ -z "${DOCKER_HOST:-}" ]; then
  DOCKER_HOST=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
fi
unset DOCKER_CONTEXT
case "$DOCKER_HOST" in
  unix://*) ;;
  *) echo "A local Docker socket is required." >&2; exit 1 ;;
esac
