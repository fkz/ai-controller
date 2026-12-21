#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
sdk=${ANDROID_HOME:-$HOME/Android/Sdk}
tools=$sdk/build-tools/35.0.0
platform=$sdk/platforms/android-35/android.jar
mkdir -p dist .secrets
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/classes"
loader=()
if [[ -f /etc/NIXOS ]]; then loader=(ld.so); fi
"${loader[@]}" "$tools/aapt2" compile --dir clients/android/res -o "$tmp/res.zip"
"${loader[@]}" "$tools/aapt2" link "$tmp/res.zip" -I "$platform" --manifest clients/android/AndroidManifest.xml -A clients/ui -o "$tmp/base.apk"
javac --release 8 -encoding UTF-8 -classpath "$platform" -d "$tmp/classes" clients/android/MainActivity.java
java -cp "$tools/lib/d8.jar" com.android.tools.r8.D8 --min-api 28 --lib "$platform" --output "$tmp" "$tmp"/classes/de/fkz/aicontroller/*.class
jar uf "$tmp/base.apk" -C "$tmp" classes.dex
"${loader[@]}" "$tools/zipalign" -f 4 "$tmp/base.apk" "$tmp/aligned.apk"
umask 077
key=.secrets/android-debug.p12
if [[ ! -f $key ]]; then
  keytool -genkeypair -keystore "$key" -storepass android -alias debug -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=AI Controller local debug"
fi
apk=dist/ai-controller-debug.apk
java -jar "$tools/lib/apksigner.jar" sign --ks "$key" --ks-pass pass:android --out "$apk" "$tmp/aligned.apk"
java -jar "$tools/lib/apksigner.jar" verify --verbose "$apk"
"${loader[@]}" "$tools/aapt2" dump badging "$apk" | head -8 || true
