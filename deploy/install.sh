#!/usr/bin/env bash
# Install or upgrade PSM, Phone Services Manager. Voice Apps runs this script as root, from Software Upgrades >
# Install/Upgrade or from its command voice-apps-install. Nobody is there to answer: it asks nothing. By hand, to see what it
# would do:
#
#   bash deploy/install.sh --dry-run
#
# Installing the same version again repairs what is missing. When the script cannot go on, it stops with "error: " and one
# sentence: Voice Apps shows this sentence on its page. It checks first, and changes something only after its checks.

# Stop at the first command that fails (finish() then says in which step).
set -euo pipefail

# ----- the application: these lines are its own, the rest is the same in every application -----

APP=voice-psm       # the name of the repository, the package, the system user, the service and the folders
NAME="Phone Services Manager"    # the name in the messages
PLACE=/psm          # the pages' address on the server, as in deploy/apache, config.example.toml and the product file
# The level of Voice Apps it needs. voice-apps-install reads this line before the installation: nothing else on it.
VOICE_APPS_LEVEL=10

# ----- where everything goes. Voice Apps finds the application by these paths: do not change them -----

SRC=/opt/$APP/src
VENV=/opt/$APP/venv
CONFIG=/etc/$APP/config.toml
UNIT=/etc/systemd/system/$APP.service
APACHE=/etc/apache2
PRODUCT=/etc/voice-apps.d/$APP.toml
COMMAND=/usr/local/bin/$APP
VOICE_APPS=/usr/local/sbin/voice-apps-update
VOICE_APPS_CLIENT=/opt/voice-apps/src/client    # the library of the common login and pages

CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)    # the version to install: the folder this script is in
DRY_RUN=0
PAUSE=2        # seconds between two tries
PLACED=()      # what put() wrote, for take_back()
STEP=""        # the title of the step, for finish()

say() { STEP=$*; printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; STEP=""; exit 1; }

case "${1:-}" in
    "") ;;
    --dry-run) DRY_RUN=1 ;;
    --help) sed -n '2,/^$/s/^# \{0,1\}//p' "$0"; exit 0 ;;    # the comment at the top
    *) die "unknown option: $1 (there are --dry-run and --help)" ;;
esac

TMP=$(mktemp -d)
# At the end, whatever happens. A command that failed without a sentence of die() gets one here.
finish() {
    [ $? = 0 ] || [ -z "$STEP" ] || printf 'error: a command failed in the step "%s" (above)\n' "$STEP" >&2
    rm -rf "$TMP"
}
trap finish EXIT

# A command that changes the server. With --dry-run it is only printed.
run() {
    if [ "$DRY_RUN" = 1 ]; then
        printf '    would run:'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

# put NEW DEST: the file NEW at DEST. A file that is there already and differs is kept as DEST.bak.
put() {
    if cmp -s "$1" "$2"; then
        note "$2: unchanged"
        return
    fi
    if [ -e "$2" ]; then
        note "$2: replaced; the file before is now $2.bak"
        run cp -p "$2" "$2.bak"
        PLACED+=("bak $2")
    else
        note "$2: new"
        PLACED+=("new $2")
    fi
    run install -m 644 -o root -g root "$1" "$2"
}

# ----- the checks: nothing is changed before they have all passed -----

checks() {
    say "Checking the server"
    [ "$DRY_RUN" = 1 ] || [ "$(id -u)" = 0 ] || die "run as root (su - or sudo -i first), or with --dry-run"
    # Voice Apps gives everything the script needs: Python, Apache and its two sites, the library, the login.
    [ -x "$VOICE_APPS" ] || die "Voice Apps is not installed on this server: install it first"
    "$VOICE_APPS" --require "$VOICE_APPS_LEVEL" >/dev/null 2>&1 ||
        die "$NAME needs Voice Apps level $VOICE_APPS_LEVEL or later: upgrade Voice Apps first"
    # The server's name and the name of Apache's sites: Voice Apps knows them. Never ask, never guess.
    HOST=$("$VOICE_APPS" --host 2>/dev/null) || true
    SITE=$("$VOICE_APPS" --site 2>/dev/null) || true
    [[ $HOST =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ && $SITE =~ ^[a-z0-9][a-z0-9-]*$ ]] ||
        die "Voice Apps does not give this server's name: install Voice Apps again"
    # The settings file is never overwritten: one that names another address would make every form fail.
    if [ -r "$CONFIG" ] && ! grep -qE "^ *admin_base_url *= *\"https://$HOST$PLACE/?\"" "$CONFIG"; then
        die "$CONFIG does not hold admin_base_url = \"https://$HOST$PLACE\": correct this line, then install again"
    fi
    note "https://$HOST$PLACE/, Apache's sites $SITE and $SITE-ssl"
}

# ----- the steps -----

# The service runs as a user of its own, with the application's name: Voice Apps' login knows the application by it.
system_user() {
    say "The system user $APP"
    if getent passwd "$APP" >/dev/null; then
        note "already there"
    else
        run useradd --system --user-group --home-dir "/var/lib/$APP" --no-create-home --shell /usr/sbin/nologin "$APP"
    fi
}

# Without what a folder of tests may hold: a Python environment, settings, a database.
copy_files() {
    tar -C "$1" --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.egg-info' --exclude=.pytest_cache \
        --exclude=./build --exclude=./dist --exclude=./config.toml --exclude='*.db*' -cf - . |
        tar -C "$2" --no-same-owner -xf -
}

# The code goes in a NEW folder, which then takes the place of the old one. Voice Apps sees by this that something was
# changed: if the installation fails after this step, it puts the previous version back. Never copy over the old folder.
copy_code() {
    say "The code: $SRC"
    run rm -rf "$SRC.new" "$SRC.old"
    run mkdir -p "$SRC.new"
    run copy_files "$CODE" "$SRC.new"
    run chmod -R u=rwX,go=rX "$SRC.new"
    [ ! -e "$SRC" ] || run mv "$SRC" "$SRC.old"
    run mv "$SRC.new" "$SRC"
    run rm -rf "$SRC.old"
}

# The application's own Python environment. Voice Apps reads the installed version in it.
python_env() {
    say "The Python environment: $VENV"
    [ -x "$VENV/bin/python" ] || run python3 -m venv "$VENV"
    # Voice Apps' library first, from its folder on this server. What an earlier build left there would be installed again.
    run rm -rf "$VOICE_APPS_CLIENT/build"
    run "$VENV/bin/pip" install --quiet --disable-pip-version-check --upgrade "$VOICE_APPS_CLIENT"
    # Then the application. pip fetches the packages of pyproject.toml from PyPI.
    run "$VENV/bin/pip" install --quiet --disable-pip-version-check --upgrade "$SRC"
    run ln -sfn "$VENV/bin/$APP" "$COMMAND"
}

config_file() {
    say "The settings file: $CONFIG"
    if [ -e "$CONFIG" ]; then
        note "already there: never overwritten"
        return
    fi
    sed "s/svc\.example\.net/$HOST/g" "$CODE/config.example.toml" > "$TMP/config.toml"
    run mkdir -p "$(dirname "$CONFIG")"
    run install -m 640 -o root -g "$APP" "$TMP/config.toml" "$CONFIG"
}

# The service's socket, as its settings file says.
listen_socket() { sed -n 's/^ *listen_socket *= *"\([^"]*\)".*/\1/p' "$CONFIG"; }

started() { systemctl is-active --quiet "$APP" && [ -S "$(listen_socket)" ]; }

service() {
    say "The service: $UNIT"
    run install -m 644 -o root -g root "$CODE/deploy/systemd/$APP.service" "$UNIT"
    run systemctl daemon-reload
    run systemctl enable "$APP"     # else it does not come back after a reboot, and nothing says so
    run systemctl restart "$APP"    # else the old version goes on, and Voice Apps takes it for the new one
    [ "$DRY_RUN" = 0 ] || return 0
    local i
    for i in 1 2 3 4 5 6 7 8 9 10; do
        if started; then
            note "running"
            return
        fi
        sleep "$PAUSE"
    done
    journalctl -u "$APP" -n 30 --no-pager || true
    die "$NAME did not start (above: the last lines of its log)"
}

# place FILE DEST: a file of deploy/apache at DEST, with this server's names in the place of the example's. The host's
# name is held as a line break meanwhile, because it holds the site's name too.
place() {
    sed -e 's/svc\.example\.net/\n/g' -e "s/\bsvc\b/$SITE/g" -e "s/\n/$HOST/g" "$CODE/deploy/apache/$1" > "$TMP/$1"
    put "$TMP/$1" "$2"
}

# Puts back what place() replaced, and removes what it added.
take_back() {
    local entry
    for entry in "${PLACED[@]}"; do
        case "$entry" in
            bak*) run mv -f "${entry#* }.bak" "${entry#* }" ;;
            new*) run rm -f "${entry#* }" ;;
        esac
        note "${entry#* }: taken back"
    done
}

# Two files, in the folders of Voice Apps' sites. The names of the files are fixed: Voice Apps saves these two.
apache() {
    say "Apache: the folders $APACHE/$SITE.d and $APACHE/$SITE-ssl.d"
    local member=1
    if ! id -nG www-data | tr ' ' '\n' | grep -x "$APP" >/dev/null; then
        run usermod -aG "$APP" www-data    # Apache's user: only the group opens the service's socket
        member=0
    fi
    place "$APP.conf" "$APACHE/$SITE.d/$APP.conf"
    place "$APP-ssl.conf" "$APACHE/$SITE-ssl.d/$APP-ssl.conf"
    if [ ${#PLACED[@]} = 0 ] && [ "$member" = 1 ]; then
        note "nothing changed: Apache is not restarted"
        return
    fi
    # Every application of the server shares this Apache: never leave it a file that it refuses.
    if ! run apache2ctl configtest; then
        [ ${#PLACED[@]} -gt 0 ] || die "Apache refuses its configuration (above), and $NAME's files are not the reason"
        take_back
        die "Apache refused $NAME's files (above): they were taken back"
    fi
    run systemctl restart apache2    # a restart, not a reload: Apache's processes must join the new group
}

# The product file puts the application on the login page and in the Navigation menu. voice-apps-update reads it, and
# makes the folder of the application's private socket: the system user made above must be there.
shared_login() {
    say "The common login: $PRODUCT"
    put "$CODE/deploy/voice-apps/$APP.toml" "$PRODUCT"
    run "$VOICE_APPS" || warn "voice-apps-update failed (above): nobody may be able to log in to $NAME yet"
}

# Voice Apps opens the private socket some seconds after voice-apps-update: try again for a while. A warning only: the
# installation is not undone because the login does not answer.
check_login() {
    say "The common login, seen by $NAME"
    if [ "$DRY_RUN" = 1 ]; then
        note "would run, as the user $APP: $VENV/bin/$APP check"
        return
    fi
    local i answer=""
    for i in 1 2 3 4 5 6 7 8 9 10; do
        if answer=$(cd / && runuser -u "$APP" -- "$VENV/bin/$APP" --config "$CONFIG" check 2>&1); then
            note "it answers"
            return
        fi
        sleep "$PAUSE"
    done
    printf '%s\n' "$answer" | sed 's/^/    /'
    warn "\"$APP check\" found a problem (above): systemctl status voice-apps"
}

main() {
    checks
    system_user
    copy_code
    python_env
    config_file
    service
    apache
    shared_login
    check_login
    [ "$DRY_RUN" = 0 ] || { say "Nothing was changed: this was a dry run"; return; }
    say "Done: https://$HOST/, then $NAME in Navigation"
}

main
