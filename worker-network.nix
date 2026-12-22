{ pkgs, ... }:
{
  networking = {
    useDHCP = false;
    useNetworkd = true;
    nameservers = [ "1.1.1.1" "9.9.9.9" ];
    nftables.enable = true;
    # A dummy rule is used only by the sandboxed build-time syntax check.
    nftables.checkRulesetRedirects."/var/lib/ai-controller.nft" =
      pkgs.writeText "check-controller-rule" "ip saddr 192.0.2.1 tcp dport { 22, 2222 } accept\n";
    nftables.tables.worker = {
      family = "inet";
      content = ''
        chain input {
          type filter hook input priority -10; policy drop;
          iifname "lo" accept
          ct state established,related accept
          udp sport 67 udp dport 68 accept
          include "/var/lib/ai-controller.nft"
        }
        chain output {
          type filter hook output priority -10; policy accept;
          oifname "lo" accept
          ct state established,related accept
          udp sport 68 udp dport 67 accept
          ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } drop
        }
      '';
    };
  };
  systemd.network.networks."10-public" = {
    matchConfig.Type = "ether";
    networkConfig = {
      DHCP = "ipv4";
      IPv6AcceptRA = false;
    };
  };
}
