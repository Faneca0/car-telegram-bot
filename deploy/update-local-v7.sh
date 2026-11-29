#!/usr/bin/env bash
# Integrate a published V7 revision with the current private Ubuntu release.
set -Eeuo pipefail
umask 077
[[ $# == 2 ]] || { echo "Uso: $0 CHECKOUT COMMIT_V7" >&2; exit 2; }
root=$(realpath -e -- "$1")
revision=$2
[[ $revision =~ ^[0-9a-f]{40}$ ]]
[[ $(git -C "$root" rev-parse "$revision^{commit}") == "$revision" ]]
[[ -z $(git -C "$root" status --porcelain --untracked-files=no) ]]
state=$(mktemp -d)
cleanup() {
    if [[ -f $state/source/.git ]]; then
        git -C "$root" worktree remove --force "$state/source"
    fi
    rm -rf -- "$state"
}
trap cleanup EXIT
git -C "$root" worktree add --detach "$state/source" HEAD
if ! git -C "$state/source" -c user.name=CarBot -c user.email=carbot@localhost merge --no-edit "$revision"; then
    echo "Conflito na junção local da V7. Ficheiros a rever:" >&2
    git -C "$state/source" diff --name-only --diff-filter=U >&2
    exit 1
fi
release=$(git -C "$state/source" rev-parse HEAD)
ref="refs/heads/carbot-local-v7-${release:0:12}"
git -C "$root" update-ref "$ref" "$release"
CARBOT_LOCAL_REF=1 CARBOT_SYSTEMD_SCOPE=system bash "$state/source/deploy/update-ubuntu.sh" \
    "$root" carbot.service "$ref" venv312 car_reports.db
