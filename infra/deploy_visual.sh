#!/usr/bin/env bash
# Deploys the visual service. The real script lives with the service (src/visual/deploy.sh),
# with the same settings as before (4 GiB, 2 CPU, CPU boost, concurrency 1, timeout 900 s,
# max 3 instances, service account visual@, callable only by api-service); this wrapper keeps
# the infra/ command working. Options pass through (SHADOW_MODEL, INVOKERS, DRY_RUN, ...).
#   bash infra/deploy_visual.sh
exec "$(dirname "$0")/../src/visual/deploy.sh" "$@"
