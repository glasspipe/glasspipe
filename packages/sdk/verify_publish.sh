#!/usr/bin/env bash
# Checks that the package is ready to publish. It never publishes anything.
#
# Builds the package in a temp folder, installs it into a fresh virtual
# environment and uses it like a new user would. Your own recorded runs and
# virtual environments are not touched. Needs Python 3.10+ and internet access.
#
#   packages/sdk/verify_publish.sh          # or PYTHON=python3.12 packages/...
set -euo pipefail
cd "$(dirname "$0")"

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
export GLASSPIPE_DB_PATH="$TMP/traces.db"
unset PYTHONPATH

step() { printf -- '--> %s\n' "$1"; }
fail() { printf 'FAILED: %s\n' "$1" >&2; exit 1; }

VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)
CODE_VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/glasspipe/__init__.py)
step "Version $VERSION"
[ -n "$VERSION" ] || fail "no version found in pyproject.toml"
[ "$VERSION" = "$CODE_VERSION" ] || fail "pyproject.toml says $VERSION but __init__.py says $CODE_VERSION"

step "Building"
"${PYTHON:-python3}" -m venv "$TMP/tools"
"$TMP/tools/bin/pip" install -q --disable-pip-version-check build twine
"$TMP/tools/bin/python" -m build --outdir "$TMP/dist" . > "$TMP/build.log" 2>&1 || { cat "$TMP/build.log"; fail "build"; }
"$TMP/tools/bin/twine" check --strict "$TMP"/dist/*

step "Installing into a fresh virtual environment"
"${PYTHON:-python3}" -m venv "$TMP/user"
"$TMP/user/bin/pip" install -q --disable-pip-version-check "$TMP"/dist/*.whl

step "Checking that every file is in the package"
INSTALLED=$("$TMP/user/bin/python" -Ic "import glasspipe, os; print(os.path.dirname(glasspipe.__file__))")
diff -rq -x __pycache__ -x .DS_Store src/glasspipe "$INSTALLED" || fail "the package and src/glasspipe differ"

step "Using it: version, demo and dashboard"
"$TMP/user/bin/glasspipe" --version | grep -qF "$VERSION" || fail "glasspipe --version"
"$TMP/user/bin/glasspipe" demo > /dev/null 2>&1 || fail "glasspipe demo"
"$TMP/user/bin/python" -I - <<'PY' || fail "dashboard"
import re
from glasspipe._dashboard import app

client = app.test_client()

def page(url):
    response = client.get(url)
    assert response.status_code == 200, (url, response.status_code)
    return response.data

home = page("/").decode()
runs = sorted(set(re.findall(r'"(/run/[^"?/]+)"', home)))
assert len(runs) == 4, runs
files = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', home))
assert files
for url in files:
    page(url)
for url in runs:
    page(url)
    page(url.replace("/run/", "/share/preview/"))
a, b = (url.split("/")[-1] for url in runs[:2])
page(f"/compare?a={a}&b={b}")
PY

printf '\nVersion %s is ready to publish. The next steps are in docs/LAUNCH.md.\n' "$VERSION"
