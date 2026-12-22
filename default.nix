{ pkgs, lib, config, ... }:
let
  agy = pkgs.stdenv.mkDerivation {
    pname = "antigravity-cli";
    version = "1.6.1";
    src = pkgs.fetchurl {
      url = "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.1-5833254750781440/linux-x64/cli_linux_x64.tar.gz";
      hash = "sha512-MLn0a401dPayZOpFmdmO8CbjK0bgvLFgUiHY4nlpaK33q15fr+/ec3Gbyl/DzEgf3CcWBh0EY8dpYVM+PrzywA==";
    };
    nativeBuildInputs = [ pkgs.autoPatchelfHook ];
    sourceRoot = ".";
    installPhase = "install -Dm755 antigravity $out/bin/agy";
    meta.platforms = [ "x86_64-linux" ];
  };
  cfg = config.services.ai-controller;
  app = pkgs.runCommand "ai-controller" { } ''
    mkdir -p "$out"
    cp ${./agy_login.py} "$out/agy_login.py"
    cp ${./account.py} "$out/account.py"
    cp ${./push.py} "$out/push.py"
    cp ${./usage.py} "$out/usage.py"
    cp ${./VERSION} "$out/VERSION"
    cp ${./api.py} "$out/api.py"
    cp ${./worker.py} "$out/worker.py"
    cp ${./storage.py} "$out/storage.py"
    cp ${./secrets_store.py} "$out/secrets_store.py"
    cp ${./mcp_secrets.py} "$out/mcp_secrets.py"
  '';
in {
  options.services.ai-controller = {
    enable = lib.mkEnableOption "AI project controller";
    storageBox = lib.mkOption {
      type = lib.types.str;
      example = "u12345@u12345.your-storagebox.de";
      description = "Storage Box SSH destination (user@host).";
    };
    idleMinutes = lib.mkOption {
      type = lib.types.ints.positive;
      default = 30;
      description = "Minutes without a chat turn or workspace changes before backup and deletion.";
    };
    geminiKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Optional Gemini API key file for Antigravity projects.";
    };
    apiKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Optional OpenAI key file for metered API projects.";
    };
    storageKey = lib.mkOption {
      type = lib.types.str;
      default = "/var/secrets/storage-key";
      description = "Absolute path to the SSH private key on the server.";
    };
    projectSecretsDir = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Optional directory with read-only server secrets that can be granted to projects.";
    };
  };
  config.systemd.services.ai-controller = lib.mkIf cfg.enable {
    description = "AI project controller";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    path = [ pkgs.openssh pkgs.codex agy ];
    serviceConfig = {
      DynamicUser = true;
      StateDirectory = "ai-controller";
      StateDirectoryMode = "0700";
      WorkingDirectory = "/var/lib/ai-controller";
      UMask = "0077";
      LoadCredential = [
        "hcloud:/var/secrets/ai-hcloud"
        "storage-key:${cfg.storageKey}"
        "known-hosts:/var/secrets/ai-known-hosts"
      ] ++ lib.optional (cfg.apiKeyFile != null) "openai:${cfg.apiKeyFile}"
        ++ lib.optional (cfg.geminiKeyFile != null) "gemini:${cfg.geminiKeyFile}";
      ExecStart = "${pkgs.python3}/bin/python3 -B -u ${app}/api.py";
      Restart = "on-failure";
      PrivateTmp = true;
      ProtectHome = true;
      ProtectSystem = "strict";
      NoNewPrivileges = true;
    };
    environment = {
      IDLE_MINUTES = toString cfg.idleMinutes;
      STORAGE_BOX = cfg.storageBox;
      TMPDIR = "/var/lib/ai-controller";
    } // lib.optionalAttrs (cfg.projectSecretsDir != null) {
      PROJECT_SECRETS_DIRECTORY = cfg.projectSecretsDir;
    };
  };
}
