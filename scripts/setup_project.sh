#!/usr/bin/env bash
# Idempotent environment setup, dataset/CI verification, and read-only Terraform check.
# Safe by design: NEVER prints secrets and NEVER executes `terraform apply`.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== [1/5] Checking toolchain prerequisites ==="
if [[ -f "${HOME}/venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source "${HOME}/venv/bin/activate"
fi

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || command -v python)}"
if [[ -z "${PYTHON_BIN}" ]]; then
  echo "ERROR: python3 not found in PATH" >&2
  exit 1
fi
echo "  python:    $("${PYTHON_BIN}" --version) (${PYTHON_BIN})"

if command -v terraform >/dev/null 2>&1; then
  TF_VER="$(terraform version | head -n 1)"
  echo "  terraform: ${TF_VER}"
else
  echo "  terraform: not installed (optional; this harness provisions 0 billable GCP resources)"
fi

echo "=== [2/5] Verifying .env file (redacted check, no secrets printed) ==="
if [[ ! -f "${REPO_ROOT}/.env" ]]; then
  cp "${REPO_ROOT}/.env.example" "${REPO_ROOT}/.env"
  chmod 600 "${REPO_ROOT}/.env"
  echo "  Created .env from .env.example (chmod 600). Offline deterministic mode works without API keys."
else
  chmod 600 "${REPO_ROOT}/.env"
  echo "  .env already exists (permissions verified 600)."
fi

if grep -Eq '^GOOGLE_API_KEY=.+' "${REPO_ROOT}/.env" && ! grep -Eq '^GOOGLE_API_KEY=(your-gemini-api-key|changeme)$' "${REPO_ROOT}/.env"; then
  echo "  GOOGLE_API_KEY: configured (value redacted)"
else
  echo "  GOOGLE_API_KEY: placeholder/unset (offline deterministic & mock-judge mode ready)"
fi

GEMINI_MODEL_CFG="$(grep -E '^GEMINI_MODEL=' "${REPO_ROOT}/.env" | head -n 1 | cut -d= -f2- || true)"
PASS_THRESH_CFG="$(grep -E '^EVAL_PASS_THRESHOLD=' "${REPO_ROOT}/.env" | head -n 1 | cut -d= -f2- || true)"
JUDGE_THRESH_CFG="$(grep -E '^EVAL_SCENARIO_JUDGE_THRESHOLD=' "${REPO_ROOT}/.env" | head -n 1 | cut -d= -f2- || true)"
echo "  GEMINI_MODEL:                  ${GEMINI_MODEL_CFG:-gemini-3.5-flash-lite}"
echo "  EVAL_PASS_THRESHOLD:           ${PASS_THRESH_CFG:-0.95}"
echo "  EVAL_SCENARIO_JUDGE_THRESHOLD: ${JUDGE_THRESH_CFG:-0.80}"

echo "=== [3/5] Verifying Python dependencies ==="
if [[ "${SKIP_PIP_INSTALL:-false}" != "true" ]]; then
  MISSING_PKGS="$("${PYTHON_BIN}" - <<'PY'
import importlib.util
required = {
    "google.genai": "google-genai",
    "pydantic": "pydantic",
    "dotenv": "python-dotenv",
    "pytest": "pytest",
}
missing = [pkg for mod, pkg in required.items() if importlib.util.find_spec(mod) is None]
print(" ".join(missing))
PY
)"
  if [[ -n "${MISSING_PKGS}" ]]; then
    echo "  Installing missing packages: ${MISSING_PKGS}"
    # shellcheck disable=SC2086
    "${PYTHON_BIN}" -m pip install --disable-pip-version-check -q ${MISSING_PKGS}
  fi
  echo "  Python dependencies satisfied (google-genai, pydantic, python-dotenv, pytest)."
else
  echo "  Skipped pip install (SKIP_PIP_INSTALL=true)."
fi

echo "=== [4/5] Validating golden dataset & CI workflow sync ==="
"${PYTHON_BIN}" - <<'PY'
from pathlib import Path
from evals.judge_harness import DEFAULT_DATASET_PATH, load_dataset

ds = load_dataset(DEFAULT_DATASET_PATH)
cats = sorted({s.category for s in ds.scenarios})
assert len(ds.scenarios) == 25, f"Expected 25 scenarios, found {len(ds.scenarios)}"
print(f"  Dataset OK: {ds.dataset_name} v{ds.version} ({len(ds.scenarios)} scenarios, {len(cats)} categories)")

gh_wf = Path(".github/workflows/eval_gate.yml")
ci_wf = Path("ci/eval_gate.yml")
if gh_wf.exists() and ci_wf.exists():
    if gh_wf.read_text(encoding="utf-8") == ci_wf.read_text(encoding="utf-8"):
        print("  CI workflow sync OK: .github/workflows/eval_gate.yml == ci/eval_gate.yml")
    else:
        print("  WARNING: .github/workflows/eval_gate.yml differs from ci/eval_gate.yml")
PY

echo "=== [5/5] Terraform init, validate & read-only plan check ==="
TF_DIR="${TF_DIR:-}"
if [[ -z "${TF_DIR}" ]]; then
  for candidate in "${REPO_ROOT}/infra/terraform" "${REPO_ROOT}/terraform"; do
    if [[ -d "${candidate}" ]] && compgen -G "${candidate}/*.tf" >/dev/null 2>&1; then
      TF_DIR="${candidate}"
      break
    fi
  done
fi

if [[ -n "${TF_DIR}" ]] && compgen -G "${TF_DIR}/*.tf" >/dev/null 2>&1; then
  if ! command -v terraform >/dev/null 2>&1; then
    echo "ERROR: Terraform files found in ${TF_DIR} but terraform CLI is not installed" >&2
    exit 1
  fi
  pushd "${TF_DIR}" >/dev/null
  terraform init -backend=false -input=false -no-color
  terraform validate -no-color
  if [[ "${SKIP_TF_PLAN:-false}" != "true" ]]; then
    terraform plan -input=false -lock=false -no-color
  else
    echo "  Skipped terraform plan (SKIP_TF_PLAN=true)."
  fi
  popd >/dev/null
else
  echo "  Stateless \$0.00 CLI harness: no Terraform stack (*.tf) present — 0 billable GCP resources to provision or destroy."
fi

echo "=== setup_project.sh PASSED (env & dataset verified; 0 billable resources applied) ==="
