#!/bin/bash
# sync-profiles.sh - keep the Valar Hermes profiles in sync with this repo (the source of truth).
#
#   scripts/sync-profiles.sh diff    # show rendered-repo vs live differences (default)
#   scripts/sync-profiles.sh apply   # repo -> ~/.hermes (renders {{KEY}} from config.local; backs up live files)
#   scripts/sync-profiles.sh pull    # ~/.hermes -> repo (turns site values back into {{KEY}}; then commit)
#
# Synced per profile (manwe, varda, aule, iluvatar): SOUL.md and config.yaml only. Never .env.
# Site values (LAN addresses, node names, token ID) live in config.local (gitignored); see
# config.example. `apply` also deploys plugins/valar-tools into each profile and
# plugins/valar-kanban-guard into the main profile, reloading a changed plugin in the running
# gateway (disable + enable).
set -euo pipefail
umask 077

REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
HERMES_ROOT="${HERMES_ROOT:-$HOME/.hermes}"
CONFIG_LOCAL="${VALAR_CONFIG_LOCAL:-$REPO/config.local}"
PROFILES=(manwe varda aule iluvatar)
FILES=(SOUL.md config.yaml)
MODE="${1:-diff}"

[ "$(id -u)" -ne 0 ] || { echo "refusing to run as root" >&2; exit 2; }
command -v hermes >/dev/null || { echo "hermes not on PATH" >&2; exit 2; }
[ -f "$CONFIG_LOCAL" ] || { echo "missing $CONFIG_LOCAL (copy config.example and fill it in)" >&2; exit 2; }

# template render|unrender <file>: {{KEY}} <-> value from config.local, on stdout.
# render fails on an unknown or unfilled placeholder; unrender fails if a private-range IP remains.
template() {
    python3 -I - "$1" "$CONFIG_LOCAL" "$2" <<'PY'
import re, sys
mode, cfg_path, path = sys.argv[1:4]
values = {}
for n, line in enumerate(open(cfg_path, encoding="utf-8"), 1):
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    key, sep, val = line.partition("=")
    if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
        sys.exit(f"{cfg_path}:{n}: expected KEY=value")
    if re.search(r"<[^>]+>", val):
        sys.exit(f"{cfg_path}:{n}: {key} still has a <placeholder> value")
    values[key] = val
text = open(path, encoding="utf-8").read()
if mode == "render":
    missing = sorted({k for k in re.findall(r"\{\{([A-Z0-9_]+)\}\}", text) if k not in values})
    if missing:
        sys.exit(f"{path}: no value in config.local for {', '.join(missing)}")
    text = re.sub(r"\{\{([A-Z0-9_]+)\}\}", lambda m: values[m.group(1)], text)
else:
    for key, val in sorted(values.items(), key=lambda kv: -len(kv[1])):
        if val:
            text = text.replace(val, "{{%s}}" % key)
    leak = re.search(r"\b(10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)\b", text)
    if leak:
        sys.exit(f"{path}: private address {leak.group(0)} is not covered by config.local; add a key for it")
sys.stdout.write(text)
PY
}

# Refuse configs that carry a literal secret: keys must be ${VAR} references to the profile .env.
check_no_secrets() {
    if grep -nE '^\s*(api_key|key|token|password|secret)[A-Za-z_]*:\s*[^$[:space:]"'\''{]' "$1" \
        | grep -vE ':\s*(""|'\'''\''|null|~)\s*$' | grep -vE '^[0-9]+:\s*key_(env|cmd):' >/dev/null; then
        echo "refusing: $1 contains a literal secret-like value (use \${VAR})" >&2; exit 3
    fi
}

deploy_plugin() {  # <plugin> <dest profile home> <hermes -p arg or empty>
    local src="$REPO/plugins/$1" dest="$2/plugins/$1"
    if [ -d "$dest" ] && diff -rq -x __pycache__ "$src" "$dest" >/dev/null; then return 0; fi
    mkdir -p "$2/plugins"; rm -rf "$dest"; cp -r "$src" "$dest"; rm -rf "$dest/__pycache__"
    echo "deployed plugin $1 -> $dest"
    local p=(); [ -n "$3" ] && p=(-p "$3")
    (cd /tmp && hermes "${p[@]}" plugins disable "$1" >/dev/null 2>&1 || true
     cd /tmp && hermes "${p[@]}" plugins enable "$1" | tail -1)
}

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

case "$MODE" in
diff)
    rc=0
    for p in "${PROFILES[@]}"; do for f in "${FILES[@]}"; do
        template render "$REPO/profiles/$p/$f" > "$TMP/r"
        diff -u --label "repo/profiles/$p/$f (rendered)" --label "live/profiles/$p/$f" \
            "$TMP/r" "$HERMES_ROOT/profiles/$p/$f" || rc=1
    done; done
    [ $rc -eq 0 ] && echo "profiles in sync"
    exit $rc ;;
apply)
    stamp="$(date +%Y%m%d-%H%M%S)"
    for p in "${PROFILES[@]}"; do
        live="$HERMES_ROOT/profiles/$p"
        [ -d "$live" ] || { echo "profile $p missing: create it first (hermes profile create $p --clone-from manwe --no-alias)" >&2; exit 4; }
        for f in "${FILES[@]}"; do
            template render "$REPO/profiles/$p/$f" > "$TMP/$f"
            [ "$f" = config.yaml ] && check_no_secrets "$TMP/$f"
            if ! cmp -s "$TMP/$f" "$live/$f"; then
                mkdir -p "$live/backups/valar-sync-$stamp"
                [ -f "$live/$f" ] && cp -p "$live/$f" "$live/backups/valar-sync-$stamp/$f"
                install -m 600 "$TMP/$f" "$live/$f"
                echo "updated $p/$f (backup: backups/valar-sync-$stamp/$f)"
            fi
        done
        deploy_plugin valar-tools "$live" "$p"
    done
    deploy_plugin valar-kanban-guard "$HERMES_ROOT" ""
    echo "apply done" ;;
pull)
    for p in "${PROFILES[@]}"; do
        mkdir -p "$REPO/profiles/$p"
        for f in "${FILES[@]}"; do
            [ "$f" = config.yaml ] && check_no_secrets "$HERMES_ROOT/profiles/$p/$f"
            template unrender "$HERMES_ROOT/profiles/$p/$f" > "$TMP/$f"
            install -m 644 "$TMP/$f" "$REPO/profiles/$p/$f"
        done
    done
    git -C "$REPO" status --short profiles ;;
*) echo "usage: $0 [diff|apply|pull]" >&2; exit 2 ;;
esac
