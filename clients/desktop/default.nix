{ pkgs ? import <nixpkgs> {} }:
let
  assets = pkgs.runCommand "ai-controller-ui" {} ''
    mkdir -p "$out/desktop"
    cp -r ${../ui} "$out/ui"
    chmod u+w "$out/ui" "$out/ui/index.html"
    substituteInPlace "$out/ui/index.html" --replace-fail '@appVersion@' '${pkgs.lib.removeSuffix "\n" (builtins.readFile ../../VERSION)}'
    cp ${./main.cjs} "$out/desktop/main.cjs"
    cp ${./preload.cjs} "$out/desktop/preload.cjs"
  '';
  launcher = pkgs.writeShellScriptBin "ai-controller" ''
    export AI_CONTROLLER_NOTIFY_SEND="${pkgs.libnotify}/bin/notify-send"
    export AI_CONTROLLER_GDBUS="${pkgs.glib}/bin/gdbus"
    exec ${pkgs.electron}/bin/electron ${assets}/desktop/main.cjs "$@"
  '';

  entry = pkgs.makeDesktopItem {
    name = "ai-controller";
    desktopName = "AI Controller";
    exec = "${launcher}/bin/ai-controller";
    icon = "${./icon.svg}";
    categories = [ "Development" ];
  };
in pkgs.symlinkJoin {
  name = "ai-controller-desktop";
  meta.mainProgram = "ai-controller";
  paths = [ launcher entry ];
}
