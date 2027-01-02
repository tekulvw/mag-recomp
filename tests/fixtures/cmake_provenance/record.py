"""Stands in for tools/provenance.py: records the arguments it got, or fails while `fail` exists."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ['MAG_REPO'])
from tools.provenance import expand_arguments_file

if (Path(__file__).parent / 'fail').exists():
    sys.exit('record.py: error: fixture receipt failure')
arguments = expand_arguments_file(sys.argv[1:])
binary = Path(arguments[arguments.index('--binary') + 1])
binary.with_suffix('.receipt.json').write_text(json.dumps(arguments), encoding='utf-8')
with open(Path(__file__).parent / 'runs', 'a') as runs:
    runs.write('x')
