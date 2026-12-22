{ pkgs, network }:
let
  installer = import (pkgs.path + "/nixos/lib/eval-config.nix") {
    system = "x86_64-linux";
    modules = [
      network
      ({ modulesPath, pkgs, ... }: {
        imports = [
          (modulesPath + "/profiles/qemu-guest.nix")
          (modulesPath + "/installer/netboot/netboot.nix")
        ];
        system.stateVersion = "26.05";
        environment.systemPackages = [ pkgs.parted pkgs.util-linux pkgs.gzip ];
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
          mkdir -p /root/.ssh
          for arg in $(cat /proc/cmdline); do
            case "$arg" in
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
      --command-line "init=${system.build.toplevel}/init ${toString boot.kernelParams} ai_key=$1 ai_instance=$2"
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
