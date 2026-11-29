#!/usr/bin/env bash
# Prepare a local release from the reviewed Ubuntu worktree and run the updater.
set -Eeuo pipefail
umask 077
[[ $# == 4 ]] || { echo "Uso: $0 CHECKOUT WORKTREE PATCH COMMIT_V7" >&2; exit 2; }
root=$(realpath -e -- "$1")
tested=$(realpath -e -- "$2")
patch=$(realpath -e -- "$3")
revision=$4
[[ $revision =~ ^[0-9a-f]{40}$ ]]
[[ $root != "$tested" ]]
[[ $(git -C "$root" rev-parse --git-common-dir) == .git ]]
[[ $(git -C "$tested" rev-parse --git-common-dir) == "$root/.git" ]]
v7=$(git -C "$root" rev-parse "$revision^{commit}")
[[ $v7 == "$revision" ]]

legacy=(bot.py clean_dashboard.py investigation_pt.py listing_history.py vehicle_photos.py vin_international.py)
local_only=(country_router.py test_v60.py)
[[ -z $(git -C "$root" diff --cached --name-only) ]]
git -C "$root" diff HEAD -- "${legacy[@]}" | cmp -s "$patch" - || {
    echo "O código da instalação mudou depois de criar o patch." >&2
    exit 2
}
for f in "${local_only[@]}"; do
    [[ -f $root/$f && -f $tested/$f ]]
    cmp -s "$root/$f" "$tested/$f" || {
        if [[ $f != country_router.py ]]; then
            echo "O teste local mudou desde a validação." >&2
            exit 2
        fi
        git -C "$root" show "$v7:$f" | cmp -s "$tested/$f" -
    }
done

state=$(mktemp -d)
cleanup() {
    if [[ -e $state/source/.git ]]; then
        git -C "$root" worktree remove --force "$state/source"
    fi
    rm -rf -- "$state"
}
trap cleanup EXIT
old=$(git -C "$root" rev-parse HEAD)
git -C "$root" merge-base --is-ancestor "$old" "$v7"

# Reproduce exactly the tested merge without copying ignored files or credentials.
git -C "$root" worktree add --detach "$state/source" "$v7"
v7_git() { git -C "$state/source" "$@"; }
v7_git apply --3way --exclude=vin_international.py "$patch"
for f in "${legacy[@]}" country_router.py; do
    v7_git show ":$f" | cmp -s "$tested/$f" - || {
        echo "A cópia testada diverge no ficheiro $f." >&2
        exit 2
    }
done
cp -- "$tested/test_v60.py" "$state/source/"
v7_git add -- test_v60.py
tree=$(v7_git write-tree)

# Save the original local source as a commit in the current checkout.
git -C "$root" add -- "${legacy[@]}" "${local_only[@]}"
git -C "$root" -c user.name=CarBot -c user.email=carbot@localhost commit -m 'Guardar versão local do CarBot antes da V7'
baseline=$(git -C "$root" rev-parse HEAD)
release=$(git -C "$root" -c user.name=CarBot -c user.email=carbot@localhost commit-tree "$tree" -p "$baseline" -p "$v7" -m 'Integrar a V7 validada com as alterações locais')
ref="refs/heads/carbot-local-v7-${release:0:12}"
git -C "$root" update-ref "$ref" "$release"
git -C "$root" show "$v7:deploy/update-ubuntu.sh" > "$state/update.sh"
CARBOT_LOCAL_REF=1 CARBOT_SYSTEMD_SCOPE=system bash "$state/update.sh" "$root" carbot.service "$ref" venv312 car_reports.db
