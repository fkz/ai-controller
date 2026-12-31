# nix-instantiate --eval --strict test-worker-cache.nix --arg nixpkgs /path/to/nixpkgs
{ nixpkgs ? <nixpkgs> }:
let
  system = import (nixpkgs + "/nixos/lib/eval-config.nix") {
    system = "x86_64-linux";
    modules = [
      ./default.nix
      {
        system.stateVersion = "26.05";
        services.ai-controller = {
          worker.enable = true;
          worker.cachix = {
            name = "test";
            publicKey = "test.cachix.org-1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
          };
          projects.one = {};
          projects.two = {
            serverType = "cx43";
            fallbackServerTypes = [ "cx23" ];
            vm.configuration = { pkgs, ... }: {
              environment.systemPackages = [ pkgs.hello ];
            };
          };
        };
      }
    ];
  };
  customSystem = import (nixpkgs + "/nixos/lib/eval-config.nix") {
    system = "x86_64-linux";
    modules = [
      ./default.nix
      {
        system.stateVersion = "26.05";
        services.ai-controller = {
          enable = true;
          worker.enable = true;
          worker.cachix = {
            name = "fkz-server";
            url = "https://gradient.example.com/cache/fkz-server";
            publicKey = "gradient.example.com-fkz-server:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
          };
          projects.one = {};
        };
      }
    ];
  };
  inherit (system.config.system.build) aiWorkerArtifacts aiWorkerManifest;
  artifacts = aiWorkerArtifacts.entries;
  manifest = builtins.fromJSON (builtins.unsafeDiscardStringContext aiWorkerManifest.text);
  inputs = builtins.attrNames (builtins.getContext aiWorkerManifest.text);
in
assert manifest.one.location == "hel1";
assert manifest.one.fallbackServerTypes == [];
assert manifest.two.serverType == "cx43";
assert manifest.two.fallbackServerTypes == [ "cx23" ];
assert !(builtins.hasAttr "image" manifest.one);
assert !(builtins.hasAttr "image" manifest.two);
assert !(builtins.hasAttr "base" artifacts);
assert manifest.one.installer == toString artifacts.installer;
assert manifest.one.targetSystem == toString artifacts.project-one;
assert manifest.two.targetSystem == toString artifacts.project-two;
assert manifest.one.snapshots == true;
assert manifest.two.snapshots == true;
assert manifest.one.targetSystem != manifest.two.targetSystem;
assert builtins.length inputs == 1;
assert builtins.elem artifacts.installer.drvPath inputs;
assert customSystem.config.nix.settings.extra-substituters == [ "https://gradient.example.com/cache/fkz-server" ];
assert customSystem.config.nix.settings.extra-trusted-public-keys == [ "gradient.example.com-fkz-server:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=" ];
true
