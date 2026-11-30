#!/usr/bin/env bash
# Run as the deployment user. The account must be able to control its systemd unit.
set -Eeuo pipefail
umask 077

if (( $# < 3 || $# > 5 )); then
    echo "Uso: $0 DIRETORIO SERVICO REF [VENV] [BASE_SQLITE]" >&2
    exit 2
fi

root=$(realpath -e -- "$1")
service=$2
ref=$3
venv=$(realpath -e -- "$root/${4:-.venv}")
database=$(realpath -e -- "$root/${5:-car_reports.db}")
case ${CARBOT_SYSTEMD_SCOPE:-user} in
    user) systemd=(systemctl --user); service_control=("${systemd[@]}") ;;
    system)
        systemd=("$(command -v systemctl)")
        service_control=(sudo -n "${systemd[@]}")
        ;;
    *) echo "CARBOT_SYSTEMD_SCOPE deve ser user ou system." >&2; exit 2 ;;
esac
[[ $service =~ ^[a-zA-Z0-9@._-]+\.service$ ]]
[[ $venv == "$root/"* && -x "$venv/bin/python" ]]
[[ $database == "$root/"* && -f $database && $database != "$venv/"* ]]
[[ $(git -C "$root" rev-parse --show-toplevel) == "$root" ]]
[[ -z $(git -C "$root" status --porcelain --untracked-files=no) ]]
"${systemd[@]}" is-active --quiet "$service"
[[ $("${systemd[@]}" show "$service" --property=WorkingDirectory --value) == "$root" ]]
test "$("${systemd[@]}" show "$service" --property=ExecStart --value | grep -Fc "path=$venv/bin/python ")" -eq 1
python_candidate=${CARBOT_PYTHON:-"$venv/bin/python"}
if ! python_base=$("$python_candidate" -c 'import sys; assert sys.version_info >= (3, 10); print(sys._base_executable)' 2>/dev/null) \
        || [[ $python_base != /* || ! -x $python_base || $python_base == "$venv/"* ]] \
        || ! "$python_base" -m ensurepip --version >/dev/null 2>&1; then
    echo "O CarBot requer Python 3.10 ou mais recente com suporte venv. Define CARBOT_PYTHON com o caminho de um Python compatível." >&2
    exit 2
fi
if ! command -v tesseract >/dev/null \
        || ! tesseract --list-langs 2>/dev/null | grep -Fxq por \
        || ! tesseract --list-langs 2>/dev/null | grep -Fxq eng \
        || [[ ! -f /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf ]]; then
    sudo -n apt-get update
    sudo -n apt-get install -y tesseract-ocr tesseract-ocr-por tesseract-ocr-eng fonts-dejavu-core
fi

backup_root="${XDG_STATE_HOME:-$HOME/.local/state}/carbot/backups"
mkdir -p -- "$backup_root"
exec 9>"$backup_root/update.lock"
flock -n 9
backup=$(mktemp -d "$backup_root/update.XXXXXXXX")
stage=$(mktemp -d "$(dirname "$root")/.carbot-stage.XXXXXXXX")
old_commit=$(git -C "$root" rev-parse HEAD)
old_branch=$(git -C "$root" symbolic-ref --quiet --short HEAD || true)
stopped=0
code_changed=0
venv_moved=0
database_backed_up=0
catalogue=$(dirname "$database")/rappelconso_catalogue.json
catalogue_changed=0

cleanup() {
    status=$?
    trap - EXIT
    if (( status != 0 && stopped )); then
        set +e
        rollback_failed=0
        "${service_control[@]}" stop "$service" || rollback_failed=1
        if (( code_changed )); then
            if [[ -n $old_branch ]]; then
                git -C "$root" switch --no-overwrite-ignore "$old_branch" || rollback_failed=1
            else
                git -C "$root" switch --no-overwrite-ignore --detach "$old_commit" || rollback_failed=1
            fi
        fi
        if (( venv_moved )); then
            if [[ -e $venv ]]; then
                mv -- "$venv" "$stage/failed-venv" || rollback_failed=1
            fi
            mv -- "$stage/previous-venv" "$venv" || rollback_failed=1
        fi
        if (( catalogue_changed )); then
            cp -p -- "$backup/rappelconso_catalogue.json" "$catalogue" || rollback_failed=1
        fi
        if (( database_backed_up )); then
            "$python_base" - "$backup/carbot.sqlite" "$database" <<'PY' || rollback_failed=1
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + '?mode=ro', uri=True)) as source:
    with closing(sqlite3.connect(sys.argv[2])) as target:
        source.backup(target)
PY
        fi
        if (( ! rollback_failed )); then
            "${service_control[@]}" start "$service" || rollback_failed=1
            "${systemd[@]}" is-active --quiet "$service" || rollback_failed=1
        fi
        if (( rollback_failed )); then
            echo "Reposição incompleta. Cópia de segurança: $backup; ficheiros temporários: $stage" >&2
            exit 1
        fi
        echo "Versão anterior reposta. Cópia de segurança: $backup" >&2
    fi
    rm -rf -- "$stage"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ ${CARBOT_LOCAL_REF:-0} == 1 ]]; then
    [[ $ref == refs/heads/* ]]
    target=$(git -C "$root" rev-parse "$ref^{commit}")
else
    git -C "$root" fetch -- origin "$ref"
    target=$(git -C "$root" rev-parse 'FETCH_HEAD^{commit}')
fi
git -C "$root" merge-base --is-ancestor "$old_commit" "$target"
mkdir "$stage/source"
git -C "$root" archive "$target" | tar -x -C "$stage/source"
"$python_base" -m venv "$stage/validation-venv"
"$stage/validation-venv/bin/python" -m pip wheel --wheel-dir "$stage/wheels" -r "$stage/source/requirements.txt"
"$stage/validation-venv/bin/python" -m pip install --no-index --find-links "$stage/wheels" -r "$stage/source/requirements.txt"
(cd "$stage/source" && env -i PATH="$PATH" HOME="$stage" LANG=C.UTF-8 CAR_DB_PATH="$stage/validation.db" \
    LOCAL_AI_ENABLED=0 CONNECTORS_ALLOW_EXTERNAL=0 "$stage/validation-venv/bin/python" -m unittest discover -v)

if [[ -f "$stage/source/mechanical_catalogue.py" ]]; then
    (cd "$stage/source" && "$stage/validation-venv/bin/python" mechanical_catalogue.py)
fi

# Refresh only a catalogue already configured at the default location.
if [[ ${CARBOT_REFRESH_CATALOGUE:-1} == 1 && -f $catalogue && ! -L $catalogue ]]; then
    (cd "$stage/source" && CONNECTORS_ALLOW_EXTERNAL=1 \
        CARBOT_RECALL_CATALOGUE="$stage/rappelconso_catalogue.json" \
        "$stage/validation-venv/bin/python" -m history_sources refresh)
fi

# Back up the running configuration without copying credentials into Git.
printf '%s\n' "$old_commit" > "$backup/commit"
tar --exclude='./.git' --exclude="./${venv#"$root/"}" --exclude="./${database#"$root/"}" \
    --exclude="./${database#"$root/"}-wal" --exclude="./${database#"$root/"}-shm" \
    -C "$root" -czf "$backup/checkout.tar.gz" .
stopped=1
"${service_control[@]}" stop "$service"
"$python_base" - "$database" "$backup/carbot.sqlite" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + '?mode=ro', uri=True)) as source:
    with closing(sqlite3.connect(sys.argv[2])) as target:
        source.backup(target)
PY
database_backed_up=1

# Keep the old branch reference for rollback. Never overwrite ignored config.
git -C "$root" switch --no-overwrite-ignore --detach "$target"
code_changed=1
mv -- "$venv" "$stage/previous-venv"
venv_moved=1
"$python_base" -m venv "$venv"
"$venv/bin/python" -m pip install --no-index --find-links "$stage/wheels" -r "$root/requirements.txt"
"$venv/bin/python" -m pip check
if [[ -f $stage/rappelconso_catalogue.json ]]; then
    cp -p -- "$catalogue" "$backup/rappelconso_catalogue.json"
    catalogue_changed=1
    mv -- "$stage/rappelconso_catalogue.json" "$catalogue"
fi
"${service_control[@]}" start "$service"
sleep 5
"${systemd[@]}" is-active --quiet "$service"
if [[ ${CARBOT_CHECK_OLLAMA:-0} == 1 ]]; then
    timeout 15s ollama show "${OLLAMA_MODEL:-qwen2.5:3b}" >/dev/null
fi
echo "CarBot atualizado para $target. Cópia de segurança: $backup"
