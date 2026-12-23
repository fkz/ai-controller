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
  net = cfg.network;
  network = ./worker-network.nix;
  cache = cfg.worker.cachix;
  cached = cfg.worker.enable && cache != null;
  installer = import ./installer.nix {
    inherit pkgs network;
    cachix = if cached then cache else null;
  };
  cacheSettings = {
    extra-substituters = [ "https://${cache.name}.cachix.org" ];
    extra-trusted-public-keys = [ cache.publicKey ];
  };
  workerSystem = extra: import ./worker-image.nix {
    inherit pkgs agy;
    modules = [ network cfg.worker.configuration ]
      ++ lib.optional cached { nix.settings = cacheSettings; }
      ++ extra;
  };
  systems = lib.mapAttrs (_: project: workerSystem [ project.vm.configuration ]) cfg.projects;
  projectConfig = lib.mapAttrs (id: project:
    removeAttrs project [ "vm" ] // lib.optionalAttrs cfg.worker.enable {
      inherit (net) controllerAddress;
      installer = toString installer;
    } // lib.optionalAttrs (cfg.worker.enable && !cached) {
      image = toString systems.${id}.image;
    } // lib.optionalAttrs cached {
      # Only the worker should realise the project closure.
      targetSystem = builtins.unsafeDiscardStringContext (toString systems.${id}.toplevel);
      snapshots = cfg.worker.snapshots;
    }
  ) cfg.projects;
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
    cp ${./scripts_store.py} "$out/scripts_store.py"
    cp ${./cron_store.py} "$out/cron_store.py"
    cp ${./ai_chat_cli.py} "$out/ai_chat_cli.py"
    cp ${./mcp_secrets.py} "$out/mcp_secrets.py"
    mkdir -p "$out/bin"
    {
      printf '#!%s -B\n' "${pkgs.python3}/bin/python3"
      cat ${./ai_chat_cli.py}
    } > "$out/bin/ai-chat"
    chmod 755 "$out/bin/ai-chat"
  '';
in {
  options.services.ai-controller = {
    enable = lib.mkEnableOption "AI project controller";
    worker.enable = lib.mkEnableOption "IPv4 NixOS workers installed directly via SSH";
    network.controllerAddress = lib.mkOption {
      type = lib.types.nullOr (lib.types.strMatching "[0-9.]+");
      default = null;
      description = "Override automatic detection of the public SSH source IPv4.";
    };
    worker.cachix = lib.mkOption {
      default = null;
      description = "Publicly readable Cachix cache for signed worker systems.";
      type = with lib.types; nullOr (submodule {
        options.name = lib.mkOption { type = strMatching "[a-z0-9][a-z0-9-]*"; };
        options.publicKey = lib.mkOption { type = strMatching "[A-Za-z0-9.-]+:[A-Za-z0-9+/]{43}="; };
      });
    };
    worker.snapshots = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Cache installed NixOS worker systems as Hetzner snapshots in Cachix mode for fast VM startups (~20-30s). Obsolete snapshots are deleted automatically.";
    };
    worker.configuration = lib.mkOption {
      type = lib.types.deferredModule;
      default = {};
      description = "Common NixOS module for worker images.";
    };
    projects = lib.mkOption {
      default = null;
      description = "Projects keyed by permanent ID. Null enables API project creation.";
      type = with lib.types; nullOr (attrsOf (submodule ({ name, ... }: {
        options = {
          vm.configuration = lib.mkOption {
            type = lib.types.deferredModule;
            default = {};
            description = "Additional NixOS module for this worker.";
          };
          name = lib.mkOption { type = str; default = name; };
          newChat = lib.mkOption { type = enum [ "worktree" "empty" ]; default = "worktree"; };
          serverType = lib.mkOption { type = str; default = "cx23"; };
          fallbackServerTypes = lib.mkOption {
            type = listOf str;
            default = [];
            description = "Fallback Hetzner server types tried in order if serverType is unavailable in the chosen location.";
          };
          location = lib.mkOption { type = str; default = "hel1"; };
          packages = lib.mkOption {
            type = listOf (strMatching "[a-z0-9][a-z0-9+.-]*");
            default = [];
          };
          repositories = lib.mkOption {
            default = {};
            type = attrsOf (submodule {
              options = {
                url = lib.mkOption { type = strMatching "https://.+"; };
                branch = lib.mkOption { type = nullOr str; default = null; };
              };
            });
          };
          scripts = lib.mkOption {
            default = {};
            description = "Enabled controller scripts for this project, keyed by script name.";
            type = attrsOf (submodule {
              options = {
                autoApprove = lib.mkOption { type = bool; default = false; };
              };
            });
          };
        };
      })));
    };
    scripts = lib.mkOption {
      default = {};
      description = "Read-only controller-managed scripts keyed by name. Bound secrets are injected isolated from the worker agent.";
      type = with lib.types; attrsOf (submodule {
        options = {
          description = lib.mkOption { type = str; default = ""; };
          target = lib.mkOption { type = enum [ "controller" "worker" ]; default = "controller"; };
          content = lib.mkOption { type = lines; };
          secrets = lib.mkOption { type = listOf str; default = []; };
          timeout = lib.mkOption { type = ints.positive; default = 300; };
        };
      });
    };
    scriptPackages = lib.mkOption {
      default = [];
      type = lib.types.listOf lib.types.package;
      description = "Additional packages exposed in PATH for controller-side scripts.";
    };
    cronJobs = lib.mkOption {
      default = {};
      description = "Declarative recurring cron jobs executing controller-managed scripts. Scripts can optionally trigger AI chats via the built-in ai-chat CLI.";
      type = with lib.types; attrsOf (submodule {
        options = {
          description = lib.mkOption { type = str; default = ""; };
          schedule = lib.mkOption {
            type = str;
            description = "Standard 5-field cron expression (e.g. '*/15 * * * *') or shorthand (@hourly, @daily, @weekly, @monthly).";
          };
          script = lib.mkOption {
            type = str;
            description = "Name of a script defined in services.ai-controller.scripts.";
          };
          project = lib.mkOption {
            type = nullOr str;
            default = null;
            description = "Optional default project ID passed via AI_PROJECT_ID (required for worker-target scripts).";
          };
          chat = lib.mkOption {
            type = str;
            default = "main";
            description = "Default chat ID context (e.g. main).";
          };
          args = lib.mkOption {
            type = listOf str;
            default = [];
            description = "Optional positional arguments passed to the script.";
          };
          enabled = lib.mkOption {
            type = bool;
            default = true;
            description = "Default enabled state (can be paused/resumed at runtime in the UI).";
          };
          timezone = lib.mkOption {
            type = nullOr str;
            default = null;
            description = "Optional IANA timezone name (e.g. Europe/Berlin); defaults to controller local time.";
          };
          startVm = lib.mkOption {
            type = bool;
            default = false;
            description = "For worker-target scripts: whether to boot the project VM automatically if stopped.";
          };
          overlap = lib.mkOption {
            type = enum [ "skip" "allow" ];
            default = "skip";
            description = "Skip scheduled run if a previous execution of this cron job is still active.";
          };
        };
      });
    };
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
  config.nix.settings = lib.mkIf (cfg.enable && cached) cacheSettings;
  config.system.build.aiWorkerManifest = lib.mkIf (cfg.projects != null)
    (pkgs.writeText "projects.json" (builtins.toJSON projectConfig));
  config.system.build.aiWorkerArtifacts = lib.mkIf cached (pkgs.linkFarm "ai-worker-artifacts" (
    [
      { name = "installer"; path = installer; }
    ] ++ lib.mapAttrsToList (id: system: {
      name = "project-${id}";
      path = system.toplevel;
    }) systems
  ));
  config.assertions = lib.optional (cfg.enable && cfg.worker.enable) {
    assertion = cfg.projects != null && lib.all (p: p.packages == []) (lib.attrValues cfg.projects);
    message = "NixOS workers require projects and use environment.systemPackages instead of Ubuntu packages.";
  } ++ lib.optional (cfg.enable && cfg.cronJobs != {}) {
    assertion = lib.all (job: lib.hasAttr job.script cfg.scripts) (lib.attrValues cfg.cronJobs);
    message = "Every services.ai-controller.cronJobs entry must reference an existing script in services.ai-controller.scripts.";
  };
  config.systemd.services.ai-controller = lib.mkIf cfg.enable {
    description = "AI project controller";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    path = [ pkgs.openssh pkgs.codex agy ] ++ cfg.scriptPackages;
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
      AI_PROJECTS = lib.mkIf (cfg.projects != null) (toString config.system.build.aiWorkerManifest);
      IDLE_MINUTES = toString cfg.idleMinutes;
      STORAGE_BOX = cfg.storageBox;
      TMPDIR = "/var/lib/ai-controller";
    } // lib.optionalAttrs (cfg.projectSecretsDir != null) {
      PROJECT_SECRETS_DIRECTORY = cfg.projectSecretsDir;
    } // lib.optionalAttrs (cfg.scripts != {}) {
      AI_SCRIPTS = toString (pkgs.writeText "scripts.json" (builtins.toJSON cfg.scripts));
    } // lib.optionalAttrs (cfg.cronJobs != {}) {
      AI_CRON_JOBS = toString (pkgs.writeText "cron-jobs.json" (builtins.toJSON cfg.cronJobs));
    };
  };
}
