{ ... }:
{
  networking = {
    useDHCP = false;
    useNetworkd = true;
    nameservers = [ "1.1.1.1" "9.9.9.9" "2606:4700:4700::1111" "2620:fe::fe" ];
    nftables.enable = true;
    # The installer writes the controller IP at boot. nft resolves includes
    # before libredirect can intercept them, so edit only the check copy.
    nftables.preCheckRuleset = ''
      sed -i 's|include "/var/lib/ai-controller[.]nft"|ip saddr 192.0.2.1 tcp dport { 22, 2222 } accept|' ruleset.conf
    '';
    nftables.tables.worker = {
      family = "inet";
      content = ''
        chain input {
          type filter hook input priority -10; policy drop;
          iifname "lo" accept
          ct state established,related accept
          udp sport 67 udp dport 68 accept
          icmpv6 type { nd-router-advert, nd-neighbor-solicit, nd-neighbor-advert, packet-too-big, time-exceeded, destination-unreachable } accept
          include "/var/lib/ai-controller.nft"
        }
        chain output {
          type filter hook output priority -10; policy accept;
          oifname "lo" accept
          ct state established,related accept
          udp sport 68 udp dport 67 accept
          icmpv6 type { nd-router-solicit, nd-neighbor-solicit, nd-neighbor-advert } accept
          ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } drop
          ip6 daddr { fc00::/7, fe80::/10 } drop
        }
      '';
    };
  };
  systemd.network.networks."10-public" = {
    matchConfig.Type = "ether";
    networkConfig = {
      DHCP = "ipv4";
      IPv6AcceptRA = false;
      LinkLocalAddressing = "ipv6";
    };
  };
}
