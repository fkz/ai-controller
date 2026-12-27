{ lib, stdenv, fetchurl, python314, autoPatchelfHook, zlib }:

let
  lock = lib.importJSON ./wheels.json;
  wheels = lib.mapAttrsToList (url: sha256: fetchurl { inherit url sha256; }) lock.wheels;
in
stdenv.mkDerivation {
  pname = "mistral-vibe";
  inherit (lock) version;
  dontUnpack = true;
  nativeBuildInputs = [ autoPatchelfHook python314.pkgs.pip ];
  buildInputs = [ stdenv.cc.cc.lib zlib ];

  installPhase = ''
    runHook preInstall
    mkdir -p wheels "$out/bin"
    ${lib.concatMapStringsSep "\n" (wheel: "ln -s ${wheel} wheels/${wheel.name}") wheels}

    ${python314}/bin/python3 -m venv --without-pip "$out/libexec"
    # Precompile the Python modules here, since the runtime environment is read-only.
    PYTHONHASHSEED=0 pip --python "$out/libexec/bin/python" install \
      --no-index --find-links=wheels --no-cache-dir "mistral-vibe==$version"
    for cmd in vibe vibe-acp; do
      ln -s "../libexec/bin/$cmd" "$out/bin/$cmd"
    done
    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    export HOME="$TMPDIR" VIBE_ENABLE_TELEMETRY=false VIBE_ENABLE_UPDATE_CHECKS=false
    for cmd in vibe vibe-acp; do
      "$out/bin/$cmd" --version | grep -Fx "$cmd $version"
    done
    "$out/bin/vibe" --help > /dev/null
  '';

  meta.platforms = [ "x86_64-linux" ];
}
