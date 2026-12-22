#!/usr/bin/env bash
set -euo pipefail

KEY_PATH="${LUME_SIGNING_KEY:-$HOME/.config/lume-signing/lume-dicts-ed25519.pem}"
PUB_PATH="${LUME_SIGNING_PUB:-$HOME/.config/lume-signing/lume-dicts-ed25519.pub.pem}"

if [ ! -f "$KEY_PATH" ]; then
  echo "Chave privada Ed25519 não encontrada em: $KEY_PATH" >&2
  exit 1
fi

TMP_SIG="$(mktemp)"
trap 'rm -f "$TMP_SIG"' EXIT

openssl pkeyutl -sign -inkey "$KEY_PATH" -rawin -in dist/manifest.json -out "$TMP_SIG"
if [ -f "$PUB_PATH" ]; then
  openssl pkeyutl -verify -pubin -inkey "$PUB_PATH" -rawin -in dist/manifest.json -sigfile "$TMP_SIG"
fi

python3 -c '
import pathlib, sys
sig = pathlib.Path(sys.argv[1]).read_bytes()
assert len(sig) == 64
hex_sig = sig.hex() + "\n"
pathlib.Path("dist/manifest.json.sig").write_text(hex_sig)
pathlib.Path("manifest.json.sig").write_text(hex_sig)
print("Assinatura Ed25519 gravada em manifest.json.sig e dist/manifest.json.sig")
' "$TMP_SIG"
