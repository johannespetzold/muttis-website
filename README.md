# Reitstunde Mobil website

Static site served from the S3 bucket `reitstunde-mobil.de` (eu-central-1)
behind CloudFront distribution `E1L80ZBK5V6TYC` (see `config.json`).

- `pages/*.html` – page content (Django templates; `index.html` includes all sections)
- `templates/` – `base.html` layout and `navigation.html`
- `static/` – CSS, JS, images

The original Cactus generator no longer runs on current Python; `tools/`
replaces it.

## Edit and deploy

```bash
pip install -r tools/requirements.txt
```

```bash
python3 tools/deploy.py
```

```bash
python3 tools/deploy.py --yes
```

The first `deploy.py` call is a dry run that shows the diff against the live
site. `--yes` uploads only the changed files (gzip, public-read ACL, same
headers as before), checks them on the S3 website endpoint, invalidates them
on CloudFront, and keeps the previous live versions in `.deploy/<time>/`.
It needs AWS credentials in `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`
and never deletes files from the bucket.

`python3 tools/render.py` only builds the site into `.build/`.
`sitemap.xml` is not rebuilt; the copy in the bucket is kept.
