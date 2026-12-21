#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
nub --no-env-file --cwd packages/contracts run build
nub --no-env-file --cwd packages/design-tokens run build

# OpenNext only checks for a known lockfile name to locate the workspace.
# Keep the alias transient and fail if a file already exists.
ln -s nub.lock pnpm-lock.yaml
trap 'unlink "$root/pnpm-lock.yaml"' EXIT
cd apps/web
export NEXT_TELEMETRY_DISABLED=1 CACHE_REDIS_URL='' E2E_FAKE_PLAYER=false
nub --no-env-file dlx @opennextjs/aws@4.3.1 build --config-path ../../infra/web/open-next.config.ts
unlink "$root/pnpm-lock.yaml"
trap - EXIT
node "$root/infra/web/prepare-server.mjs"

# Both the image optimizer and profile preview cards need native ARM64 Sharp.
sharp=$(node -p "require('./node_modules/sharp/package.json').version")
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
printf '{"private":true,"dependencies":{"sharp":"%s"}}\n' "$sharp" > "$temp/package.json"
nub --no-env-file --cwd "$temp" install --no-frozen-lockfile --ignore-scripts \
  --node-linker hoisted --os linux --cpu arm64 --libc glibc
test -f "$temp/node_modules/@img/sharp-linux-arm64/package.json"
test -f "$temp/node_modules/@img/sharp-libvips-linux-arm64/package.json"
server=.open-next/server-functions/default/apps/web
cp -R "$temp/node_modules/." "$server/node_modules/"
mv "$temp/node_modules" .open-next/image-optimization-function/
# OpenNext excludes Sharp but Turbopack still imports its hashed alias.
for alias in "$server"/.next/node_modules/sharp-*; do
  test -L "$alias"
  ln -sfn ../../node_modules/sharp "$alias"
  test -f "$alias/package.json"
done
test -f .open-next/assets/ort/ort-wasm-simd-threaded.wasm

# Exercise the packaged SSR handler with network access disabled.
cd .open-next/server-functions/default
# A nub-installed node shim injects a native addon. Use the underlying binary
# so the offline check can keep native addons and network access disabled.
node_binary=$(node -p 'process.execPath')
env -i PATH="$PATH" AWS_REGION=sa-east-1 NODE_ENV=production \
  NEXT_PUBLIC_API_URL="$NEXT_PUBLIC_API_URL" NEXT_PUBLIC_SITE_URL="$NEXT_PUBLIC_SITE_URL" \
  API_URL=http://127.0.0.1:3333 REVALIDATE_SECRET=offline-build-verification-only-placeholder \
  "$node_binary" --permission --allow-fs-read='*' "$root/infra/web/prepare-server.mjs" --verify
