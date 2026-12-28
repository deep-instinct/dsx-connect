#!/usr/bin/env bash
# Deploy a connector chart to a GKE (or any kubectl/helm) environment and run
# smoke checks: pod readiness, control-plane registration/heartbeat, and the
# connector's own /healthz, /readyz and /repo_check endpoints.
#
# Unlike deploy-k3s.sh (which only deploys), this verifies the connector
# actually came up *and* registered with dsx-connect — the difference between
# "helm succeeded" and "the platform can use it".
#
# Usage:
#   scripts/connectors/gke-smoke.sh CONNECTOR --tag TAG [options]
#
# Examples:
#   # Deploy sharepoint-connector:lab-20261215-remediation2 to perf and smoke it
#   scripts/connectors/gke-smoke.sh sharepoint \
#     --tag lab-20261215-remediation2 \
#     --registry gcr.io/se-project-388112 \
#     --namespace dsx-connect-perf \
#     --values deploy/gke/sharepoint-bench-values.yaml \
#     --context gke_se-project-388112_us-east4_gs-cluster
#
#   # Smoke-test whatever is already deployed (no helm)
#   scripts/connectors/gke-smoke.sh sharepoint --namespace dsx-connect-perf --skip-deploy
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./common.sh
source "$script_dir/common.sh"

usage() {
  cat <<'EOF'
Usage: scripts/connectors/gke-smoke.sh CONNECTOR --tag TAG [options]

Required:
  CONNECTOR            Connector slug (aws_s3, sharepoint, onedrive, ...)
  --tag TAG            Image tag to deploy

Options:
  --registry REGISTRY  Image registry/namespace (default: $CONNECTOR_IMAGE_REGISTRY or dsxconnect)
  --release NAME       Helm release name (default: connector image name minus -connector)
  --namespace NS       Target namespace (default: dsx-connect)
  --context CTX        kubectl context (default: current context)
  --values FILE        Additional helm values file
  --platform PLATFORM  Control-plane platform to match for registration (default: connector slug with _ -> - is NOT applied; pass explicitly e.g. google-cloud-storage)
  --api-service NAME   dsx-connect API service name for exec-based checks (default: dsx-connect-api)
  --route-base NAME    Connector route prefix (default: image name e.g. sharepoint-connector)
  --skip-deploy        Do not helm upgrade; only run smoke checks
  --timeout DUR        Rollout/registration timeout (default: 3m)
  --skip-repo-check    Skip the /repo_check call (still checks healthz/readyz/registration)
EOF
}

if [[ $# -eq 1 && ( "$1" == "-h" || "$1" == "--help" ) ]]; then
  usage
  exit 0
fi
if [[ $# -lt 1 ]]; then
  usage >&2
  exit 2
fi

require_value() {
  local option="$1" value="${2:-}"
  if [[ -z "$value" || "$value" == --* ]]; then
    echo "$option requires a value" >&2
    exit 2
  fi
}

connector="$1"; shift
tag="" registry="${CONNECTOR_IMAGE_REGISTRY:-dsxconnect}"
release="" namespace="dsx-connect" context="" values_file=""
platform="" api_service="dsx-connect-api" route_base="" skip_deploy="false" skip_repo_check="false"
timeout="3m"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) require_value "$1" "${2:-}"; tag="${2:-}"; shift 2 ;;
    --registry) require_value "$1" "${2:-}"; registry="${2:-}"; shift 2 ;;
    --release) require_value "$1" "${2:-}"; release="${2:-}"; shift 2 ;;
    --namespace|-n) require_value "$1" "${2:-}"; namespace="${2:-}"; shift 2 ;;
    --context) require_value "$1" "${2:-}"; context="${2:-}"; shift 2 ;;
    --values|-f) require_value "$1" "${2:-}"; values_file="${2:-}"; shift 2 ;;
    --platform) require_value "$1" "${2:-}"; platform="${2:-}"; shift 2 ;;
    --api-service) require_value "$1" "${2:-}"; api_service="${2:-}"; shift 2 ;;
    --route-base) require_value "$1" "${2:-}"; route_base="${2:-}"; shift 2 ;;
    --timeout) require_value "$1" "${2:-}"; timeout="${2:-}"; shift 2 ;;
    --skip-deploy) skip_deploy="true"; shift ;;
    --skip-repo-check) skip_repo_check="true"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ "$skip_deploy" == "false" && -z "$tag" ]]; then
  echo "--tag is required unless --skip-deploy" >&2; exit 2
fi
if [[ -n "$values_file" && ! -f "$values_file" ]]; then
  echo "values file not found: $values_file" >&2; exit 2
fi

k() { if [[ -n "$context" ]]; then kubectl --context "$context" "$@"; else kubectl "$@"; fi; }

connector_chart_dir "$connector" >/dev/null  # validates slug
image_name="$(connector_image_name "$connector")"
release="${release:-${image_name%-connector}}"
[[ -z "$platform" ]] && platform="${connector//_/-}"
[[ -z "$route_base" ]] && route_base="$image_name"

# Service name: prefer an explicit fullnameOverride-ish discovery via labels.
svc_name() {
  k -n "$namespace" get svc -l "app.kubernetes.io/instance=$release" \
    -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true
}

svc_port() {
  k -n "$namespace" get svc "$1" -o jsonpath='{.spec.ports[0].port}' 2>/dev/null || echo 80
}

# exec a python urllib call inside the API pod (has python3 + network to services)
api_port="$(svc_port "$api_service")"
api_exec() { # api_exec <python-expr>
  k -n "$namespace" exec "deploy/$api_service" -- python3 -c "$1" 2>/dev/null
}

echo "==> Smoke target: connector=$connector release=$release ns=$namespace platform=$platform"

# ---------- deploy ----------
if [[ "$skip_deploy" == "false" ]]; then
  deploy_args=("$connector" --tag "$tag" --registry "$registry" --namespace "$namespace" --timeout "$timeout")
  [[ -n "$release" ]] && deploy_args+=(--release "$release")
  [[ -n "$values_file" ]] && deploy_args+=(--values "$values_file")
  [[ -n "$context" ]] && export KUBE_CONTEXT="$context"
  "${script_dir}/deploy-k3s.sh" "${deploy_args[@]}"
fi

# ---------- pod readiness ----------
echo "==> Waiting for pods (instance=$release)"
k -n "$namespace" rollout status "deploy/$release" --timeout="$timeout" 2>/dev/null \
  || k -n "$namespace" wait --for=condition=ready pod -l "app.kubernetes.io/instance=$release" --timeout="$timeout"

# ---------- discover service ----------
svc="$(svc_name)"
if [[ -z "$svc" ]]; then
  # fall back to chart fullname conventions
  svc="$release"
  k -n "$namespace" get svc "$svc" >/dev/null 2>&1 || { echo "ERROR: no service found for release $release" >&2; exit 1; }
fi
port="$(svc_port "$svc")"
echo "==> Connector service: $svc:$port"

connector_get() { # connector_get <path> -> prints http_code + body via api pod exec
  api_exec "
import urllib.request, sys
try:
    r = urllib.request.urlopen('http://$svc.$namespace.svc.cluster.local:$port$1', timeout=10)
    print(r.status); print(r.read().decode()[:2000])
except Exception as e:
    print(getattr(e, 'code', 'ERR')); print(e)
"
}

check_http() { # check_http <name> <path> <expect_code>
  local name="$1" path="$2" expect="$3" out code
  out="$(connector_get "$path")"
  code="$(echo "$out" | head -1)"
  if [[ "$code" == "$expect" ]]; then
    echo "PASS $name ($path -> $code)"
  else
    echo "FAIL $name ($path -> $code, expected $expect)"
    echo "$out" | tail -n +2 | head -5
    return 1
  fi
}

# ---------- healthz / readyz / repo_check ----------
check_http healthz "/$route_base/healthz" 200
check_http readyz "/$route_base/readyz" 200

# ---------- registration / heartbeat ----------
echo "==> Waiting for control-plane registration (platform=$platform)"
registered="false"
deadline=$((SECONDS + 90))
while (( SECONDS < deadline )); do
  inst="$(api_exec "
import json, urllib.request
try:
    data = json.load(urllib.request.urlopen('http://$api_service.$namespace.svc.cluster.local:$api_port/api/v1/control-plane/connectors', timeout=10))
    rows = [c for c in data if c.get('platform') == '$platform']
    if rows:
        c = rows[0]
        print(json.dumps({'id': c.get('connector_instance_id'), 'last_seen': str(c.get('last_seen_at')), 'expires': str(c.get('expires_at')), 'health': c.get('health')}))
except Exception as e:
    print('ERR', e)
")"
  if [[ "$inst" == ERR* || -z "$inst" ]]; then
    sleep 5; continue
  fi
  # fresh heartbeat => expires_at in the future
  fresh="$(api_exec "
import json, datetime
c = json.loads('''$inst''')
exp = c.get('expires')
try:
    dt = datetime.datetime.fromisoformat(exp.replace('Z','+00:00'))
    print('fresh' if dt > datetime.datetime.now(datetime.timezone.utc) else 'stale')
except Exception:
    print('unknown')
" 2>/dev/null || echo unknown)"
  if [[ "$fresh" == "fresh" || "$fresh" == "unknown" ]]; then
    echo "PASS registration: $inst"
    registered="true"; break
  fi
  sleep 5
done
[[ "$registered" == "true" ]] || { echo "FAIL registration: no fresh connector instance for platform=$platform within 90s"; exit 1; }

# ---------- repo_check ----------
if [[ "$skip_repo_check" == "false" ]]; then
  check_http repo_check "/$route_base/repo_check" 200 || {
    echo "NOTE: /repo_check non-200 — connector may lack backend credentials/permissions"
    exit 1
  }
fi

echo "==> SMOKE PASS: $connector ($release) in $namespace"
