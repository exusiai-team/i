from huggingface_hub import HfApi
from pathlib import Path
HfApi().download_bucket_files('silverwolf-x/i', [('_meta/repair/remaining.json', Path('remaining.remote.json'))], raise_on_missing_files=True)
import json; r = json.load(open('remaining.remote.json', encoding='utf-8'))
import collections
print(len(r), collections.Counter(t['days'][0] for t in r))
