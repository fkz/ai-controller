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
  mistral_vibe = pkgs.callPackage ./vibe {};
  cfg = config.services.ai-controller;
  net = cfg.network;
  network = ./worker-network.nix;
  cache = cfg.worker.cachix;
  cached = cfg.worker.enable && cache != null;
  cacheUrl = if cache == null then null
    else if cache.url != null then cache.url
    else "https://${cache.name}.cachix.org";
  installer = import ./installer.nix {
    inherit pkgs network;
    cachix = if cached then cache // { url = cacheUrl; } else null;
  };
  cacheSettings = {
    extra-substituters = [ cacheUrl ];
    extra-trusted-public-keys = [ cache.publicKey ];
  };
  workerSystem = extra: import ./worker-image.nix {
    inherit pkgs agy mistral_vibe;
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
    cp ${./vibe_login.py} "$out/vibe_login.py"
    cp ${./convenience.py} "$out/convenience.py"
    cp ${./account.py} "$out/account.py"
    cp ${./push.py} "$out/push.py"
    cp ${./usage.py} "$out/usage.py"
    cp ${./VERSION} "$out/VERSION"
    cp ${./api.py} "$out/api.py"
    cp ${./worker.py} "$out/worker.py"
    mkdir "$out/vibe"
    cp ${./vibe/wheels.json} "$out/vibe/wheels.json"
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
  isSafeScriptPath = p:
    lib.hasPrefix "/" p
    && p != "/"
    && !(lib.hasInfix ".." p)
    && !(p == "/var/lib/ai-controller/.state" || lib.hasPrefix "/var/lib/ai-controller/.state/" p)
    && !(p == "/var/lib/private/ai-controller/.state" || lib.hasPrefix "/var/lib/private/ai-controller/.state/" p)
    && !(p == "/run/credentials" || lib.hasPrefix "/run/credentials/" p);
  journalSpoolDir = "/run/ai-controller-journal";
  journalCfg = cfg.journalScript;
  journalEnabled = cfg.enable && journalCfg.enable;
  journalHelperConfig = pkgs.writeText "ai-controller-journal-config.json" (builtins.toJSON {
    spoolDir = journalSpoolDir;
    journalctl = "${pkgs.systemd}/bin/journalctl";
    inherit (journalCfg) allowedUnits defaultLines maxLines maxOutputBytes timeout;
  });
  # Renderers share the closure builder, but never enter the runnable script registry.
  scriptManifest = rendering: specs: pkgs.runCommand (if rendering then "ai-widgets.json" else "ai-scripts.json") {
    nativeBuildInputs = [ pkgs.python3 ];
    passAsFile = [ "baseJson" ];
    baseJson = builtins.toJSON (lib.mapAttrs (name: entry:
      let
        spec = if rendering then {
          content = entry.render;
          target = "controller";
          network = false;
          sandbox = true;
          nixDaemon = false;
          packages = [];
        } else entry;
        scriptFile = pkgs.writeText "ai-script-${name}" spec.content;
        binPackages = if rendering then [] else cfg.scriptPackages ++ spec.packages;
        closure = pkgs.closureInfo {
          rootPaths = [
            scriptFile
            pkgs.bash
            pkgs.coreutils
          ] ++ lib.optional (!rendering) app
            ++ lib.optional spec.network pkgs.cacert
            ++ binPackages;
        };
      in {
        inherit (spec) content;
        pathDirs = lib.optionals (spec.target == "controller") (
          map (p: "${p}/bin") ([ pkgs.bash pkgs.coreutils ] ++ binPackages)
        );
        shell = lib.optionalString (spec.target == "controller") "${pkgs.bash}/bin/sh";
        envBin = lib.optionalString (spec.target == "controller") "${pkgs.coreutils}/bin/env";
        caBundle = lib.optionalString (spec.target == "controller" && spec.network)
          "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";
        closureFile = lib.optionalString (spec.target == "controller" && spec.sandbox && !spec.nixDaemon)
          "${closure}/store-paths";
      } // (if rendering then { inherit (entry) inputs title actions; } else {
        inherit (spec) description target secrets timeout sandbox network
          nixDaemon readPaths writePaths memoryMax cpuQuota tasksMax;
      })
    ) specs);
  } ''
    python3 - "$baseJsonPath" "$out" <<'PY'
    import json, pathlib, sys
    data = json.loads(pathlib.Path(sys.argv[1]).read_text("utf-8"))
    for spec in data.values():
        cf = spec.pop("closureFile", "")
        if cf:
            lines = [
                line.strip()
                for line in pathlib.Path(cf).read_text("utf-8").splitlines()
                if line.strip()
            ]
            spec["storePaths"] = sorted(set(lines))
        else:
            spec["storePaths"] = []
    pathlib.Path(sys.argv[2]).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    PY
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
      description = "Publicly readable binary cache (Cachix or custom HTTP cache via url) for signed worker systems.";
      type = with lib.types; nullOr (submodule {
        options.name = lib.mkOption { type = strMatching "[a-z0-9][a-z0-9-]*"; };
        options.url = lib.mkOption {
          type = nullOr (strMatching "https://[A-Za-z0-9._:/-]+");
          default = null;
          description = "Optional binary cache base URL. Defaults to https://<name>.cachix.org.";
        };
        options.publicKey = lib.mkOption { type = strMatching "[A-Za-z0-9._-]+:[A-Za-z0-9+/]{43}="; };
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
          description = lib.mkOption {
            type = str;
            default = "";
            description = "Optional description of this project (used e.g. for automatic chat routing).";
          };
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
          packages = lib.mkOption {
            type = listOf package;
            default = [];
            description = "Additional packages exposed in PATH and added to this script's sandbox closure (controller target).";
          };
          sandbox = lib.mkOption {
            type = bool;
            default = true;
            description = "Run controller script in an additive bubblewrap closure sandbox (empty root, only declared store closure and explicit opt-in paths).";
          };
          network = lib.mkOption {
            type = bool;
            default = true;
            description = "Allow network access inside the controller script sandbox. Set to false for offline execution (--unshare-net; ai-chat remains available over Unix socket).";
          };
          nixDaemon = lib.mkOption {
            type = bool;
            default = false;
            description = "Opt-in: expose /nix/store (read-only), /etc/nix, and /nix/var/nix/daemon-socket inside the sandbox for scripts invoking nix.";
          };
          readPaths = lib.mkOption {
            type = listOf str;
            default = [];
            description = "Opt-in: absolute host paths mounted read-only into the controller script sandbox.";
          };
          writePaths = lib.mkOption {
            type = listOf str;
            default = [];
            description = "Opt-in: absolute host paths mounted read-write into the controller script sandbox (controller .state and /run/credentials remain masked).";
          };
          memoryMax = lib.mkOption {
            type = nullOr (strMatching "[1-9][0-9]*([KMGT]i?)?");
            default = null;
            description = "Optional cgroups v2 memory limit per run (e.g. '256M', '1G', '512Mi').";
          };
          cpuQuota = lib.mkOption {
            type = nullOr (strMatching "[1-9][0-9]*%");
            default = null;
            description = "Optional cgroups v2 CPU quota per run (e.g. '50%', '200%').";
          };
          tasksMax = lib.mkOption {
            type = nullOr ints.positive;
            default = null;
            description = "Optional cgroups v2 process/thread limit (pids.max) per run.";
          };
        };
      });
    };
    scriptPackages = lib.mkOption {
      default = [];
      type = lib.types.listOf lib.types.package;
      description = "Additional packages exposed in PATH for controller-side scripts.";
    };
    journalScript = {
      enable = lib.mkEnableOption "file-based journalctl helper script for reading systemd unit logs without granting ai-controller direct journal access";
      name = lib.mkOption {
        type = lib.types.strMatching "[A-Za-z0-9][A-Za-z0-9._-]*";
        default = "journalctl";
        description = "Script name registered in services.ai-controller.scripts.";
      };
      allowedUnits = lib.mkOption {
        type = lib.types.nullOr (lib.types.listOf (lib.types.strMatching "[A-Za-z0-9@._:-]+"));
        default = null;
        example = [ "ai-controller" "nginx.service" ];
        description = "Optional allowlist of systemd unit names enforced by the helper service. Null allows any syntactically valid unit name.";
      };
      defaultLines = lib.mkOption {
        type = lib.types.ints.positive;
        default = 200;
        description = "Default number of journal lines returned when omitted.";
      };
      maxLines = lib.mkOption {
        type = lib.types.ints.positive;
        default = 1000;
        description = "Maximum number of journal lines allowed per request.";
      };
      maxOutputBytes = lib.mkOption {
        type = lib.types.ints.positive;
        default = 524288;
        description = "Maximum output size in bytes returned by the helper service.";
      };
      timeout = lib.mkOption {
        type = lib.types.ints.positive;
        default = 30;
        description = "Timeout in seconds for journalctl script requests.";
      };
    };
    widgets = lib.mkOption {
      default = {};
      description = "Named views over the latest JSON data from one or more controller scripts.";
      type = with lib.types; attrsOf (submodule ({ name, ... }: {
        options = {
          title = lib.mkOption { type = str; default = name; };
          inputs = lib.mkOption {
            type = attrsOf str;
            description = "Input aliases mapped to controller script names.";
          };
          actions = lib.mkOption {
            default = {};
            description = "Manual run buttons keyed by input alias, using existing project script permissions.";
            type = attrsOf (submodule {
              options = {
                label = lib.mkOption { type = str; };
                confirmation = lib.mkOption { type = str; };
                projectless = lib.mkOption {
                  type = bool;
                  default = false;
                  description = "Explicitly allow this action to run without a project or project script grant.";
                };
              };
            });
          };
          render = lib.mkOption {
            type = lines;
            description = "Offline renderer. Reads a JSON object from stdin and writes a static HTML fragment to stdout.";
          };
        };
      }));
    };
    cronJobs = lib.mkOption {
      default = {};
      description = "Declarative recurring cron jobs executing controller-managed scripts. Scripts can optionally trigger AI chats via the built-in ai-chat CLI.";
      type = with lib.types; attrsOf (submodule {
        options = {
          description = lib.mkOption { type = str; default = ""; };
          watchPaths = lib.mkOption {
            type = listOf str;
            default = [];
            description = "Only run at scheduled times when these paths changed since the last success or after controller restart. Manual runs are unaffected.";
          };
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
    mistralKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Optional Mistral API key file for Mistral Vibe projects.";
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
  } ++ lib.optional (cfg.enable && cfg.widgets != {}) {
    assertion = lib.all (view: view.inputs != {}
      && lib.all (alias: lib.hasAttr alias view.inputs) (lib.attrNames view.actions)
      && lib.all
      (name: (cfg.scripts.${name}.target or null) == "controller") (lib.attrValues view.inputs)
    ) (lib.attrValues cfg.widgets);
    message = "Each widget needs existing controller scripts as inputs and actions must refer to input aliases.";
  } ++ lib.optional (cfg.enable && cfg.cronJobs != {}) {
    assertion = lib.all (job:
      lib.hasAttr job.script cfg.scripts && lib.all isSafeScriptPath job.watchPaths
    ) (lib.attrValues cfg.cronJobs);
    message = "Each ai-controller.cronJobs entry needs an existing script and safe absolute watchPaths.";
  } ++ lib.optional (cfg.enable && cfg.scripts != {}) {
    assertion = lib.all (spec:
      lib.all isSafeScriptPath (spec.readPaths ++ spec.writePaths)
    ) (lib.attrValues cfg.scripts);
    message = "services.ai-controller.scripts.<name>.readPaths/writePaths must be absolute paths without '..', '/', '.state', or '/run/credentials'.";
  } ++ lib.optional journalEnabled {
    assertion = journalCfg.defaultLines <= journalCfg.maxLines;
    message = "services.ai-controller.journalScript.defaultLines must not exceed maxLines.";
  } ++ lib.optional (journalEnabled && journalCfg.allowedUnits != null) {
    assertion = lib.all (u: !(lib.hasPrefix "-" u) && !(lib.hasPrefix "." u) && !(lib.hasInfix ".." u)) journalCfg.allowedUnits;
    message = "services.ai-controller.journalScript.allowedUnits entries must be valid systemd unit names without leading '-', '.', or '..'.";
  };
  config.services.ai-controller.scripts = lib.mkIf journalEnabled {
    ${journalCfg.name} = {
      description =
        "Read systemd journal logs via isolated file-IPC helper (args: <unit> [lines] [--since <ts>] [--until <ts>] [--priority <level>])."
        + lib.optionalString (journalCfg.allowedUnits != null)
          " Allowed units: ${lib.concatStringsSep ", " journalCfg.allowedUnits}.";
      target = "controller";
      sandbox = true;
      network = false;
      timeout = journalCfg.timeout;
      writePaths = [ journalSpoolDir ];
      content = ''
        exec ${pkgs.python3}/bin/python3 -B ${./journal_ipc.py} client \
          --spool-dir ${journalSpoolDir} \
          --default-lines ${toString journalCfg.defaultLines} \
          --max-lines ${toString journalCfg.maxLines} \
          --max-output-bytes ${toString journalCfg.maxOutputBytes} \
          --timeout ${toString journalCfg.timeout} \
          -- "$@"
      '';
    };
  };
  config.users.groups = lib.mkIf journalEnabled {
    ai-controller-journal = {};
  };
  config.users.users = lib.mkIf journalEnabled {
    ai-controller-journal = {
      isSystemUser = true;
      group = "ai-controller-journal";
      extraGroups = [ "systemd-journal" ];
      description = "Controller journalctl file-IPC helper";
    };
  };
  config.systemd.tmpfiles.rules = lib.mkIf journalEnabled [
    "d ${journalSpoolDir} 0770 root ai-controller-journal -"
  ];
  config.systemd.paths.ai-controller-journal = lib.mkIf journalEnabled {
    description = "Watch for Controller journalctl requests";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-tmpfiles-setup.service" ];
    pathConfig = {
      PathExistsGlob = "${journalSpoolDir}/*.req";
      Unit = "ai-controller-journal.service";
      TriggerLimitIntervalSec = "10s";
      TriggerLimitBurst = 100;
    };
  };
  config.systemd.services.ai-controller-journal = lib.mkIf journalEnabled {
    description = "Controller journalctl file-IPC helper";
    after = [ "systemd-tmpfiles-setup.service" ];
    unitConfig = {
      StartLimitIntervalSec = 10;
      StartLimitBurst = 100;
    };
    serviceConfig = {
      Type = "oneshot";
      User = "ai-controller-journal";
      Group = "ai-controller-journal";
      SupplementaryGroups = [ "systemd-journal" ];
      UMask = "0027";
      ExecStart = "${pkgs.python3}/bin/python3 -B ${./journal_ipc.py} helper --config ${journalHelperConfig}";
      ReadWritePaths = [ journalSpoolDir ];
      PrivateTmp = true;
      PrivateDevices = true;
      PrivateNetwork = true;
      ProtectHome = true;
      ProtectSystem = "strict";
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      SystemCallArchitectures = "native";
    };
  };
  config.systemd.services.ai-controller = lib.mkIf cfg.enable {
    description = "AI project controller";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ] ++ lib.optional journalCfg.enable "systemd-tmpfiles-setup.service";
    path = [ pkgs.openssh pkgs.codex agy mistral_vibe pkgs.bubblewrap ] ++ cfg.scriptPackages;
    serviceConfig = {
      DynamicUser = true;
      StateDirectory = "ai-controller";
      StateDirectoryMode = "0700";
      WorkingDirectory = "/var/lib/ai-controller";
      UMask = "0077";
      Delegate = "cpu memory pids";
      DelegateSubgroup = "controller";
      SupplementaryGroups = lib.mkIf journalCfg.enable [ "ai-controller-journal" ];
      ReadWritePaths = lib.mkIf journalCfg.enable [ journalSpoolDir ];
      LoadCredential = [
        "hcloud:/var/secrets/ai-hcloud"
        "storage-key:${cfg.storageKey}"
        "known-hosts:/var/secrets/ai-known-hosts"
      ] ++ lib.optional (cfg.apiKeyFile != null) "openai:${cfg.apiKeyFile}"
        ++ lib.optional (cfg.geminiKeyFile != null) "gemini:${cfg.geminiKeyFile}"
        ++ lib.optional (cfg.mistralKeyFile != null) "mistral:${cfg.mistralKeyFile}";
      ExecStart = "${pkgs.python3.withPackages (ps: [ ps.paramiko ps.cryptography ])}/bin/python3 -B -u ${app}/api.py";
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
      AI_BWRAP = "${pkgs.bubblewrap}/bin/bwrap";
      AI_CGROUP_ENFORCE = "1";
    } // lib.optionalAttrs (cfg.projectSecretsDir != null) {
      PROJECT_SECRETS_DIRECTORY = cfg.projectSecretsDir;
    } // lib.optionalAttrs (cfg.scripts != {}) {
      AI_SCRIPTS = toString (scriptManifest false cfg.scripts);
    } // lib.optionalAttrs (cfg.widgets != {}) {
      AI_WIDGETS = toString (scriptManifest true cfg.widgets);
    } // lib.optionalAttrs (cfg.cronJobs != {}) {
      AI_CRON_JOBS = toString (pkgs.writeText "cron-jobs.json" (builtins.toJSON cfg.cronJobs));
    };
  };
}
