{
  description = "AI project controller for Hetzner Cloud";
  outputs = { self }: {
    nixosModules.default = import ./default.nix;
  };
}
