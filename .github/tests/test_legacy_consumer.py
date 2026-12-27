import hashlib
import io
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

scripts = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(scripts))
import hosted_image_test as hosted
from published_image_suite import matrix


class ArchivedConsumer(unittest.TestCase):
    def test_scope_only_selects_retired_pct_assets(self):
        old = ['archlinux-base_20171214-1_amd64.tar.gz', 'fedora-27-default_20171212_amd64.tar.xz',
               'ubuntu-16.04-standard_16.04.5-1_amd64.tar.zst', 'opensuse-42.3-default_20171214_amd64.tar.zst']
        new = ['archlinux-base_20261210-1_amd64.tar.zst', 'fedora-44-default_20260501_amd64.tar.xz',
               'fedora-27-default_20171212_arm64.tar.xz', 'ubuntu-24.04-standard_24.04-1_amd64.tar.zst']
        rows = [dict(name=n, tag='images', id=0, updated_at='fixture', size=123) for n in old + new]
        for scope, expected in [('legacy', old), ('full', old + new)]:
            selected = matrix(rows, 'pve_lxc_images', scope, 'container')['include']
            self.assertCountEqual([x['first'] for x in selected], expected)
        with patch.dict(os.environ, GITHUB_REPOSITORY='oneclickvirt/incus_images'):
            self.assertIsNone(hosted.legacy_family(Path(old[0])))
        self.assertIn('- legacy', (scripts.parent/'workflows/hosted-tests.yml').read_text())

    def test_bridge_avoids_leases_and_gateway(self):
        self.assertEqual(hosted.consumer_address('192.0.2.2/29', [{'address': '192.0.2.1'}]),
                         ('192.0.2.3', '255.255.255.248', '29'))
        with self.assertRaises(ValueError):
            hosted.consumer_address('192.0.2.2/30', [{'address': '192.0.2.1'}])

    @unittest.skipUnless(shutil.which('bsdtar'), 'requires libarchive')
    def test_copy_omits_only_conflicting_files_and_never_modifies_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/'test.tar.gz'
            with tarfile.open(source, 'w:gz') as archive:
                for name in ['etc/ssh/sshd_config', 'etc/ssh/ssh_host_rsa_key',
                             './etc/ssh/ssh_host_ed25519_key.pub', './var/spool/postfix/dev/random',
                             'var/spool/postfix/dev/urandom', 'etc/dropbear/dropbear_rsa_host_key']:
                    item = tarfile.TarInfo(name)
                    item.size = 3
                    item.uid = 212
                    archive.addfile(item, io.BytesIO(b'123'))
                link = tarfile.TarInfo('./etc/resolv.conf')
                link.type, link.linkname = tarfile.SYMTYPE, '/run/resolv.conf'
                archive.addfile(link)
            before = hashlib.sha256(source.read_bytes()).digest()
            target = hosted.prepare_legacy_copy(source, root)
            with tarfile.open(target) as archive:
                self.assertEqual(archive.getnames(), ['etc/ssh/sshd_config'])
                self.assertEqual(archive.getmembers()[0].uid, 212)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), before)

    @patch.dict(os.environ, GITHUB_REPOSITORY='oneclickvirt/pve_lxc_images')
    def test_network_config_matches_guest(self):
        for name, tpl, content in [
            ('debian-7.0-standard_7.11-1_amd64.tar.zst', 'interfaces', b'inet static'),
            ('gentoo-current-openrc_20220622_amd64.tar.xz', 'net', b'user.hosted_ip'),
            ('opensuse-15.5-default_20231118_amd64.tar.zst', 'wicked', b'dhcp4'),
            ('ubuntu-24.04-standard_24.04-1_amd64.tar.zst', 'interfaces', b'inet dhcp'),
        ]:
            with tempfile.TemporaryDirectory() as tmp:
                metadata, original = hosted.unpack(Path(name), Path(tmp), 'incus')
                self.assertEqual(original.name, name)
                with tarfile.open(metadata) as archive:
                    self.assertIn(content, archive.extractfile('templates/'+tpl+'.tpl').read())

    def test_requires_verified_transport_and_preserves_runtime_assertions(self):
        script = (scripts/'provision_pct_guest.sh').read_text()
        for expected in ['gpgcheck=1', 'sslverify=1', 'sha256sum -c -', 'ssh-keygen -A', 'KeyringMode=inherit']:
            self.assertIn(expected, script)
        for forbidden in ['sslverify=0', 'gpgcheck=0', '--nogpgcheck', 'curl -k', '--no-check-certificate']:
            self.assertNotIn(forbidden, script + hosted.CHECK)
        for expected in ['-verify_return_error', '-verify_hostname', '/proc/net/tcp', 'random/boot_id']:
            self.assertIn(expected, hosted.CHECK)
