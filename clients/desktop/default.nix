{ pkgs ? import <nixpkgs> {}, revision ? "" }:
let
  icons = pkgs.runCommand "ai-controller-icons" {
    nativeBuildInputs = [ pkgs.librsvg ];
  } ''
    install -Dm644 ${./icon.svg} "$out/share/icons/hicolor/scalable/apps/ai-controller.svg"
    for size in 16 32 48 64 128 256 512; do
      mkdir -p "$out/share/icons/hicolor/''${size}x''${size}/apps"
      rsvg-convert -w "$size" -h "$size" ${./icon.svg} \
        -o "$out/share/icons/hicolor/''${size}x''${size}/apps/ai-controller.png"
    done
  '';
  assets = pkgs.runCommand "ai-controller-ui" {} ''
    mkdir -p "$out/desktop"
    cp -r ${../ui} "$out/ui"
    chmod u+w "$out/ui" "$out/ui/index.html"
    substituteInPlace "$out/ui/index.html" --replace-fail '@appVersion@' '${pkgs.lib.removeSuffix "\n" (builtins.readFile ../../VERSION)}'
    substituteInPlace "$out/ui/index.html" --replace-fail '@appRevision@' ${pkgs.lib.escapeShellArg revision}
    cp ${./package.json} "$out/desktop/package.json"
    cp ${./main.cjs} "$out/desktop/main.cjs"
    cp ${./preload.cjs} "$out/desktop/preload.cjs"
    cp ${icons}/share/icons/hicolor/256x256/apps/ai-controller.png "$out/desktop/icon.png"
  '';
  launcher = pkgs.writeShellScriptBin "ai-controller" ''
    export AI_CONTROLLER_NOTIFY_SEND="${pkgs.libnotify}/bin/notify-send"
    export AI_CONTROLLER_GDBUS="${pkgs.glib}/bin/gdbus"
    exec ${pkgs.electron}/bin/electron ${assets}/desktop "$@"
  '';

  entry = pkgs.makeDesktopItem {
    name = "ai-controller";
    desktopName = "Controller";
    exec = "${launcher}/bin/ai-controller";
    icon = "ai-controller";
    startupWMClass = "ai-controller";
    categories = [ "Development" ];
  };
in pkgs.symlinkJoin {
  name = "ai-controller-desktop";
  meta.mainProgram = "ai-controller";
  paths = [ launcher entry icons ];
}
