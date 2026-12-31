"""Run each current public test in exactly one group. Fail on skips and collection drift."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
LINK = 'tests/test_local_files_secrets_send_b11.py::test_demo_file_exclusive_and_symlink_not_followed'
GROUPS = {'general': (823, ['--deselect=' + LINK]), 'symlink': (1, [LINK])}


def main(group):
    expected, selection = GROUPS[group]
    with tempfile.TemporaryDirectory(prefix='u', dir=os.getenv('RUNNER_TEMP')) as base:
        report = Path(base) / 'report.xml'
        env = {k: v for k, v in os.environ.items() if k.upper() not in {
            'DEEPSEEK_API_KEY', 'DEEPSEEK_BASE_URL', 'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'}}
        env.update(PYTHONPATH=os.pathsep.join(str(ROOT / 'app' / d) for d in ('hydrochem_datalab', 'interface')),
                   PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
                   STREAMLIT_BROWSER_GATHER_USAGE_STATS='false', OPENBLAS_NUM_THREADS='1')
        for key in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'HYDROCHEM_DATA_HOME'):
            folder = Path(base) / ('d' if key == 'HYDROCHEM_DATA_HOME' else 'h')
            folder.mkdir(exist_ok=True)
            env[key] = str(folder)
        subprocess.run([sys.executable, '-B', '-m', 'pytest', '-c', 'pytest.ini', '-q', '-rsf',
                        '--basetemp=' + str(Path(base) / 'p'), '--junitxml=' + str(report),
                        *selection], env=env, cwd=ROOT, check=True)
        results = ET.parse(report)
        cases = results.findall('.//testcase')
        if len(cases) != expected or any(case.find(tag) is not None for case in cases
                                        for tag in ('error', 'failure', 'skipped')):
            raise SystemExit(f'{group}: expected {expected} passes, no skips. Review test inventory.')


if __name__ == '__main__':
    main(sys.argv[1])
