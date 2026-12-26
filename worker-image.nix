{ pkgs, agy, mistral_vibe, modules }:
let
  cli = pkgs.importNpmLock.buildNodeModules {
    npmRoot = ./worker-cli;
    nodejs = pkgs.nodejs_22;
    derivationArgs.postInstall = ''
      mkdir -p "$out/bin"
      for name in codex codex-acp; do
        ln -s "$out/node_modules/.bin/$name" "$out/bin/$name"
        "$out/bin/$name" --version
      done
    '';
  };
  system = import (pkgs.path + "/nixos/lib/eval-config.nix") {
    system = "x86_64-linux";
    modules = [
      ({ modulesPath, pkgs, ... }: {
        imports = [ (modulesPath + "/profiles/qemu-guest.nix") ];
        boot.loader.grub.device = "/dev/sda";
        boot.growPartition = true;
        fileSystems."/" = {
          device = "/dev/disk/by-label/nixos";
          fsType = "ext4";
          autoResize = true;
        };
        services.openssh = {
          enable = true;
          settings = {
            PasswordAuthentication = false;
            KbdInteractiveAuthentication = false;
            PermitRootLogin = "prohibit-password";
          };
        };
        users.users.runner.isNormalUser = true;
        environment.systemPackages = with pkgs; [
          git python3 util-linux procps gnutar gzip nodejs_22 cli agy
        ] ++ [ mistral_vibe (pkgs.runCommand "vibe-cli" {} ''
          mkdir -p "$out/bin"
          ln -s ${pkgs.mistral-vibe}/bin/vibe "$out/bin/vibe"
        '') ];
        systemd.tmpfiles.rules = [
          "d /home/runner/workspace 0750 runner users -"
          "d /home/runner/.codex 0700 runner users -"
          "d /home/runner/.vibe 0700 runner users -"
          "d /usr/local/bin 0755 root root -"
          "L+ /usr/local/bin/agy - - - - /run/current-system/sw/bin/agy"
          "L+ /usr/local/bin/codex-acp - - - - /run/current-system/sw/bin/codex-acp"
          "L+ /usr/local/bin/vibe - - - - /run/current-system/sw/bin/vibe"
          "L+ /usr/local/bin/vibe-acp - - - - /run/current-system/sw/bin/vibe-acp"
          "f /var/lib/ai-ready 0644 root root -"
        ];
        system.stateVersion = "26.05";
      })
    ] ++ modules;
  };
  disk = import (pkgs.path + "/nixos/lib/make-disk-image.nix") {
    inherit pkgs;
    inherit (system) config;
    inherit (pkgs) lib;
    format = "raw";
    baseName = "worker";
    partitionTableType = "legacy";
    diskSize = "auto";
  };
in {
  inherit (system.config.system.build) toplevel;
  image = pkgs.runCommand "worker.img.gz" {} ''
    gzip -1n < ${disk}/worker.img > "$out"
  '';
}
