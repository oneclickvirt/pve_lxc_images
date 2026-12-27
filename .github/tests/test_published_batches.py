import os
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from published_image_suite import matrix, validate_batch


def asset(name, tag='maintained'):
    return dict(name=name, id=0, updated_at='fixture', size=8, tag=tag)


class TestBatches(unittest.TestCase):
    def test_full_preserves_every_arch_and_snapshot(self):
        images = [asset(f'os_{i}_amd64.tar.zst') for i in range(470)]
        images.append(asset('legacy_arm64.tar.gz', 'archive'))
        rows = matrix(images, 'pve_lxc_images', 'full', 'container')['include']
        self.assertLessEqual(len(rows), 256)
        self.assertCountEqual([v['image'] for row in rows for v in row['assets']],
                              [v['name'] for v in images])
        self.assertEqual(sum(row['runner'] == 'ubuntu-24.04-arm' for row in rows), 1)
        self.assertTrue(all(len(row['assets']) <= 6 for row in rows))

    def test_explicit_full_includes_archived_failures(self):
        import json
        issue = json.loads(Path('.github/known-image-issues.json').read_text())['issues'][0]
        item = dict(asset(issue['image'], 'images'), id=issue['asset_id'], updated_at=issue['updated_at'])
        rows = matrix([item], 'pve_lxc_images', 'full', 'container')['include']
        self.assertEqual(rows[0]['first'], issue['image'])

    def test_maintained_selects_newest_per_family_only(self):
        items = [asset('a_20261224_amd64.tar.zst'), asset('a_20261227_amd64.tar.zst'),
                 asset('b_20261224_arm64.tar.zst'), asset('c_amd64.tar.gz', 'old')]
        rows = matrix(items, 'pve_lxc_images', 'maintained', 'container')['include']
        self.assertCountEqual([row['first'] for row in rows],
                              [items[1]['name'], items[2]['name']])

    def test_failure_does_not_skip_remaining_images(self):
        with patch('published_image_suite.subprocess.run', side_effect=OSError('fixture')) as run:
            with self.assertRaises(SystemExit):
                validate_batch([dict(image=f'a{i}.tar.gz', tag='old') for i in range(2)], 'a/b')
            self.assertEqual(run.call_count, 2)
