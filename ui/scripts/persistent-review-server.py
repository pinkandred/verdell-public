"""Serve a SQLite backup of saved Verdell data without starting agents/schedulers.
Run with the repository .venv; optionally supply --source /path/to/data.
"""
import argparse
from pathlib import Path
import sqlite3
import tempfile
import uvicorn
from verdell.app import VerdellApp
from verdell.application.http import build_app

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source', type=Path, default=Path.home() / '.local/share/verdell-next/app')
args = parser.parse_args()
target = Path(tempfile.mkdtemp(prefix='verdell-ui-review-'))
source = sqlite3.connect(f'file:{args.source}/verdell.db?mode=ro', uri=True)
backup = sqlite3.connect(target / 'verdell.db')
source.backup(backup)
source.close()
backup.close()
if (args.source / 'content').exists():
    (target / 'content').symlink_to((args.source / 'content').resolve(), target_is_directory=True)
app = VerdellApp(target)
print(f'Review database: {target}; background execution is not started.', flush=True)
uvicorn.run(build_app(app.product), host='127.0.0.1', port=17650, log_level='warning')
