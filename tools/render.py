"""Build the site without Cactus.

Renders pages/*.html (Django templates extending templates/base.html) the
same way Cactus did, and copies static/ next to them.

    python3 tools/render.py            # writes .build/

Needs: pip install django
"""
import os
import shutil
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, '.build')

# sitemap.xml relies on Cactus' page list, which this script does not provide,
# so it is not rendered; the copy already in the bucket is left alone.
SKIP_PAGES = {'sitemap.xml'}


def _setup_django():
    import django
    from django import template
    from django.conf import settings

    if settings.configured:
        return
    lib = template.Library()

    @lib.simple_tag
    def static(path):
        return '/static/' + path.lstrip('/')

    @lib.simple_tag
    def url(path):
        return path

    tags = types.ModuleType('cactus_tags')
    tags.register = lib
    sys.modules['cactus_tags'] = tags
    settings.configure(TEMPLATES=[{
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(ROOT, 'templates'), os.path.join(ROOT, 'pages')],
        'OPTIONS': {'builtins': ['cactus_tags'], 'autoescape': False},
    }])
    django.setup()


def build(out=BUILD):
    """Render all pages and copy static files into `out`. Returns `out`."""
    _setup_django()
    from django.template import engines

    engine = engines['django']
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    pages = os.path.join(ROOT, 'pages')
    for name in sorted(os.listdir(pages)):
        if name in SKIP_PAGES:
            continue
        with open(os.path.join(pages, name), encoding='utf-8') as fh:
            html = engine.from_string(fh.read()).render({})
        with open(os.path.join(out, name), 'w', encoding='utf-8') as fh:
            fh.write(html)
    shutil.copytree(os.path.join(ROOT, 'static'), os.path.join(out, 'static'))
    return out


if __name__ == '__main__':
    print('Built into', build())
