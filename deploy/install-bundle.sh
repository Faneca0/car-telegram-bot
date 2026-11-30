#!/usr/bin/env bash
# Import a local CarBot revision and use the existing transactional installer.
set -Eeuo pipefail
umask 077

if (( $# < 3 || $# > 5 )); then
    echo "Uso: $0 PACOTE DIRETORIO SERVICO [VENV] [BASE_SQLITE]" >&2
    exit 2
fi

bundle=$(realpath -e -- "$1")
root=$(realpath -e -- "$2")
service=$3
venv=${4:-.venv}
database=${5:-car_reports.db}
bundle_ref=refs/heads/codex/carbot-v8-2
[[ $(git -C "$root" rev-parse --show-toplevel) == "$root" ]]
git -C "$root" bundle verify "$bundle"
revision=$(git bundle list-heads "$bundle" "$bundle_ref" | awk '{print $1}')
[[ $revision =~ ^[0-9a-f]{40}$ ]]
release_ref="refs/heads/carbot-local-v8-2-${revision}"
git -C "$root" fetch --no-tags -- "$bundle" "$bundle_ref:$release_ref"
git -C "$root" merge-base --is-ancestor HEAD "$release_ref"

installer=$(mktemp)
trap 'rm -f -- "$installer"' EXIT
git -C "$root" show "$revision:deploy/update-ubuntu.sh" > "$installer"
CARBOT_LOCAL_REF=1 bash "$installer" "$root" "$service" "$release_ref" "$venv" "$database"
