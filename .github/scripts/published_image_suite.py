#!/usr/bin/env python3
"""Build a bounded test matrix from real published assets and verify downloads."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys
import urllib.parse
from release_assets import Publisher


def published(publisher):
    releases=[]
    for page in range(1,21):
        batch=publisher.request(publisher.base+f'/releases?per_page=100&page={page}')
        releases.extend(batch)
        if len(batch)<100:break
    else:raise RuntimeError('release pagination exceeded')
    assets={}
    for release in releases:
        if release['draft'] or release['prerelease'] or release['tag_name']=='processed':continue
        for asset in publisher.assets(release['id']).values():
            name=asset['name']
            if asset.get('state')!='uploaded' or not asset.get('size') or not re.fullmatch(r'[A-Za-z0-9_.-]+\.(qcow2|zip|tar\.xz|tar\.zst|tar\.gz)',name):continue
            old=assets.get(name)
            if old is None or asset['updated_at']>old['updated_at']:
                assets[name]=dict(asset,tag=release['tag_name'])
    return list(assets.values())


def matrix(assets, repo, scope, kind, image=''):
    # An explicit list overrides the suite and includes archived snapshots.
    requested = image.split()
    if image:
        if not 1 <= len(requested) <= 64 or len(set(requested)) != len(requested):
            raise ValueError('specify 1 to 64 distinct published filenames')
        if any(not re.fullmatch(r'[A-Za-z0-9_.-]+[.]tar[.](?:xz|zst|gz)', name)
               for name in requested):
            raise ValueError('invalid template filename')
        names = set(requested)
        assets = [asset for asset in assets if asset['name'] in names]
        scope = 'full'
    rows=[]
    issue_file=Path('.github/known-image-issues.json')
    issues=json.loads(issue_file.read_text())['issues'] if issue_file.is_file() else []
    selected=[]
    for asset in assets:
        issue=next((i for i in issues if i['image']==asset['name'] and i['asset_id']==asset['id'] and i['updated_at']==asset['updated_at']),None)
        if issue and scope not in ('full', 'legacy', 'compatibility'):
            print('Archived incompatible image excluded:',asset['name'],issue['reason'])
        else:selected.append(asset)
    assets=selected
    if scope == 'compatibility':
        from legacy_cgroup import ARCHIVES
        assets = [asset for asset in assets if asset['name'] in ARCHIVES]
    if scope not in ('smoke','maintained','legacy','compatibility','full'):raise ValueError('invalid suite scope')
    if scope == 'legacy':
        from hosted_image_test import LEGACY_TEMPLATE
        assets = [asset for asset in assets if LEGACY_TEMPLATE.fullmatch(asset['name'])]
    if scope == 'maintained':
        # A dated snapshot is immutable. Exercise the latest snapshot of each
        # maintained OS, release, architecture and flavour in this suite only.
        latest = {}
        for asset in assets:
            if asset['tag'] != 'maintained':
                continue
            name = asset['name']
            key = re.sub(r'_[0-9]{8}(?=_(?:amd64|arm64)[.])', '', name)
            if key not in latest or name > latest[key]['name']:
                latest[key] = asset
        assets = list(latest.values())
    for asset in sorted(assets,key=lambda a:a['name']):
        name=asset['name'];vm=name.endswith('.qcow2') or name.endswith('_kvm.zip')
        if (kind=='vm')!=vm:continue
        arch='arm64' if re.search(r'_(arm64|aarch64)(?:_|[.])',name) else 'amd64'
        if repo=='lxc_amd64_images' and arch!='amd64':continue
        if repo=='lxc_arm_images' and arch!='arm64':continue
        if scope=='smoke':
            if name.endswith('.qcow2'):
                if not re.fullmatch(r'debian(12|13)\.qcow2',name):continue
            elif not re.search(r'^(debian_(12_bookworm|13_trixie)|alpine_3\.24_3\.24)_',name):continue
            elif '_cloud.' in name:continue
        rows.append(dict(image=name, arch=arch, tag=asset['tag'], size=asset['size'],
                         digest=asset.get('digest')))
    if requested:
        missing = names.difference(row['image'] for row in rows)
        if missing:
            raise ValueError('unavailable templates for this architecture or kind: '
                             + ', '.join(sorted(missing)))
    if not rows:
        raise ValueError('no published images selected')
    return batches(rows)


def batches(rows):
    # Keep each batch on a native runner and bound simultaneous disk use.
    # Six sequential rootfs checks still fit the 75 minute job budget.
    jobs = []
    for arch, runner in [('arm64', 'ubuntu-24.04-arm'), ('amd64', 'ubuntu-24.04')]:
        selected = [row for row in rows if row['arch'] == arch]
        width = 6 if len(rows) > 256 else 1
        for start in range(0, len(selected), width):
            items = selected[start:start + width]
            jobs.append(dict(runner=runner, arch=arch, first=items[0]['image'], assets=items))
    if len(jobs) > 256:
        raise ValueError('too many batches; select a smaller suite')
    return {'include': jobs}


def validate_archive(path):
    """Return True only if a native first boot failed and v1 passed."""
    import legacy_cgroup
    if not legacy_cgroup.needs_legacy_host(path.name):
        subprocess.run([sys.executable, str(Path(__file__).with_name('hosted_image_test.py')),
                        '--file', str(path), '--runtime', 'incus'], check=True)
        return False
    if os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise RuntimeError('disposable hosted runner required')
    from hosted_image_test import InitialGuestTimeout, native_test, unpack
    with tempfile.TemporaryDirectory(prefix='native-host-', dir=os.environ.get('RUNNER_TEMP')) as tmp:
        folder = Path(tmp)
        metadata, rootfs = unpack(path, folder, 'incus')
        try:
            native_test(folder, metadata, rootfs)
            return False
        except InitialGuestTimeout as exc:
            print('Native first boot failed:', exc, flush=True)
    legacy_cgroup.validate(path)
    print('::warning::' + path.name + ' passed boot, network, SSH listener and restart only with cgroup v1.')
    return True


def validate_batch(items, repo):
    if not isinstance(items, list) or not 1 <= len(items) <= 6:
        raise ValueError('expected one to six templates')
    failures = []
    for item in items:
        name = item['image']
        if not re.fullmatch(r'[A-Za-z0-9_.-]+[.]tar[.](?:xz|zst|gz)', name):
            raise ValueError('unsafe asset name')
        compatibility = False
        print('::group::' + name, flush=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / name
                url = ('https://github.com/' + repo + '/releases/download/' +
                       urllib.parse.quote(item['tag'], safe='') + '/' + name)
                subprocess.run(['curl', '-fsSL', '--connect-timeout', '15', '--max-time', '900',
                                '--retry', '3', '--retry-max-time', '180', '-o', str(path), url],
                               check=True, timeout=1200)
                if path.stat().st_size != item['size']:
                    raise ValueError('asset size mismatch')
                if item.get('digest') and item['digest'] != 'sha256:' + Publisher.digest(path):
                    raise ValueError('asset checksum mismatch')
                compatibility = validate_archive(path)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(f'::error::{name}: {error}', flush=True)
            failures.append(name)
        finally:
            if os.environ.get('GITHUB_STEP_SUMMARY'):
                with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as report:
                    result = 'FAIL' if name in failures else 'PASS'
                    note = ' (isolated cgroup v1 host only)' if compatibility else ''
                    print('- `' + name + '` ' + result + note, file=report)
            print('::endgroup::', flush=True)
    if failures:
        raise SystemExit('Failed templates: ' + ', '.join(failures))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['matrix','download','validate-batch'])
    parser.add_argument('--scope',choices=['smoke','maintained','legacy','compatibility','full'],default='smoke');parser.add_argument('--kind',choices=['container','vm'],default='container')
    args=parser.parse_args();repo=os.environ['GITHUB_REPOSITORY']
    if args.command == 'validate-batch':
        validate_batch(json.loads(os.environ['ASSETS']), repo)
        return
    publisher=Publisher(repo,os.environ['GH_TOKEN'])
    if args.command=='matrix':
        assets=published(publisher)
        value = matrix(assets, repo.split('/')[-1], args.scope, args.kind, os.environ.get('IMAGE', ''))
        encoded=json.dumps(value,separators=(',',':'))
        with open(os.environ['GITHUB_OUTPUT'],'a') as stream:print('matrix='+encoded,file=stream)
        print('Published image test jobs:',len(value['include']))
    else:
        name=os.environ['IMAGE'];tag=os.environ['TAG']
        release=publisher.ensure_release(tag);asset=publisher.assets(release['id']).get(name)
        if not asset or asset.get('state')!='uploaded':raise RuntimeError('expected release asset is unavailable')
        if Path(name).name!=name or not re.fullmatch(r'[A-Za-z0-9_.-]+\.(qcow2|zip|tar\.xz|tar\.zst|tar\.gz)',name):raise ValueError('unsafe asset path')
        path=Path(name);temp=Path(name+'.partial')
        subprocess.run(['curl','--fail','--location','--connect-timeout','15','--max-time','900','--retry','3',
                        '--retry-max-time','180','-o',str(temp),asset['browser_download_url']],check=True,timeout=1200)
        if temp.stat().st_size!=asset['size']:raise ValueError('asset size mismatch')
        if asset.get('digest') and asset['digest']!='sha256:'+publisher.digest(temp):raise ValueError('asset checksum mismatch')
        temp.rename(path)

if __name__=='__main__':main()
