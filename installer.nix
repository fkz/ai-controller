{ pkgs, network, cachix ? null }:
let
  installer = import (pkgs.path + "/nixos/lib/eval-config.nix") {
    system = "x86_64-linux";
    modules = [
      network
      ({ modulesPath, pkgs, lib, ... }: {
        imports = [
          (modulesPath + "/profiles/qemu-guest.nix")
          (modulesPath + "/installer/netboot/netboot.nix")
        ];
        system.stateVersion = "26.05";
        documentation.enable = false;
        hardware.enableRedistributableFirmware = false;
        environment.systemPackages = [ pkgs.parted pkgs.util-linux pkgs.gzip ]
          ++ lib.optionals (cachix != null) [ pkgs.e2fsprogs pkgs.nixos-install-tools ];
        nix.settings = lib.mkIf (cachix != null) {
          extra-substituters = [ (if cachix ? url && cachix.url != null then cachix.url else "https://${cachix.name}.cachix.org") ];
          extra-trusted-public-keys = [ cachix.publicKey ];
        };
        services.openssh = {
          enable = true;
          ports = [ 2222 ];
          settings = {
            PasswordAuthentication = false;
            KbdInteractiveAuthentication = false;
            PermitRootLogin = "prohibit-password";
          };
        };
        system.activationScripts.installerKey = ''
          mkdir -p /root/.ssh /var/lib
          for arg in $(cat /proc/cmdline); do
            case "$arg" in
              ai_controller=*)
                echo "ip saddr ''${arg#ai_controller=} tcp dport { 22, 2222 } accept" > /var/lib/ai-controller.nft ;;
              ai_key=*) echo "ssh-ed25519 ''${arg#ai_key=}" > /root/.ssh/authorized_keys ;;
            esac
          done
        '';
      })
    ];
  };
  inherit (installer.config) system boot;
  kexec = pkgs.kexec-tools;
  closure = pkgs.closureInfo { rootPaths = [ kexec ]; };
  launch = pkgs.writeShellScript "launch" ''
    set -eu
    ${kexec}/bin/kexec --load /root/ai-kernel --initrd=/root/ai-initrd \
      --command-line "init=${system.build.toplevel}/init ${toString boot.kernelParams} ai_key=$1 ai_instance=$2 ai_controller=$3"
    sync
    exec ${kexec}/bin/kexec -e
  '';
in pkgs.runCommand "worker-installer.tar" {} ''
  mkdir root
  cp ${system.build.kernel}/${system.boot.loader.kernelFile} root/ai-kernel
  cp ${system.build.netbootRamdisk}/initrd root/ai-initrd
  cp ${launch} root/ai-launch
  tar --owner=0 --group=0 -cf "$out" root/ai-* -T ${closure}/store-paths
''
