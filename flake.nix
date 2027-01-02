{
  description = "Controller desktop client and Hetzner controller service";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      desktop = import ./clients/desktop {
        pkgs = nixpkgs.legacyPackages.${system};
        revision = self.rev or "";
      };
    in {
      nixosModules.default = import ./default.nix;
      packages.${system} = {
        default = desktop;
        ai-controller = desktop;
        mistral-vibe = nixpkgs.legacyPackages.${system}.callPackage ./vibe {};
      };
      apps.${system}.default = {
        type = "app";
        program = "${desktop}/bin/ai-controller";
        meta.description = "Start Controller";
      };
    };
}
