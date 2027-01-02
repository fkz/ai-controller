#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
sdk=${ANDROID_HOME:-$HOME/Android/Sdk}
tools=$sdk/build-tools/35.0.0
platform=$sdk/platforms/android-35/android.jar
case "${1:-}" in
  ""|--check) ;;
  *) echo "Usage: $0 [--check]" >&2; exit 2 ;;
esac
umask 077
mkdir -p dist
version=$(git rev-list --count HEAD)
version_name=$(cat VERSION)
if [[ $(git rev-parse --is-shallow-repository) == true && ${1:-} != --check ]]; then
  echo "Full Git history required for versionCode" >&2
  exit 1
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/classes"
cp -R clients/ui "$tmp/ui"
revision=""
if [[ -z $(git status --porcelain -- clients/ui clients/android VERSION) ]]; then
  revision=$(git rev-parse HEAD)
fi
[[ $version_name =~ ^[0-9][0-9A-Za-z.+-]*$ ]]
sed -i -e "s/@appRevision@/$revision/g" -e "s/@appVersion@/$version_name/g" \
  -e "s/data-build=\"\"/data-build=\"$version\"/" "$tmp/ui/index.html"
loader=()
if [[ -f /etc/NIXOS ]]; then loader=(ld.so); fi
"${loader[@]}" "$tools/aapt2" compile --dir clients/android/res -o "$tmp/res.zip"
"${loader[@]}" "$tools/aapt2" link "$tmp/res.zip" --replace-version --version-name "$version_name" --version-code "$version" -I "$platform" --manifest clients/android/AndroidManifest.xml -A "$tmp/ui" -o "$tmp/base.apk"
# Scrib Open Transcribe API, https://github.com/23rd/Scrib/tree/master/app/src/main/aidl
api=org/opentranscribe/api
mkdir -p "$tmp/generated/$api"
for src in clients/android/aidl/"$api"/*.aidl; do
  "${loader[@]}" "$tools/aidl" -p"${platform%/*}/framework.aidl" -Iclients/android/aidl -o"$tmp/generated" "$src"
done
javac --release 8 -encoding UTF-8 -classpath "$platform" -d "$tmp/classes" clients/android/*.java "$tmp/generated/$api"/*.java
java -cp "$tools/lib/d8.jar" com.android.tools.r8.D8 --min-api 28 --lib "$platform" --output "$tmp" "$tmp"/classes/de/fkz/aicontroller/*.class "$tmp/classes/$api"/*.class
jar uf "$tmp/base.apk" -C "$tmp" classes.dex
"${loader[@]}" "$tools/zipalign" -f 4 "$tmp/base.apk" "$tmp/aligned.apk"
if [[ ${1:-} == --check ]]; then
  "${loader[@]}" "$tools/zipalign" -c 4 "$tmp/aligned.apk"
  exit 0
fi

# Never generate a replacement key on a new runner. Only publish verified APKs.
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  : "${ANDROID_KEYSTORE_BASE64:?Missing Android keystore secret}"
  : "${ANDROID_KEYSTORE_PASSWORD:?Missing Android password secret}"
  key="$tmp/signing.p12"
  printf '%s' "$ANDROID_KEYSTORE_BASE64" | base64 --decode > "$key"
  unset ANDROID_KEYSTORE_BASE64
  password=env:ANDROID_KEYSTORE_PASSWORD
else
  key=.secrets/android-signing.p12
  password=file:.secrets/android-signing.pass
fi
signer="$tools/lib/apksigner.jar"
java -jar "$signer" sign --ks "$key" --ks-pass "$password" --ks-key-alias debug \
  --v4-signing-enabled false --out "$tmp/signed.apk" "$tmp/aligned.apk"
unset ANDROID_KEYSTORE_PASSWORD
certs=$(java -jar "$signer" verify --print-certs "$tmp/signed.apk")
digest=$(sed -n 's/^Signer #[0-9]* certificate SHA-256 digest: //p' <<< "$certs")
expected=3b37743aae0dea12c20b6756b8999e798d9b157fdb864b7071b6701b5335385f
if [[ $digest != "$expected" ]]; then
  echo "Unexpected Android signing certificate" >&2
  exit 1
fi
echo "Verified signing certificate SHA-256: $digest"
"${loader[@]}" "$tools/aapt2" dump badging "$tmp/signed.apk" | sed -n '1,8p'
mv "$tmp/signed.apk" dist/ai-controller.apk
if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then
  echo "Android $(cat VERSION) · versionCode $version" >> "$GITHUB_STEP_SUMMARY"
fi
