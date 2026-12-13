#!/usr/bin/env bash
set -euo pipefail

# Run the full Python + DuckDB + Osmium unit test suite.
# - Runs in an isolated stdlib-only venv (--without-pip) so accidental third-party
#   imports fail locally just like in CI.
# - If `osmium` is installed on the host, all `test_*.py` run directly in the venv.
# - If `osmium` is missing on the host (e.g. macOS), non-osmium tests (including
#   DuckDB tests) run on the host, and `test_validate_pbf.py` runs inside the
#   `mirror.gcr.io/krizleebear/docker-osmium-tool:v1.19.1` CI container.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OSMIUM_IMAGE="${OSMIUM_IMAGE:-mirror.gcr.io/krizleebear/docker-osmium-tool:v1.19.1}"
VENV_DIR="$(mktemp -d /tmp/osm-polygons-stdlib-venv.XXXXXX)"
trap 'rm -rf "$VENV_DIR"' EXIT

python3 -m venv --without-pip "$VENV_DIR"

VENV_SITE="$("$VENV_DIR/bin/python" -c "import sysconfig; print(sysconfig.get_path('purelib'))")"
OSMIUM_DIR="$(python3 -c "import os, osmium; print(os.path.dirname(osmium.__file__))" 2>/dev/null || true)"

if [ -n "$OSMIUM_DIR" ] && [ -d "$OSMIUM_DIR" ]; then
  ln -s "$OSMIUM_DIR" "${VENV_SITE}/osmium"
  echo "[INFO] Running full test suite in isolated stdlib venv (host osmium detected)..."
  PYTHONPATH="${REPO_ROOT}/scripts" "$VENV_DIR/bin/python" -m unittest discover -s "${REPO_ROOT}/scripts" -p 'test_*.py' "$@"
else
  echo "[INFO] Host 'osmium' module not found."
  echo "[INFO] Step 1/2: Running host stdlib + DuckDB tests (excluding test_validate_pbf.py)..."
  HOST_TESTS=()
  for test_file in "${REPO_ROOT}/scripts"/test_*.py; do
    [ "$(basename "$test_file")" = "test_validate_pbf.py" ] && continue
    HOST_TESTS+=("$test_file")
  done
  PYTHONPATH="${REPO_ROOT}/scripts" "$VENV_DIR/bin/python" -m unittest "${HOST_TESTS[@]}" "$@"

  echo "[INFO] Step 2/2: Running test_validate_pbf.py inside ${OSMIUM_IMAGE}..."
  if ! command -v docker >/dev/null 2>&1; then
    echo "[ERROR] 'docker' is required to run test_validate_pbf.py when 'osmium' is not installed on the host." >&2
    exit 1
  fi
  docker run --rm -v "${REPO_ROOT}:/workspace" -w /workspace "${OSMIUM_IMAGE}" \
    env PYTHONPATH=/workspace/scripts python3 -m unittest /workspace/scripts/test_validate_pbf.py "$@"
fi
