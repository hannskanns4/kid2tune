import sys
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import system_update_manager


class AptSimulationTests(unittest.TestCase):
    def test_parse_apt_simulation_updates_and_held_packages(self):
        output = """The following packages will be upgraded:
  base-files curl lyrionmusicserver
The following packages have been kept back:
  linux-image-rpi-v8
Inst base-files [12.4] (12.6 Debian:stable [arm64])
Inst curl [8.4.0] (8.5.0 Debian:stable [arm64])
Inst lyrionmusicserver [9.0.0-1] (9.1.0-1 local-deb [all])
"""

        result = system_update_manager.parse_apt_simulation(output)

        self.assertEqual(result["updates"], [
            {"name": "base-files", "current": "12.4", "available": "12.6"},
            {"name": "curl", "current": "8.4.0", "available": "8.5.0"},
            {
                "name": "lyrionmusicserver",
                "current": "9.0.0-1",
                "available": "9.1.0-1",
            },
        ])
        self.assertEqual(result["held_back"], ["linux-image-rpi-v8"])

    @patch.object(system_update_manager, "_require_root")
    @patch.object(system_update_manager, "_require_healthy_dpkg")
    @patch.object(system_update_manager, "_run")
    def test_apt_preview_keeps_lms_package_separate(self, run, _audit, _root):
        run.side_effect = [
            CompletedProcess([], 0, "updated", ""),
            CompletedProcess([], 0, (
                "Inst curl [8.4.0] (8.5.0 Debian:stable)\n"
                "Inst lyrionmusicserver [9.0.0-1] (9.1.0-1 local)\n"
            ), ""),
        ]

        result = system_update_manager._apt_simulation()

        self.assertEqual([item["name"] for item in result["updates"]], ["curl"])
        self.assertEqual(
            [item["name"] for item in result["lms_package_updates"]],
            ["lyrionmusicserver"],
        )

    @patch.object(system_update_manager.os.path, "exists", return_value=False)
    @patch.object(system_update_manager, "_run")
    @patch.object(system_update_manager, "_apt_simulation")
    def test_debian_install_uses_safe_upgrade_resolver(self, simulation, run, _exists):
        simulation.return_value = {
            "updates": [
                {"name": "curl"},
                {"name": "libc6"},
            ],
            "lms_package_updates": [
                {"name": "lyrionmusicserver"},
            ],
            "held_back": [],
        }
        run.return_value = CompletedProcess([], 0, "installed", "")

        result = system_update_manager._apply_debian_updates()

        command = run.call_args.args[0]
        self.assertIn("--no-remove", command)
        self.assertEqual(command[-1], "upgrade")
        self.assertNotIn("curl", command)
        self.assertNotIn("lyrionmusicserver", command)
        self.assertEqual(result["updated"], ["curl", "libc6", "lyrionmusicserver"])

    def test_command_output_is_streamed_into_bounded_job_log(self):
        with patch.dict(system_update_manager._STATE, {"output": ""}):
            result = system_update_manager._run([
                sys.executable, "-c", "print('package update progress')",
            ], timeout=5)
            self.assertEqual(result.returncode, 0)
            self.assertIn("package update progress", result.stdout)
            self.assertIn("package update progress", system_update_manager._STATE["output"])

            system_update_manager._append_output("x" * (system_update_manager._MAX_OUTPUT_CHARS + 10))
            self.assertEqual(len(system_update_manager._STATE["output"]), system_update_manager._MAX_OUTPUT_CHARS)


class LmsVersionTests(unittest.TestCase):
    def test_version_tuple_accepts_release_tags_and_debian_versions(self):
        self.assertEqual(system_update_manager.version_tuple("v9.1.0"), (9, 1, 0))
        self.assertEqual(
            system_update_manager.version_tuple("9.1.0-1771315634"), (9, 1, 0)
        )
        self.assertIsNone(system_update_manager.version_tuple("unknown"))

    @patch.object(system_update_manager, "_debian_version_greater", return_value=True)
    @patch.object(
        system_update_manager, "_installed_lms_package",
        return_value=("lyrionmusicserver", "9.1.0-1"),
    )
    def test_lms_check_prefers_newer_apt_candidate(self, _installed, _compare):
        result = system_update_manager._check_lms_core([
            {"name": "lyrionmusicserver", "available": "9.1.1-1"},
        ])

        self.assertEqual(result["source"], "apt")
        self.assertEqual(result["available"], "9.1.1-1")
        self.assertTrue(result["update_available"])

    def test_parse_lms_updateinfo_installer_link(self):
        html = '''<dt>New version available.
          <a href="/updateinfo.html?installerFile=/var/lib/squeezeboxserver/cache/updates/lyrionmusicserver_9.1.1_arm.deb">Instructions</a>
        </dt>'''

        self.assertEqual(
            system_update_manager.parse_lms_installer_paths(html),
            ["/var/lib/squeezeboxserver/cache/updates/lyrionmusicserver_9.1.1_arm.deb"],
        )

    @patch.object(system_update_manager, "_run")
    def test_deb_fields_parse_dpkg_control_headers(self, run):
        run.return_value = CompletedProcess(
            [], 0,
            "Package: lyrionmusicserver\nVersion: 9.1.1\nArchitecture: all\n",
            "",
        )

        self.assertEqual(
            system_update_manager._deb_fields("cached-lms.deb"),
            ("lyrionmusicserver", "9.1.1", "all"),
        )

    @patch.object(system_update_manager, "_cached_lms_package")
    @patch.object(
        system_update_manager, "_installed_lms_package",
        return_value=("lyrionmusicserver", "9.1.0"),
    )
    def test_lms_check_uses_cached_native_update(self, _installed, cached):
        cached.return_value = {
            "path": "/var/lib/squeezeboxserver/cache/updates/lyrionmusicserver_9.1.1_arm.deb",
            "version": "9.1.1",
        }

        result = system_update_manager._check_lms_core()

        self.assertEqual(result["available"], "9.1.1")
        self.assertEqual(result["source"], "lms-updater")
        self.assertTrue(result["update_available"])

    def test_cached_arm_deb_filename_with_arch_separator_is_accepted(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            path = Path(cache_dir) / "lyrionmusicserver_9.1.1_arm.deb"
            path.touch()
            html = (
                '<a href="/updateinfo.html?installerFile='
                + str(path)
                + '">Install instructions</a>'
            )
            with (
                patch.object(system_update_manager, "LMS_UPDATE_CACHE_DIR", cache_dir),
                patch.object(system_update_manager, "_lms_update_page", return_value=html),
                patch.object(
                    system_update_manager, "_deb_fields",
                    return_value=("lyrionmusicserver", "9.1.1", "all"),
                ),
                patch.object(
                    system_update_manager, "_run",
                    return_value=CompletedProcess([], 0, "arm64", ""),
                ),
                patch.object(system_update_manager, "_debian_version_greater", return_value=True),
            ):
                result = system_update_manager._cached_lms_package("lyrionmusicserver", "9.1.0")

        self.assertEqual(result, {"path": str(path), "version": "9.1.1"})

    def test_apt_managed_lms_core_uses_debian_action(self):
        preview = {
            "lms_package_updates": [
                {"name": "lyrionmusicserver", "available": "9.1.1-1"},
            ],
        }
        with (
            patch.object(system_update_manager, "_require_root"),
            patch.object(system_update_manager, "_require_healthy_dpkg"),
            patch.object(
                system_update_manager, "_installed_lms_package",
                return_value=("lyrionmusicserver", "9.1.0-1"),
            ),
            patch.object(system_update_manager, "_apt_simulation", return_value=preview),
            patch.object(system_update_manager, "_debian_version_greater", return_value=True),
            patch.object(system_update_manager, "_run") as run,
        ):
            with self.assertRaisesRegex(
                system_update_manager.UpdateError, "use Debian package updates"
            ):
                system_update_manager._apply_lms_core_update()

        run.assert_not_called()

    def test_lms_core_uses_cached_native_deb_when_apt_has_no_candidate(self):
        run = unittest.mock.Mock(side_effect=[
            CompletedProcess([], 0, "simulated", ""),
            CompletedProcess([], 0, "installed", ""),
            CompletedProcess([], 0, "restarted", ""),
        ])
        cached = {
            "path": "/var/lib/squeezeboxserver/cache/updates/lyrionmusicserver_9.1.1_arm.deb",
            "version": "9.1.1",
        }
        with (
            patch.object(system_update_manager, "_require_root"),
            patch.object(system_update_manager, "_require_healthy_dpkg"),
            patch.object(
                system_update_manager, "_installed_lms_package",
                return_value=("lyrionmusicserver", "9.1.0"),
            ),
            patch.object(
                system_update_manager, "_apt_simulation",
                return_value={"lms_package_updates": []},
            ),
            patch.object(system_update_manager, "_cached_lms_package", return_value=cached),
            patch.object(system_update_manager, "_backup_lms_preferences", return_value="/backup/prefs.tar.gz"),
            patch.object(system_update_manager, "_run", run),
        ):
            result = system_update_manager._apply_lms_core_update()

        install_command = run.call_args_list[1].args[0]
        self.assertIn("--no-remove", install_command)
        self.assertEqual(install_command[-1], cached["path"])
        self.assertEqual(run.call_args_list[2].args[0], [
            "systemctl", "restart", "lyrionmusicserver",
        ])
        self.assertEqual(result["installed"], "9.1.1")


if __name__ == "__main__":
    unittest.main()