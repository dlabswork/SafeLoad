"""One entry point for every test run: python scripts/run_tests.py [full|release|smoke|changed [base]|list]

Every run starts with a static check. tests/expected_tests.txt pins the test identities, so a lost,
renamed or unlisted test fails a full run ('list' rewrites it after an intended change).
A test that runs longer than CASE_SECONDS stops the run with a traceback.
"""
import ast
import faulthandler
from pathlib import Path
import subprocess
import sys
import unittest
import warnings

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = ROOT / 'tests' / 'expected_tests.txt'
SMOKE = ('test_fixes',)
CASE_SECONDS = 120


def static_problems():
    """Syntax errors, syntax warnings and imports that nothing uses."""
    problems = []
    for path in sorted([*ROOT.glob('*.py'), *ROOT.glob('scripts/*.py'), *ROOT.glob('tests/*.py')]):
        name = path.relative_to(ROOT).as_posix()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error')
                source = path.read_text(encoding='utf-8-sig')
                compile(source, name, 'exec')
        except (SyntaxError, Warning) as exc:
            problems.append(f'{name}: {exc}')
            continue
        nodes = list(ast.walk(ast.parse(source)))
        used = {n.id for n in nodes if isinstance(n, ast.Name)}
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, 'module', None) != '__future__':
                problems += [f'{name}:{node.lineno}: unused import {a.asname or a.name}' for a in node.names
                             if (a.asname or a.name.split('.')[0]) not in used]
    return problems


def cases(suite):
    for item in suite:
        yield from cases(item) if isinstance(item, unittest.TestSuite) else (item,)


class BoundedResult(unittest.TextTestResult):
    def startTest(self, test):
        faulthandler.dump_traceback_later(CASE_SECONDS, exit=True)
        super().startTest(test)

    def stopTest(self, test):
        faulthandler.cancel_dump_traceback_later()
        super().stopTest(test)


def changed_modules(base):
    """Test modules for the changed files; None means the whole suite."""
    lines = []
    for command in (['diff', '--name-only', base], ['ls-files', '--others', '--exclude-standard']):
        lines += subprocess.run(['git', *command], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split()
    picked = set()
    for name in lines:
        path = Path(name)
        users = []
        if path.suffix == '.py' and path.parent.name == 'tests':
            users = [path.stem]
        elif path.suffix == '.py' and path.parent == Path('.'):
            users = [t.stem for t in ROOT.glob('tests/test_*.py')
                     if any(f'{word} {path.stem}' in t.read_text(encoding='utf-8') for word in ('from', 'import'))]
        if not users:
            return None
        picked.update(users)
    return picked


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'full'
    if mode not in ('full', 'release', 'smoke', 'changed', 'list'):
        sys.exit(f'unknown mode: {mode} (full, release, smoke, changed, list)')
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
    found = list(cases(unittest.defaultTestLoader.discover(str(ROOT / 'tests'))))
    identities = sorted(test.id() for test in found)
    if mode == 'list':
        EXPECTED.write_text('\n'.join(identities) + '\n', encoding='utf-8')
        print(f'{EXPECTED.name}: {len(identities)} tests')
        return 0
    problems = static_problems()
    print(*problems, sep='\n', end='\n' if problems else '')
    print(f'> static check: {len(problems)} problem(s)')
    wanted = SMOKE if mode == 'smoke' else changed_modules(sys.argv[2] if len(sys.argv) > 2 else 'HEAD') \
        if mode == 'changed' else None
    if wanted is None:
        expected = EXPECTED.read_text(encoding='utf-8').split()
        if identities != expected:
            print('expected_tests.txt differs from the discovered tests:',
                  'missing', sorted(set(expected) - set(identities)),
                  'unlisted', sorted(set(identities) - set(expected)))
            return 1
    else:
        found = [test for test in found if test.id().split('.')[0] in wanted]
    result = unittest.TextTestRunner(resultclass=BoundedResult).run(unittest.TestSuite(found))
    status = 0 if result.wasSuccessful() and not problems else 1
    print(f'> unittest ({mode}, {result.testsRun} of {len(identities)} tests) exit {status}')
    return status


if __name__ == '__main__':
    sys.exit(main())
