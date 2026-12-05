"""Exercise backup failure handling with fake tools; no database or S3 access."""
import os
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='echo-backup-qa-') as folder:
    work = Path(folder)
    tools = work / 'bin'
    tools.mkdir()
    scripts = {
        'docker': '#!/bin/sh\n[ "$FAIL" != dump ] || exit 23\nprintf synthetic-dump\n',
        'age': '#!/bin/sh\n[ "$FAIL" != encrypt ] || exit 24\nprintf synthetic-encrypted > "$4"\n',
        'aws': '#!/bin/sh\nprintf upload >> "$QA_LOG"\n[ "$FAIL" != upload ] || exit 25\n[ -s "$3" ]\n',
    }
    for name, body in scripts.items():
        path = tools / name
        path.write_text(body)
        path.chmod(0o700)
    for failure in ['', 'dump', 'encrypt', 'upload']:
        log = work / 'upload.log'
        log.unlink(missing_ok=True)
        env = {**os.environ, 'PATH': str(tools)+os.pathsep+os.environ['PATH'],
               'ECHO_ROOT': str(work), 'ECHO_BACKUP_S3_URI': 's3://synthetic/qa',
               'ECHO_BACKUP_KMS_KEY': 'synthetic-kms', 'ECHO_BACKUP_AGE_RECIPIENT': 'synthetic-public',
               'TMPDIR': str(work), 'QA_LOG': str(log), 'FAIL': failure}
        result = subprocess.run(['bash', str(root/'deploy/backup.sh')], env=env, capture_output=True, text=True)
        assert (result.returncode == 0) == (not failure), (failure, result.stderr)
        assert log.exists() == (failure not in ['dump', 'encrypt']), failure
        assert not list(work.glob('echo-backup.*')), 'Private temporary files were not cleaned'
        assert ('Uploaded encrypted backup' in result.stdout) == (not failure), failure
        print(f'PASS: backup {failure or "success"} handling')
print('Synthetic shell-flow checks only; real encryption and off-host restoration still require acceptance.')
