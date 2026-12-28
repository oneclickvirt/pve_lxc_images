import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import legacy_cgroup as compat
import published_image_suite as suite


@patch.dict(os.environ, GITHUB_REPOSITORY='oneclickvirt/pve_lxc_images', RUNNER_ENVIRONMENT='github-hosted')
class LegacyCgroupTests(unittest.TestCase):
    def test_known_issues_only_cover_the_confirmed_archives(self):
        entries = json.loads(Path('.github/known-image-issues.json').read_text())['issues']
        self.assertCountEqual([item['image'] for item in entries], compat.ARCHIVES)
        self.assertTrue(all('cgroup v1' in item['reason'] for item in entries))

    @patch('legacy_cgroup.needs_legacy_host', return_value=True)
    @patch('legacy_cgroup.validate')
    @patch('hosted_image_test.unpack', return_value=('metadata', 'rootfs'))
    @patch('hosted_image_test.native_test')
    def test_compare_only_after_initial_readiness_timeout(self, native, unpack, compare, eligible):
        from hosted_image_test import InitialGuestTimeout
        path = Path(next(iter(compat.ARCHIVES)))
        self.assertFalse(suite.validate_archive(path))
        compare.assert_not_called()
        native.side_effect = RuntimeError('restart failed')
        with self.assertRaisesRegex(RuntimeError, 'restart failed'):
            suite.validate_archive(path)
        compare.assert_not_called()
        native.side_effect = InitialGuestTimeout('systemd')
        self.assertTrue(suite.validate_archive(path))
        compare.assert_called_once_with(path)
        compare.side_effect = RuntimeError('v1 failed')
        with self.assertRaisesRegex(RuntimeError, 'v1 failed'):
            suite.validate_archive(path)

    def test_only_the_exact_archives_and_their_repository_are_eligible(self):
        name = 'ubuntu-16.04-standard_16.04-1_amd64.tar.zst'
        with patch.object(Path, 'exists', return_value=True):
            self.assertTrue(compat.needs_legacy_host(name))
            for other in [name.replace('amd64', 'arm64'), name.replace('04-1', '04-2'),
                          '../' + name, 'fedora-36-default_20220622_amd64.tar.xz']:
                self.assertFalse(compat.needs_legacy_host(other))
            with patch.dict(os.environ, GITHUB_REPOSITORY='example/images'):
                self.assertFalse(compat.needs_legacy_host(name))
            with patch.dict(os.environ, RUNNER_ENVIRONMENT='self-hosted'), self.assertRaises(RuntimeError):
                compat.validate(Path(name))
        with patch.object(Path, 'exists', return_value=False):
            self.assertFalse(compat.needs_legacy_host(name))

    def test_matrix_keeps_every_archived_image_in_full_suite(self):
        names = list(compat.ARCHIVES) + ['debian-13-standard_13.0-1_amd64.tar.zst']
        images = [dict(name=n, size=3, tag='images', id=0, updated_at='test') for n in names]
        for scope, expected in [('compatibility', compat.ARCHIVES), ('full', names)]:
            rows = suite.matrix(images, 'pve_lxc_images', scope, 'container')['include']
            self.assertCountEqual([j['first'] for j in rows], expected)

    @patch('legacy_cgroup.needs_legacy_host', return_value=True)
    @patch('legacy_cgroup.validate')
    @patch('published_image_suite.subprocess.run')
    def test_bad_hash_never_boots_the_archive(self, run, validate, needs):
        def curl(cmd, **kwargs):
            Path(cmd[cmd.index('-o')+1]).write_bytes(b'abc')
        run.side_effect = curl
        item = dict(image=next(iter(compat.ARCHIVES)), tag='images', size=3, digest='sha256:wrong')
        with self.assertRaises(SystemExit):
            suite.validate_batch([item], os.environ['GITHUB_REPOSITORY'])
        validate.assert_not_called()

    @patch('legacy_cgroup.needs_legacy_host', return_value=True)
    @patch('hosted_image_test.kvm_available', return_value=True)
    @patch('legacy_cgroup.subprocess.Popen')
    @patch('legacy_cgroup.subprocess.run')
    def test_guest_failure_stops_vm_and_removes_keys(self, run, popen, *_):
        name = next(iter(compat.ARCHIVES))
        def command(args, cwd, env, **kwargs):
            self.assertNotIn('GH_TOKEN', env)
            self.assertNotIn('GITHUB_TOKEN', env)
            if args[0] == 'ssh-keygen':
                for suffix in ('', '.pub'):
                    (cwd / (args[-1] + suffix)).write_text('fixture')
            if args[0] == 'cloud-localds':
                cloud = json.loads((cwd/'user-data').read_text().splitlines()[1])
                self.assertFalse(cloud['ssh_pwauth'])
                self.assertIn('systemd.unified_cgroup_hierarchy=0', cloud['write_files'][0]['content'])
            if args[0] == 'ssh':
                self.assertIn('StrictHostKeyChecking=yes', args)
                if 'python3 -u' in args[-1]:
                    self.assertIn(b'native_test(folder, metadata, rootfs)', kwargs['input'])
                    self.assertIn('OCV_TEST_IMAGE=' + name, args[-1])
                    self.assertNotIn(b'sys.argv[1]', kwargs['input'])
                    raise subprocess.CalledProcessError(1, args)
        run.side_effect = command
        popen.return_value.poll.return_value = None
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, RUNNER_TEMP=tmp, GH_TOKEN='test'):
            with self.assertRaises(subprocess.CalledProcessError):
                compat.validate(Path(next(iter(compat.ARCHIVES))))
            self.assertEqual(list(Path(tmp).iterdir()), [])
        self.assertTrue(any(call.args[0][0] == 'sha256sum' for call in run.call_args_list))
        self.assertIn('hostfwd=tcp:127.0.0.1:', ' '.join(popen.call_args.args[0]))
        popen.return_value.terminate.assert_called_once()
        popen.return_value.wait.assert_called_once()
