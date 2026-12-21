{ pkgs, lib, config, ... }:
let
  cfg = config.services.ai-controller;
  app = pkgs.runCommand "ai-controller" { } ''
    mkdir -p "$out"
    cp ${./api.py} "$out/api.py"
    cp ${./worker.py} "$out/worker.py"
    cp ${./storage.py} "$out/storage.py"
  '';
in {
  options.services.ai-controller = {
    enable = lib.mkEnableOption "AI project controller";
    storageBox = lib.mkOption {
      type = lib.types.str;
      example = "u12345@u12345.your-storagebox.de";
      description = "Storage Box SSH destination (user@host).";
    };
    storageKey = lib.mkOption {
      type = lib.types.str;
      default = "/var/secrets/storage-key";
      description = "Absolute path to the SSH private key on the server.";
    };
  };
  config.systemd.services.ai-controller = lib.mkIf cfg.enable {
    description = "AI project controller";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    path = [ pkgs.openssh ];
    serviceConfig = {
      DynamicUser = true;
      StateDirectory = "ai-controller";
      StateDirectoryMode = "0700";
      WorkingDirectory = "/var/lib/ai-controller";
      UMask = "0077";
      LoadCredential = [
        "hcloud:/var/secrets/ai-hcloud"
        "openai:/var/secrets/ai-openai"
        "storage-key:${cfg.storageKey}"
        "known-hosts:/var/secrets/ai-known-hosts"
      ];
      ExecStart = "${pkgs.python3}/bin/python3 -B -u ${app}/api.py";
      Restart = "on-failure";
      PrivateTmp = true;
      ProtectHome = true;
      ProtectSystem = "strict";
      NoNewPrivileges = true;
    };
    environment.STORAGE_BOX = cfg.storageBox;
    environment.TMPDIR = "/var/lib/ai-controller";
  };
}
