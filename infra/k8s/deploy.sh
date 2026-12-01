#!/usr/bin/env bash
# Deploy (or upgrade) SnipVault to the current kubectl context.
#
#   infra/k8s/deploy.sh [overlay]        default overlay: production
#
# Order matters: the migrate Job must run against the new image before new pods serve
# traffic. The API and worker also wait for it themselves (their init container), so
# this script mostly makes failures visible early.
set -euo pipefail

overlay="${1:-production}"
dir="$(cd "$(dirname "$0")" && pwd)/overlays/${overlay}"
ns=snipvault

kubectl get secret snipvault-secrets -n "$ns" >/dev/null || {
  echo "Secret $ns/snipvault-secrets is missing; see docs/infrastructure.md" >&2
  exit 1
}

# A Job's pod template can't be changed, so remove the previous release's Job first.
kubectl delete job snipvault-migrate -n "$ns" --ignore-not-found --wait=true
kubectl apply -k "$dir"

kubectl wait job/snipvault-migrate -n "$ns" --for=condition=complete --timeout=10m
for deployment in snipvault-api snipvault-worker snipvault-beat; do
  kubectl rollout status "deployment/$deployment" -n "$ns" --timeout=10m
done
