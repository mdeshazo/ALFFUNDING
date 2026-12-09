#!/usr/bin/env bash
# Set up ALF Funding outreach: Sellbird pinned to a tested release, plus the
# sellbird-alf extension and ALF Funding's config.
#
#   ./setup.sh                 install or update everything
#   ./setup.sh --config-only   just copy config/ into the Sellbird checkout again
#
# Sellbird itself is not stored in this repo. It's cloned into outreach/sellbird
# (gitignored) so upgrading is a one line change to SELLBIRD_REF below.
set -euo pipefail

SELLBIRD_REPO="https://github.com/ethanplusai/sellbird.git"
SELLBIRD_REF="6b118c61ce5a855268708a26264b0288fe2ee258"   # Sellbird 0.5.0, tested with sellbird-alf

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHECKOUT="$HERE/sellbird"
VENV="$HERE/.venv"

copy_config() {
  cp "$HERE/config/sellbird.local.yaml" "$CHECKOUT/sellbird.local.yaml"
  mkdir -p "$CHECKOUT/skills"
  cp "$HERE/config/email_rules.md" "$CHECKOUT/skills/email_rules.md"
  if [ ! -f "$CHECKOUT/.env" ]; then
    cp "$CHECKOUT/.env.example" "$CHECKOUT/.env"
    printf '\n' >> "$CHECKOUT/.env"
    cat "$HERE/config/alf.env.example" >> "$CHECKOUT/.env"
    echo "Created $CHECKOUT/.env. Fill in the mailbox, verifier and PIPELINE_WEB_TOKEN."
  elif ! grep -q '^PIPELINE_WEB_TOKEN=' "$CHECKOUT/.env"; then
    printf '\n' >> "$CHECKOUT/.env"
    cat "$HERE/config/alf.env.example" >> "$CHECKOUT/.env"
    echo "Added the ALF Funding settings to $CHECKOUT/.env."
  fi
  echo "Config copied into $CHECKOUT."
}

if [ "${1:-}" = "--config-only" ]; then
  [ -d "$CHECKOUT" ] || { echo "Run ./setup.sh first."; exit 1; }
  copy_config
  exit 0
fi

PY=""
for candidate in python3.13 python3.12 python3.11; do
  if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
done
if [ -z "$PY" ]; then
  echo "Sellbird needs Python 3.11 or newer. On a Mac: brew install python@3.13"
  exit 1
fi

if [ ! -d "$CHECKOUT/.git" ]; then
  git clone "$SELLBIRD_REPO" "$CHECKOUT"
fi
git -C "$CHECKOUT" fetch --quiet origin
git -C "$CHECKOUT" checkout --quiet "$SELLBIRD_REF"

if [ ! -x "$VENV/bin/python" ]; then
  "$PY" -m venv "$VENV"
fi
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -e "$CHECKOUT"
"$VENV/bin/pip" install --quiet -e "$HERE/sellbird-alf"

copy_config

cat <<EOF

Done. Next:
  cd "$CHECKOUT"
  source "$VENV/bin/activate"
  sellbird microsoft auth        # or: sellbird gmail auth (match channels.email.provider)
  sellbird discover --estimate   # see the searches before anything runs
  sellbird dashboard
  sellbird run
EOF
