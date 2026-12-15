# Sourced by both acceptance scripts before any changes.
# Forward arguments, output and exit status to Compose for the selected test project.
dc() { docker compose "$@"; }
# Write the failure reason to stderr and terminate the entire acceptance run with status 1.
fail() { echo "FAIL: $*" >&2; exit 1; }
: "${AIDEV_TEST_ENGINE_ID:?select the dedicated test engine by ID}"
: "${AIDEV_TEST_INSTANCE:?select the dedicated test Compose project by name}"
engine=$(docker info --format '{{.ID}}')
[ "$engine" = "$AIDEV_TEST_ENGINE_ID" ] || fail "wrong Docker Engine"
dc config --format json | python3 scripts/check-compose.py
dc config --format json | python3 -c '
import json, os, sys
cfg = json.load(sys.stdin)
services = cfg["services"]
if (cfg["name"] != os.environ["AIDEV_TEST_INSTANCE"]
        or set(services) != {"hub", "timer", "workspace"}
        or services["hub"]["environment"].get("HUB_ALLOWED_USERS")
        or services["workspace"]["environment"].get("AIDEV_SEED_DEMO") != "1"):
    sys.exit("FAIL: expected the dedicated offline demo project")
'
expected=$(stat -c '%d:%i' ./data/projects)
for service in workspace hub; do
  [ "$(dc exec -T "$service" stat -c '%d:%i' /data/projects)" = "$expected" ] \
    || fail "$service is not using the selected host project directory"
done
dc exec -T workspace sh -eu -c '
  [ "$AIDEV_SEED_DEMO" = 1 ]
  [ "$T3CODE_HOME/projects" -ef "/data/projects/$AIDEV_PROJECT_GROUP" ]
  cd /data/projects
  [ "$(find . -mindepth 2 -maxdepth 2 | sort)" = "$(printf "./client_01/project_a\n./client_02/project_b")" ]
  for p in "client_01/project_a" "client_02/project_b"; do
    [ ! -L "${p%/*}" ] && [ ! -L "$p" ] && [ ! -L "$p/.git" ] || exit 1
    [ -d "$p/.git" ]
    [ "$(git -C "$p" symbolic-ref --short HEAD)" = main ]
    seed=$(git -C "$p" config --local --get aidev.demoRoot)
    [ -n "$seed" ] && [ "$seed" = "$(git -C "$p" rev-list --max-parents=0 HEAD)" ] || exit 1
    if [ "$p" = "client_01/project_a" ]; then
      [ "$(git -C "$p" rev-parse HEAD)" = "$seed" ]
    else
      git -C "$p" diff --quiet "$seed" HEAD -- . ":(exclude,glob)acceptance-*.py"
    fi
    changes=$(git --no-optional-locks -C "$p" status --porcelain --untracked-files=all)
    [ -z "$changes" ]
    [ -z "$(git -C "$p" remote)" ]
  done
' || fail "expected two clean synthetic repositories"
run_id=acceptance-$(python3 -c 'import secrets; print(secrets.token_hex(10))')
