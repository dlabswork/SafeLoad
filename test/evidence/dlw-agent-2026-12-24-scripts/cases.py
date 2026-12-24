"""Run the unit tests and write one record per case. usage: python cases.py <project-dir> <output.json> <revision>"""
import json, platform, sys, unittest
from datetime import datetime, timezone

sys.dont_write_bytecode = True
project, output, revision = sys.argv[1:4]
sys.path[:0] = [project, project + '/tests']
records = []


class Records(unittest.TextTestResult):
    def note(self, test, outcome):
        records.append({'case': test.id(), 'implementation': 'implemented', 'execution': outcome})

    def addSuccess(self, test):
        super().addSuccess(test)
        self.note(test, 'passed')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.note(test, 'failed')

    def addError(self, test, err):
        super().addError(test, err)
        self.note(test, 'error')

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.note(test, 'skipped')


result = unittest.TextTestRunner(resultclass=Records, verbosity=0).run(unittest.defaultTestLoader.discover(project + '/tests'))
with open(output, 'w', encoding='utf-8', newline='\n') as stream:
    json.dump({'revision': revision, 'run_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
               'environment': f'{platform.platform()} Python {platform.python_version()}',
               'command': 'python -m unittest discover -s tests', 'cases': records}, stream, indent=1)
print('cases', len(records), 'passed', sum(r['execution'] == 'passed' for r in records), 'ok', result.wasSuccessful())
