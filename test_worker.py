import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import urllib.error

import worker


class IPv4Worker(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "worker.pub").write_text("ssh-ed25519 test")
        self.enterContext(patch.object(worker, "SSH_KEY", root / "worker"))
        self.enterContext(patch.object(worker, "registered_key", return_value=7))
        self.enterContext(patch.dict(worker._server_type_cache, {}, clear=True))
        self.cloud = self.enterContext(patch.object(worker, "cloud"))
        self.project = dict(id="demo", instance="abc", vm=42, ip="1.1.1.1")
        self.server = dict(id=42, public_net=dict(ipv4={"ip": "1.1.1.1"}, ipv6=None))
        self.cloud.return_value = dict(server=self.server)
        image, installer = root / "image", root / "installer"
        image.touch()
        installer.touch()
        spec = dict(image=str(image), installer=str(installer), location="fsn1",
                    controllerAddress="9.9.9.9")
        self.enterContext(patch.object(worker, "specs", {"demo": spec}))

    def firewall(self):
        return dict(id=17, name="ai-worker-9-9-9-9", rules=[
            dict(direction="in", protocol="tcp", port=port, source_ips=["9.9.9.9/32"])
            for port in ("22", "2222")])

    @patch("worker.socket.socket")
    def test_controller_route(self, socket):
        route = socket.return_value.__enter__.return_value
        route.getsockname.return_value = ("9.9.9.9", 10000)
        self.assertEqual(worker.controller_address({}), "9.9.9.9")
        route.getsockname.return_value = ("10.0.0.2", 10000)
        with self.assertRaises(ValueError):
            worker.controller_address({})
        self.assertEqual(worker.controller_address({"controllerAddress": "1.1.1.1"}), "1.1.1.1")

    def test_reuse_firewall(self):
        self.cloud.return_value = dict(firewalls=[self.firewall()])
        self.assertEqual(worker.worker_firewall("9.9.9.9"), 17)
        self.cloud.assert_called_once()

    def test_overly_broad_firewall(self):
        fw = self.firewall()
        fw["rules"][0]["source_ips"] = ["0.0.0.0/0"]
        self.cloud.return_value = dict(firewalls=[fw])
        with self.assertRaises(ValueError):
            worker.create(self.project)
        self.cloud.assert_called_once()

    def test_ipv4_creation(self):
        fw = self.firewall()
        self.cloud.side_effect = [dict(firewalls=[]), dict(firewall=fw), dict(server=self.server)]
        server = worker.create(self.project)
        self.assertEqual(self.cloud.call_args_list[1].args[2]["rules"], fw["rules"])
        payload = self.cloud.call_args.args[2]
        self.assertNotIn("networks", payload)
        self.assertEqual(payload["location"], "fsn1")
        self.assertEqual(payload["firewalls"], [dict(firewall=17)])
        self.assertEqual(payload["public_net"], dict(enable_ipv4=True, enable_ipv6=True))
        self.assertIn("abc", payload["user_data"])
        self.assertEqual(worker.address(self.project, server), "1.1.1.1")
        self.assertNotIn("ipv6", self.project)

    def test_dual_stack_ipv6_address_and_configure(self):
        srv = dict(
            self.server,
            public_net=dict(
                ipv4={"ip": "1.1.1.1"},
                ipv6={"ip": "2a01:4f9:c014:57f9::/64"},
            ),
        )
        self.assertEqual(worker.address(self.project, srv), "1.1.1.1")
        self.assertEqual(self.project["ipv6"], "2a01:4f9:c014:57f9::1/64")

        with patch("worker.subprocess.run", return_value=Mock(returncode=0)) as run:
            worker.ready(self.project)
        commands = [c.args[0][-1] for c in run.call_args_list]
        self.assertEqual(len(commands), 2)
        self.assertIn("Address=2a01:4f9:c014:57f9::1/64", commands[1])
        self.assertIn("Gateway=fe80::1", commands[1])
        self.assertIn("networkctl reload", commands[1])

    def test_fail_closed(self):
        for server in [
            dict(self.server, id=43),
            dict(self.server, public_net={"ipv4": {"ip": "192.0.2.1"}}),
            dict(self.server, public_net=dict(ipv6={"ip": "::1"})),
            dict(self.server, public_net=dict(ipv4={"ip": "1.1.1.1"}, ipv6={"ip": "fe80::1/64"})),
            dict(self.server, public_net=dict(ipv4={"ip": "1.1.1.1"}, ipv6={"ip": "fc00::/64"})),
        ]:
            with self.assertRaises(ValueError):
                worker.address(self.project, server)

    @patch("worker.time.sleep")
    def test_pending_network(self, sleep):
        server = dict(self.server, public_net=dict(ipv4=None))
        self.assertEqual(worker.address(self.project, server), "1.1.1.1")
        self.cloud.assert_called_once_with("GET", "/42")

    @patch("worker.subprocess.run", return_value=Mock(returncode=0))
    def test_install(self, run):
        seen = []
        with worker.track_progress(seen.append):
            worker.install(self.project)
        self.assertEqual(seen, ["bootstrap", "installer", "image"])
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn("-oHostKeyAlias=bootstrap-abc", commands[0])
        # Extracting a Nix-built archive must not change /root ownership.
        self.assertIn("--no-same-owner", commands[1][-1])
        self.assertIn("--no-overwrite-dir", commands[1][-1])
        self.assertIn("ai-launch test abc 9.9.9.9", commands[1][-1])
        self.assertIn("2222", commands[2])
        self.assertIn("ai_instance=abc", commands[2][-1])
        self.assertIn("dd of=/dev/sda", commands[3][-1])
        script = commands[3][-1]
        self.assertLess(script.index("mkdir -p /mnt"), script.index("mount /dev/sda1"))
        self.assertIn("reboot", commands[4][-1])
        self.cloud.assert_not_called()

    @patch("worker.time.sleep")
    @patch("worker.subprocess.run", return_value=Mock(returncode=1))
    def test_no_write_without_identity(self, run, sleep):
        with self.assertRaises(TimeoutError):
            worker.install(self.project)
        self.assertTrue(all("ai-instance" in c.args[0][-1] for c in run.call_args_list))

    @patch("worker.subprocess.run", return_value=Mock(returncode=0))
    def test_signed_system_before_restore(self, run):
        target = "/nix/store/" + "a" * 32 + "-nixos-system-test-26.05"
        worker.specs["demo"]["targetSystem"] = target
        seen = []
        with worker.track_progress(seen.append), patch("worker.worker_pipe") as pipe:
            worker.ready(self.project, lambda out: out.write(b"archive"))
        self.assertIn("tar xzf", pipe.call_args.args[1])
        self.assertEqual(seen, ["boot", "system", "unpack"])
        commands = [c.args[0][-1] for c in run.call_args_list]
        self.assertIn("nix-store --realise " + target, commands[1])
        self.assertIn("switch-to-configuration boot", commands[1])
        self.assertIn("/run/booted-system", commands[2])
        self.assertIn(target, commands[2])

    @patch("worker.subprocess.run", return_value=Mock(returncode=0))
    def test_invalid_cached_system(self, run):
        worker.specs["demo"]["targetSystem"] = "/tmp/untrusted"
        with self.assertRaises(ValueError):
            worker.ready(self.project)
        run.assert_not_called()

    @patch("worker.subprocess.run", return_value=Mock(returncode=0))
    def test_direct_cachix_install_without_image(self, run):
        target = "/nix/store/" + "b" * 32 + "-nixos-system-demo-26.05"
        worker.specs["demo"].pop("image")
        worker.specs["demo"]["targetSystem"] = target

        # Direct Cachix install partitions /dev/sda and installs targetSystem straight onto /mnt
        seen_install = []
        with worker.track_progress(seen_install.append):
            worker.install(self.project)
        self.assertEqual(seen_install, ["bootstrap", "installer", "system"])
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn("-oHostKeyAlias=bootstrap-abc", commands[0])
        self.assertIn("ai-launch test abc 9.9.9.9", commands[1][-1])
        self.assertIn("2222", commands[2])
        install_script = commands[3][-1]
        self.assertIn("parted -s /dev/sda", install_script)
        self.assertIn("mkfs.ext4 -F -L nixos -E nodiscard,lazy_itable_init=1,lazy_journal_init=1 /dev/sda1", install_script)
        self.assertIn("nix-store --store /mnt", install_script)
        self.assertIn(target, install_script)
        self.assertIn("nixos-install --root /mnt --system", install_script)
        self.assertIn("--no-root-passwd", install_script)
        self.assertIn("umount -R /mnt", install_script)
        self.assertIn("reboot", commands[4][-1])

        # Ready verifies the booted targetSystem directly without a second reboot, then unpacks backup
        run.reset_mock()
        seen_ready = []
        with worker.track_progress(seen_ready.append), patch("worker.worker_pipe") as pipe:
            worker.ready(self.project, lambda out: out.write(b"archive"))
        self.assertIn("tar xzf", pipe.call_args.args[1])
        self.assertEqual(seen_ready, ["boot", "unpack"])
        ready_cmds = [c.args[0][-1] for c in run.call_args_list]
        self.assertEqual(len(ready_cmds), 1)
        self.assertIn("/run/booted-system", ready_cmds[0])
        self.assertIn(target, ready_cmds[0])

    @patch("worker.subprocess.run", return_value=Mock(returncode=0))
    def test_direct_cachix_rejects_invalid_target_before_ssh(self, run):
        worker.specs["demo"].pop("image")
        worker.specs["demo"]["targetSystem"] = "/tmp/untrusted"
        with self.assertRaises(ValueError):
            worker.install(self.project)
        run.assert_not_called()

    @patch("worker.time.sleep")
    @patch("worker.subprocess.run", return_value=Mock(returncode=0))
    def test_snapshot_create_poweron_and_cleanup_old(self, run, sleep):
        target = "/nix/store/" + "c" * 32 + "-nixos-system-demo-26.05"
        worker.specs["demo"].pop("image")
        worker.specs["demo"]["targetSystem"] = target
        worker.specs["demo"]["snapshots"] = True

        self.cloud.side_effect = [
            {"server": {"status": "off"}},  # poll after systemctl poweroff
            {"image": {"id": 9002}, "action": {"id": 501}},  # create_image
            {"action": {"id": 501, "status": "success"}},  # wait create_image
            {"action": {"id": 502}},  # poweron
            {"action": {"id": 502, "status": "success"}},  # wait poweron
            {"images": [{"id": 9001}, {"id": 9002}]},  # list old project snapshots
            None,  # DELETE old snapshot 9001
        ]

        seen = []
        with worker.track_progress(seen.append):
            worker.install(self.project)
        self.assertEqual(seen, ["bootstrap", "installer", "system", "snapshot"])
        # Last SSH command is poweroff (not reboot)
        self.assertIn("poweroff", run.call_args_list[-1].args[0][-1])
        # Verify create_image payload labels
        create_call = self.cloud.call_args_list[1]
        self.assertEqual(create_call.args[0], "POST")
        self.assertEqual(create_call.args[1], "/42/actions/create_image")
        labels = create_call.args[2]["labels"]
        self.assertEqual(labels["ai-snapshot"], "1")
        self.assertEqual(labels["ai-project"], "demo")
        self.assertEqual(labels["ai-system"], "c" * 32)
        self.assertEqual(labels["ai-controller"], "9-9-9-9")
        # Old snapshot 9001 deleted, new 9002 kept
        del_call = self.cloud.call_args_list[-1]
        self.assertEqual(del_call.args, ("DELETE", "/9001"))
        self.assertEqual(del_call.kwargs.get("resource"), "images")

    def test_create_reuses_matching_snapshot(self):
        target = "/nix/store/" + "d" * 32 + "-nixos-system-demo-26.05"
        worker.specs["demo"].pop("image")
        worker.specs["demo"]["targetSystem"] = target
        worker.specs["demo"]["snapshots"] = True
        expected_labels = worker._snapshot_labels(worker.specs["demo"])

        fw = self.firewall()
        self.cloud.side_effect = [
            {"firewalls": [fw]},
            {
                "images": [
                    {
                        "id": 777,
                        "status": "available",
                        "created": "2026-12-23T09:00:00+00:00",
                        "labels": expected_labels,
                    }
                ]
            },
            {"server": self.server},
        ]
        worker.create(self.project)
        self.assertTrue(self.project.get("from_snapshot"))
        payload = self.cloud.call_args.args[2]
        self.assertEqual(payload["image"], 777)
        self.assertNotIn("user_data", payload)

    def test_snapshot_filters_by_disk_size_and_architecture(self):
        target = "/nix/store/" + "e" * 32 + "-nixos-system-demo-26.05"
        worker.specs["demo"].pop("image")
        worker.specs["demo"]["targetSystem"] = target
        worker.specs["demo"]["snapshots"] = True
        worker.specs["demo"]["serverType"] = "cx43"
        expected_labels = worker._snapshot_labels(worker.specs["demo"])

        images = [
            {
                "id": 801,
                "status": "available",
                "created": "2026-12-23T10:00:00+00:00",
                "disk_size": 40,
                "architecture": "arm",
                "labels": expected_labels,
            },
            {
                "id": 802,
                "status": "available",
                "created": "2026-12-23T09:00:00+00:00",
                "disk_size": 40,
                "architecture": "x86",
                "labels": expected_labels,
            },
        ]
        self.cloud.side_effect = [
            {"images": images},
            {"server_types": [{"name": "cx43", "disk": 160, "architecture": "x86"}]},
        ]
        self.assertEqual(worker.find_snapshot(worker.specs["demo"], "cx43"), 802)

    def test_server_type_fallback_on_unavailable_and_skips_oversized_snapshot(self):
        target = "/nix/store/" + "f" * 32 + "-nixos-system-demo-26.05"
        worker.specs["demo"].pop("image")
        worker.specs["demo"]["targetSystem"] = target
        worker.specs["demo"]["snapshots"] = True
        worker.specs["demo"]["serverType"] = "cx43"
        worker.specs["demo"]["fallbackServerTypes"] = ["cx23"]
        expected_labels = worker._snapshot_labels(worker.specs["demo"])

        fw = self.firewall()
        snap_160 = {
            "id": 999,
            "status": "available",
            "created": "2026-12-23T09:00:00+00:00",
            "disk_size": 160,
            "architecture": "x86",
            "labels": expected_labels,
        }
        unavail = worker.CloudError(412, "resource_unavailable", "error during placement")
        self.cloud.side_effect = [
            {"firewalls": [fw]},
            {"images": [snap_160]},
            {"server_types": [{"name": "cx43", "disk": 160, "architecture": "x86"}]},
            unavail,
            {"server_types": [{"name": "cx23", "disk": 40, "architecture": "x86"}]},
            {"server": self.server},
        ]
        server = worker.create(self.project)
        self.assertEqual(server["id"], 42)
        self.assertFalse(self.project.get("from_snapshot"))
        first_create = self.cloud.call_args_list[3].args[2]
        second_create = self.cloud.call_args_list[5].args[2]
        self.assertEqual(first_create["server_type"], "cx43")
        self.assertEqual(first_create["image"], 999)
        self.assertEqual(second_create["server_type"], "cx23")
        self.assertEqual(second_create["image"], "ubuntu-24.04")
        self.assertIn("user_data", second_create)

    def test_server_type_no_fallback_on_quota_error(self):
        worker.specs["demo"]["serverType"] = "cx43"
        worker.specs["demo"]["fallbackServerTypes"] = ["cx23"]
        fw = self.firewall()
        quota = worker.CloudError(403, "resource_limit_exceeded", "project limit exceeded")
        self.cloud.side_effect = [{"firewalls": [fw]}, quota]
        with self.assertRaises(worker.CloudError) as ctx:
            worker.create(self.project)
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "resource_limit_exceeded")
        self.assertEqual(self.cloud.call_count, 2)

    def test_server_type_all_fallbacks_unavailable_reports_tried_types(self):
        worker.specs["demo"]["serverType"] = "cx43"
        worker.specs["demo"]["fallbackServerTypes"] = ["cx23", "cpx42"]
        fw = self.firewall()
        unavail = worker.CloudError(412, "resource_unavailable", "error during placement")
        placement = worker.CloudError(422, "placement_error", "no host available")
        self.cloud.side_effect = [{"firewalls": [fw]}, unavail, placement, unavail]
        with self.assertRaises(worker.CloudError) as ctx:
            worker.create(self.project)
        self.assertEqual(ctx.exception.status, 412)
        self.assertEqual(ctx.exception.code, "resource_unavailable")
        self.assertIn("cx43, cx23, cpx42", str(ctx.exception))
        self.assertIn("fsn1", str(ctx.exception))


class CloudErrorParsing(unittest.TestCase):
    def test_cloud_wraps_hetzner_http_error(self):
        body = io.BytesIO(
            b'{"error":{"code":"resource_unavailable","message":"error during placement"}}'
        )
        err = urllib.error.HTTPError(
            "https://api.hetzner.cloud/v1/servers", 412, "Precondition Failed", {}, body
        )
        with patch.object(worker, "secret", return_value="tok"), patch.object(
            worker.urllib.request, "urlopen", side_effect=err
        ):
            with self.assertRaises(worker.CloudError) as ctx:
                worker.cloud("POST", "", {"name": "test"})
        self.assertEqual(ctx.exception.status, 412)
        self.assertEqual(ctx.exception.code, "resource_unavailable")
        self.assertEqual(
            str(ctx.exception),
            "Hetzner HTTP 412 (resource_unavailable): error during placement",
        )

    def test_cloud_wraps_non_json_http_error(self):
        err = urllib.error.HTTPError(
            "https://api.hetzner.cloud/v1/servers",
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b"upstream unavailable"),
        )
        with patch.object(worker, "secret", return_value="tok"), patch.object(
            worker.urllib.request, "urlopen", side_effect=err
        ):
            with self.assertRaises(worker.CloudError) as ctx:
                worker.cloud("POST", "", {"name": "test"})
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(ctx.exception.code, "")
        self.assertEqual(str(ctx.exception), "Hetzner HTTP 503: Service Unavailable")

    def test_backup_uses_fast_pigz_or_gzip_level_1_and_valid_tgz(self):
        import contextlib as _contextlib
        import subprocess as _subprocess
        import tarfile as _tarfile
        from unittest.mock import MagicMock as _MagicMock

        captured = []

        @_contextlib.contextmanager
        def fake_pipe(p, cmd, **pipes):
            captured.append(cmd)
            yield _MagicMock(stdout=io.BytesIO(b""))

        with patch.object(worker, "worker_pipe", side_effect=fake_pipe):
            with worker.backup(dict(id="demo", ip="1.2.3.4")):
                pass
        self.assertEqual(len(captured), 1)
        self.assertIn("pigz -1", captured[0])
        self.assertIn("gzip -1", captured[0])
        self.assertIn('tar -I "$COMPRESS"', captured[0])

        # Verify GNU tar -I 'gzip -1' produces a standard tarfile-readable gzip stream.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "workspace").mkdir()
            (root / "workspace" / "hello.txt").write_text("fast-compress")
            out = _subprocess.check_output(
                ["tar", "-I", "gzip -1", "-cf", "-", "workspace"],
                cwd=root,
            )
            with _tarfile.open(fileobj=io.BytesIO(out), mode="r|gz") as archive:
                names = [m.name for m in archive if m.isfile()]
            self.assertEqual(names, ["workspace/hello.txt"])
