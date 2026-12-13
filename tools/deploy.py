"""Build the site and upload only what changed to S3, then refresh CloudFront.

    python3 tools/deploy.py          # dry run: build, show what would change
    python3 tools/deploy.py --yes    # actually upload + invalidate

Needs: pip install django awscli, and AWS credentials in the environment.

What it does with --yes:
  1. renders the site into .build/ (tools/render.py)
  2. compares every built file with the live object (gzip-decoded)
  3. saves the live version of each changed file to .deploy/<time>/
  4. uploads changed/new files with the same headers the site has always
     used: public-read ACL (the bucket relies on per-object ACLs - without it
     a file returns 403), Cache-Control max-age=604800, gzip for html/css/js/xml
  5. checks each uploaded page on the S3 website endpoint
  6. invalidates the changed paths on CloudFront and waits for it
It never deletes anything from the bucket.
"""
import argparse
import datetime
import difflib
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render import BUILD, ROOT, build  # noqa: E402

with open(os.path.join(ROOT, 'config.json')) as fh:
    CONFIG = json.load(fh)
BUCKET = CONFIG['aws-bucket-name']
REGION = CONFIG['aws-bucket-region']
WEBSITE = 'http://' + CONFIG['aws-bucket-website']
DISTRIBUTION = CONFIG['cloudfront-distribution-id']

CACHE_CONTROL = 'max-age=604800'
GZIP_TYPES = {'.html', '.css', '.js', '.xml'}
CONTENT_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css',
    '.js': 'text/javascript',
    '.xml': 'application/xml',
    '.txt': 'text/plain',
    '.jpg': 'image/jpeg',
    '.png': 'image/png',
}


def aws(*args, capture=True):
    cmd = ['aws', *args, '--region', REGION]
    res = subprocess.run(cmd, capture_output=capture, text=True)
    if res.returncode != 0:
        sys.exit('aws %s failed:\n%s' % (' '.join(args[:2]), res.stderr))
    return res.stdout


def remote_etags():
    out = aws('s3api', 'list-objects-v2', '--bucket', BUCKET,
              '--query', 'Contents[].[Key,ETag]', '--output', 'json')
    return {k: e.strip('"') for k, e in (json.loads(out) or [])}


def fetch(key, dest):
    aws('s3api', 'get-object', '--bucket', BUCKET, '--key', key, dest)
    with open(dest, 'rb') as fh:
        raw = fh.read()
    return gzip.decompress(raw) if raw[:2] == b'\x1f\x8b' else raw


def same(a, b):
    # Cactus left off the final newline; ignore that difference.
    return a.rstrip(b'\n') == b.rstrip(b'\n')


def local_files():
    for d, _, files in os.walk(BUILD):
        for f in files:
            path = os.path.join(d, f)
            yield os.path.relpath(path, BUILD).replace(os.sep, '/'), path


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--yes', action='store_true', help='upload for real')
    args = ap.parse_args()

    build()
    etags = remote_etags()
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup_dir = os.path.join(ROOT, '.deploy', stamp)
    tmp_dir = os.path.join(ROOT, '.deploy', 'tmp')
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir)

    changed = []
    for key, path in sorted(local_files()):
        with open(path, 'rb') as fh:
            local = fh.read()
        ext = os.path.splitext(key)[1].lower()
        if key not in etags:
            changed.append((key, path, None))
            print('NEW     ', key)
            continue
        if ext not in GZIP_TYPES and hashlib.md5(local).hexdigest() == etags[key]:
            continue
        tmp = os.path.join(tmp_dir, key.replace('/', '__'))
        live = fetch(key, tmp)
        if same(local, live):
            continue
        changed.append((key, path, tmp))
        print('CHANGED ', key)
        if ext in {'.html', '.css', '.js', '.txt', '.xml'}:
            sys.stdout.writelines(difflib.unified_diff(
                live.decode('utf-8', 'replace').splitlines(True),
                local.decode('utf-8', 'replace').splitlines(True),
                'live/' + key, 'new/' + key, n=1))
            print()

    if not changed:
        print('Nothing to deploy: the live site matches the repo.')
        return
    if not args.yes:
        print('\nDry run. %d file(s) would be uploaded. Re-run with --yes.' % len(changed))
        return

    for key, path, live_tmp in changed:
        ext = os.path.splitext(key)[1].lower()
        if live_tmp:
            dest = os.path.join(backup_dir, key)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.replace(live_tmp, dest)
        upload = path
        extra = []
        if ext in GZIP_TYPES:
            upload = os.path.join(tmp_dir, key.replace('/', '__') + '.gz')
            with open(path, 'rb') as src, open(upload, 'wb') as dst:
                dst.write(gzip.compress(src.read(), 9, mtime=0))
            extra = ['--content-encoding', 'gzip']
        aws('s3', 'cp', upload, 's3://%s/%s' % (BUCKET, key), '--only-show-errors',
            '--acl', 'public-read', '--cache-control', CACHE_CONTROL,
            '--content-type', CONTENT_TYPES.get(ext, 'application/octet-stream'),
            '--metadata-directive', 'REPLACE', *extra)
        print('uploaded', key)

    for key, path, _ in changed:
        req = urllib.request.Request(WEBSITE + '/' + key, headers={'Accept-Encoding': 'gzip'})
        try:
            with urllib.request.urlopen(req) as res:
                body = res.read()
                if res.headers.get('Content-Encoding') == 'gzip':
                    body = gzip.decompress(body)
        except Exception as exc:  # noqa: BLE001
            sys.exit('CHECK FAILED for %s: %s' % (key, exc))
        with open(path, 'rb') as fh:
            if not same(body, fh.read()):
                sys.exit('CHECK FAILED for %s: website serves different content' % key)
    print('S3 website endpoint serves all uploaded files correctly.')

    paths = ['/' + k for k, _, _ in changed]
    if '/index.html' in paths:
        paths.append('/')
    inv = aws('cloudfront', 'create-invalidation', '--distribution-id', DISTRIBUTION,
              '--paths', *paths, '--query', 'Invalidation.Id', '--output', 'text').strip()
    print('CloudFront invalidation', inv, 'started, waiting...')
    aws('cloudfront', 'wait', 'invalidation-completed',
        '--distribution-id', DISTRIBUTION, '--id', inv)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    print('Done. Previous live versions saved in', os.path.relpath(backup_dir, ROOT))


if __name__ == '__main__':
    main()
