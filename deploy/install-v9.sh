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
series=${CARBOT_RELEASE_SERIES:-9}
case $series in
    9) pinned=${CARBOT_V9_REVISION:-} ;;
    10) pinned=${CARBOT_V10_REVISION:-} ;;
    *) echo 'Série de lançamento inválida.' >&2; exit 2 ;;
esac
release_ref="refs/heads/codex/carbot-v$series"
if [[ $input == --origin ]]; then
    release=$pinned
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
        merge_dir=$stage/source
        conflicts=$(git -C "$merge_dir" diff --name-only --diff-filter=U)
        # Resolve only the exact file versions reviewed in the V8.2 server reconciliation.
        if [[ $series == 9 && $conflicts == $'clean_dashboard.py\ninvestigation_pt.py' ]] &&
           [[ $(git -C "$merge_dir" rev-parse :1:clean_dashboard.py :2:clean_dashboard.py :3:clean_dashboard.py) == \
              $'b9398ecaa017cba5cd4c02c8c475770ae3809fce\n1c4a07a04170de24457f7d96bc17c20747e7af00\n91d6c39d77b21279e8bb4783e86421a9ba80e1b8' ]] &&
           [[ $(git -C "$merge_dir" rev-parse :1:investigation_pt.py :2:investigation_pt.py :3:investigation_pt.py) == \
              $'2526c1235daf7cc87d5bcc5316f68e83db908ac8\ndd4b28fd8e4d3857a86ed441ff597658ebf5efc7\n8cd8123b287d8a94fce1abc59f5e72d85c639a91' ]]; then
            git -C "$merge_dir" checkout --theirs -- clean_dashboard.py investigation_pt.py
            git -C "$merge_dir" add -- clean_dashboard.py investigation_pt.py
            git -C "$merge_dir" diff --cached --check
            git -C "$merge_dir" -c user.name=CarBot -c user.email=carbot@localhost \
                commit -m 'Integrar CarBot V9 com correções locais revistas'
        else
            echo 'A integração isolada encontrou conflitos. O checkout e o serviço em execução foram preservados.' >&2
            printf '%s\n' "$conflicts" >&2
            exit 1
        fi
    fi
    target=$(git -C "$stage/source" rev-parse HEAD)
fi
git -C "$root" merge-base --is-ancestor "$old" "$target"
git -C "$root" merge-base --is-ancestor "$release" "$target"
[[ $(git -C "$root" rev-parse HEAD) == "$old" ]]
target_ref="refs/heads/carbot-local-v$series-$target"
git -C "$root" update-ref "$target_ref" "$target"
git -C "$root" show "$target:deploy/update-ubuntu.sh" > "$stage/update.sh"
CARBOT_LOCAL_REF=1 bash "$stage/update.sh" "$root" "$service" "$target_ref" "$venv" "$database"
