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
          projects.two.vm.configuration = { pkgs, ... }: {
            environment.systemPackages = [ pkgs.hello ];
          };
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
assert manifest.one.image == manifest.two.image;
assert manifest.one.image == toString artifacts.base;
assert manifest.one.installer == toString artifacts.installer;
assert manifest.one.targetSystem == toString artifacts.project-one;
assert manifest.two.targetSystem == toString artifacts.project-two;
assert manifest.one.targetSystem != manifest.two.targetSystem;
assert builtins.length inputs == 2;
assert builtins.elem artifacts.base.drvPath inputs;
assert builtins.elem artifacts.installer.drvPath inputs;
true
