"""Despliegue web con repositorios temporales, rsync real y un Docker simulado."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4


SCRIPT = Path(__file__).resolve().parents[1] / 'update-app.sh'
DOCKER = '''
import json, os, shutil, sys
from pathlib import Path
args = sys.argv[1:]
with open('docker.jsonl', 'a') as log:
    print(json.dumps(args), file=log)
assert args[0] in ('inspect', 'exec') and 'tenetrueca_app' in args
failure = os.environ.get('FAIL_AT')
if args[0] == 'inspect':
    print('true bind ' + ('/different' if failure == 'mount' else str(Path('app').resolve())))
elif 'migrate' in args:
    assert args[-2:] == ['migrate', '--check']
    sys.exit(int(failure == 'migrate'))
elif 'shell' in args:
    assert 'collectstatic' in args[-1]
    stage = next(arg for arg in args if arg.startswith('TRUECA_STATIC_STAGE=')).split('/app/')[1]
    shutil.copytree('app/static', Path('app') / stage, dirs_exist_ok=True)
    sys.exit(int(failure == 'collectstatic'))
elif '-i' in args:
    compile(sys.stdin.read(), 'reload', 'exec')
    sys.exit(int(failure == 'health'))
else:
    assert args[-3:] == ['python', 'manage.py', 'check']
'''


class WebUpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        binaries = self.root / 'bin'
        binaries.mkdir()
        for name, script in [('docker', '#!' + sys.executable + '\n' + DOCKER),
                             ('flock', '#!/bin/sh\n[ "$FAIL_AT" != lock ]\n')]:
            path = binaries / name
            path.write_text(script)
            path.chmod(0o755)
        self.env = dict(os.environ, TRUECA_DEPLOY_ROOT=str(self.root),
                        PATH=str(binaries) + os.pathsep + os.environ['PATH'])
        self.origin = self.root / 'origin'
        self.app = self.root / 'app'
        self.git(self.root, 'init', '-b', 'openai', str(self.origin))
        self.git(self.origin, 'config', 'user.email', 'deploy@example.invalid')
        self.git(self.origin, 'config', 'user.name', 'Deploy Test')
        self.commit({'.gitignore': '/staticfiles/\n/.update-static.*/\n',
                     'static/css/site.css': 'old', 'static/old.js': 'old',
                     'templates/home.html': 'home'})
        self.git(self.root, 'clone', str(self.origin), str(self.app))
        self.base = self.git(self.app, 'rev-parse', 'HEAD')

    def git(self, cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, files):
        for name, value in files.items():
            path = self.origin / name
            if value is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-m', 'fixture')

    def update(self, *args, failure='', success=True):
        log = self.root / 'docker.jsonl'
        log.write_text('')
        proc = subprocess.run(['bash', str(SCRIPT), *args], env=dict(self.env, FAIL_AT=failure),
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode == 0, success, proc.stdout + proc.stderr)
        return [json.loads(line) for line in log.read_text().splitlines()]

    def test_preview_deploy_and_noop(self):
        self.commit({'templates/home.html': 'Norma', 'tenetrueca/urls.py': '# norma'})
        preview = self.update('--check')
        self.assertFalse(any('-i' in cmd for cmd in preview))
        self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), self.base)
        commands = self.update()
        self.assertTrue(any('-i' in cmd for cmd in commands))
        self.assertFalse(any('shell' in cmd for cmd in commands))
        self.assertEqual((self.app / 'templates/home.html').read_text(), 'Norma')
        self.assertEqual(self.update(), [])

    def test_requires_full_update(self):
        for path in ('Dockerfile.openai', 'requirements.txt', 'compose.openai.yml',
                     'assistant/services.py', 'core/migrations/0002_example.py', 'core/models.py'):
            with self.subTest(path=path):
                self.commit({path: '# change'})
                self.assertEqual(self.update(success=False), [])
                self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), self.base)
                self.commit({path: None})

    def test_preconditions_preserve_checkout(self):
        self.commit({'core/views.py': '# updated'})
        for failure in ('lock', 'mount', 'migrate'):
            with self.subTest(failure=failure):
                self.update(failure=failure, success=False)
                self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), self.base)
        (self.app / 'templates/home.html').write_text('local change')
        self.assertEqual(self.update(success=False), [])
        self.assertEqual((self.app / 'templates/home.html').read_text(), 'local change')

    def test_static_failure_recovery_and_health(self):
        public = self.app / 'staticfiles'
        public.mkdir()
        (public / 'old.js').write_text('old')
        self.commit({'static/css/site.css': 'new', 'static/old.js': None})
        self.update(failure='collectstatic', success=False)
        self.assertTrue((public / 'old.js').exists())
        self.assertFalse(list(self.app.glob('.update-static.*')))
        self.update(failure='health', success=False)
        self.assertTrue((self.root / '.update-app.pending').exists())
        self.assertFalse((public / 'old.js').exists())
        self.assertEqual((public / 'css/site.css').read_text(), 'new')
        self.commit({'static/css/site.css': 'fix', 'templates/home.html': 'fixed'})
        commands = self.update()
        self.assertTrue(any('-i' in cmd for cmd in commands))
        self.assertEqual((public / 'css/site.css').read_text(), 'fix')
        self.assertFalse((self.root / '.update-app.pending').exists())
        self.assertEqual((public / 'css/site.css').stat().st_mode & 0o777, 0o644)
        self.assertEqual(public.stat().st_mode & 0o777, 0o755)

    @unittest.skipUnless(os.environ.get('TRUECA_TEST_DOCKER') == '1', 'Requiere la imagen Docker local tenetrueca-app')
    def test_real_gunicorn_serves_new_code_and_static(self):
        name = 'trueca-update-test-' + uuid4().hex
        docker = shutil.which('docker')
        def run(*args, **kwargs):
            return subprocess.run([docker, *args], text=True, capture_output=True, **kwargs)

        self.commit({
            'manage.py': 'from django.core.management import execute_from_command_line\nexecute_from_command_line()\n',
            'web/settings.py': 'SECRET_KEY="fixture"\nALLOWED_HOSTS=["*"]\nROOT_URLCONF="web.urls"\n'
                               'INSTALLED_APPS=["django.contrib.staticfiles"]\n'
                               'DATABASES={"default":{"ENGINE":"django.db.backends.sqlite3","NAME":":memory:"}}\n'
                               'STATIC_URL="/static/"\nSTATIC_ROOT="/app/staticfiles"\nSTATICFILES_DIRS=["/app/static"]\n',
            'web/urls.py': 'from django.urls import path\nfrom .views import health\nurlpatterns=[path("health/", health)]\n',
            'web/views.py': 'from django.http import JsonResponse\ndef health(request):\n'
                            '    return JsonResponse({"status":"ok","version":"before"})\n',
            'web/wsgi.py': 'from django.core.wsgi import get_wsgi_application\napplication=get_wsgi_application()\n',
        })
        self.git(self.app, 'pull', '--ff-only')
        response = run('run', '-d', '--rm', '--pull=never', '--network=none', '--name', name,
                       '-e', 'DJANGO_SETTINGS_MODULE=web.settings', '-v', f'{self.app}:/app',
                       'tenetrueca-app', 'sh', '-c', 'gunicorn web.wsgi:application -b 0.0.0.0:8000 -w 2 & wait')
        self.assertEqual(response.returncode, 0, response.stderr)
        self.addCleanup(run, 'rm', '-f', name)
        # Redirigir únicamente el nombre fijo de producción hacia la instancia desechable.
        proxy = self.root / 'bin/docker'
        proxy.write_text('#!' + sys.executable + '\nimport os, sys\n'
                         f'args = [{name!r} if arg == "tenetrueca_app" else arg for arg in sys.argv[1:]]\n'
                         f'os.execv({docker!r}, ["docker", *args])\n')
        probe = 'from urllib.request import urlopen; print(urlopen("http://127.0.0.1:8000/health/").read().decode())'
        for _ in range(30):
            initial = run('exec', name, 'python', '-c', probe)
            if initial.returncode == 0:
                break
            time.sleep(0.2)
        self.assertIn('before', initial.stdout, initial.stderr)
        self.commit({'web/views.py': (self.origin / 'web/views.py').read_text().replace('before', 'after'),
                     'static/css/site.css': 'updated'})
        self.update('--check')
        self.update()
        result = run('exec', name, 'python', '-c', probe)
        self.assertEqual(json.loads(result.stdout)['version'], 'after')
        self.assertEqual((self.app / 'staticfiles/css/site.css').read_text(), 'updated')
