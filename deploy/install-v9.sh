#!/usr/bin/env bash
# Integrate the release with committed local changes before transactional deployment.
set -Eeuo pipefail
umask 077

if (( $# < 3 || $# > 5 )); then
    echo "Uso: $0 PACOTE|--origin DIRETORIO SERVICO [VENV] [BASE_SQLITE]" >&2
    exit 2
fi
input=$1
root=$(realpath -e -- "$2")
service=$3
venv=${4:-.venv}
database=${5:-car_reports.db}
[[ $(git -C "$root" rev-parse --show-toplevel) == "$root" ]]
[[ -z $(git -C "$root" status --porcelain --untracked-files=no) ]]
release_ref=refs/heads/codex/carbot-v9
if [[ $input == --origin ]]; then
    release=${CARBOT_V9_REVISION:-}
    [[ $release =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" fetch --no-tags origin "$release_ref"
    [[ $(git -C "$root" rev-parse FETCH_HEAD) == "$release" ]]
else
    bundle=$(realpath -e -- "$input")
    git -C "$root" bundle verify "$bundle"
    release=$(git bundle list-heads "$bundle" "$release_ref" | awk '{print $1}')
    [[ $release =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" fetch --no-tags -- "$bundle" "$release_ref"
fi
old=$(git -C "$root" rev-parse HEAD)
stage=$(mktemp -d)
cleanup() {
    if [[ -f $stage/source/.git ]]; then
        git -C "$root" worktree remove --force "$stage/source" || return
    fi
    rm -rf -- "$stage"
}
trap cleanup EXIT

target=$release
if git -C "$root" merge-base --is-ancestor "$release" "$old"; then
    target=$old
elif ! git -C "$root" merge-base --is-ancestor "$old" "$release"; then
    git -C "$root" worktree add --detach "$stage/source" "$old"
    if ! git -C "$stage/source" -c user.name=CarBot -c user.email=carbot@localhost \
        merge --no-ff --no-edit "$release"; then
        echo 'A integração isolada encontrou conflitos. O checkout e o serviço em execução foram preservados.' >&2
        git -C "$stage/source" diff --name-only --diff-filter=U >&2
        exit 1
    fi
    target=$(git -C "$stage/source" rev-parse HEAD)
fi
git -C "$root" merge-base --is-ancestor "$old" "$target"
git -C "$root" merge-base --is-ancestor "$release" "$target"
[[ $(git -C "$root" rev-parse HEAD) == "$old" ]]
target_ref="refs/heads/carbot-local-v9-$target"
git -C "$root" update-ref "$target_ref" "$target"
git -C "$root" show "$target:deploy/update-ubuntu.sh" > "$stage/update.sh"
CARBOT_LOCAL_REF=1 bash "$stage/update.sh" "$root" "$service" "$target_ref" "$venv" "$database"
