#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

checksum() {
  local actual
  actual=$(sha256sum "$2")
  if [[ ${actual%% *} != "$1" ]]; then
    fail "CometBFT input checksum failed: $2"
  fi
}

[[ $# == 2 ]] || fail 'Usage: prepare-cometbft-source.sh ARCHIVE DESTINATION'
archive=$1
destination=$2
: "${COMETBFT_VERSION:?}" "${COMETBFT_SOURCE_COMMIT:?}" "${COMETBFT_SOURCE_URL:?}"
: "${COMETBFT_SOURCE_SHA256:?}"
[[ ${COMETBFT_VERSION} == 0.40.0 ]] || fail 'Pinned upstream release requires COMETBFT_VERSION=0.40.0'
[[ ${COMETBFT_SOURCE_COMMIT} =~ ^[0-9a-f]{40}$ ]] || fail 'Invalid COMETBFT_SOURCE_COMMIT'
[[ ${COMETBFT_SOURCE_SHA256} =~ ^[0-9a-f]{64}$ ]] || fail 'Invalid COMETBFT_SOURCE_SHA256'
[[ ${COMETBFT_SOURCE_URL} == "https://codeload.github.com/cometbft/cometbft/tar.gz/${COMETBFT_SOURCE_COMMIT}" ]] || fail 'Source URL must identify the pinned CometBFT commit'
[[ ! -e ${destination} && ! -L ${destination} ]] || fail 'Prepared source destination already exists'
checksum "$COMETBFT_SOURCE_SHA256" "$archive"

staging=$(mktemp -d "${destination}.stage.XXXXXX")
trap 'if [[ -n ${staging} ]]; then rm -rf -- "$staging"; fi' EXIT
tar -xzf "$archive" --strip-components=1 -C "$staging"
patch_digest=${COMETBFT_ABCI_FLUSH_PATCH_SHA256:-}
patch_provenance=''
build_id=$COMETBFT_SOURCE_COMMIT
if [[ -n $patch_digest ]]; then
  [[ $patch_digest =~ ^[0-9a-f]{64}$ ]] || fail 'Invalid ABCI flush patch digest'
  patch_file="$(dirname "$0")/cometbft-abci-flush-2ms.patch"
  checksum "$patch_digest" "$patch_file"
  [[ $COMETBFT_SOURCE_COMMIT == 0880b4d378f347ab16e54ec677ff50d803f37d62 &&
     $COMETBFT_SOURCE_SHA256 == c421c1461494d4e1e922a334f1899aab2f638e990a465316ed6e2437a8d71a66 ]] || fail 'Wrong base archive for ABCI flush patch'
  patch -d "$staging" -p1 -f -F 0 < "$patch_file"
  build_id="$COMETBFT_SOURCE_COMMIT.xian.$patch_digest"
  patch_provenance=$(printf ',"abci_flush_patch_sha256":"%s"' "$patch_digest")
fi
printf '%s\n' "$build_id" > "$staging/xian-cometbft-build-id"
printf '{"version":"%s","source_url":"%s","source_commit":"%s","source_sha256":"%s"%s}\n' \
  "$COMETBFT_VERSION" "$COMETBFT_SOURCE_URL" "$COMETBFT_SOURCE_COMMIT" \
  "$COMETBFT_SOURCE_SHA256" "$patch_provenance" > "$staging/xian-cometbft-provenance.json"
mv "$staging" "$destination"
staging=''
