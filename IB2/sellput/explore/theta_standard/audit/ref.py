import json
from pathlib import Path
from huggingface_hub import HfApi
L = json.load(open('listing.json', encoding='utf-8'))
want = [x['path'] for x in L if x['path'].startswith('extra/ref/expirations/')]
Path('ref').mkdir(exist_ok=True)
if not all((Path('ref') / p.rsplit('/', 1)[1]).exists() for p in want): HfApi().download_bucket_files('silverwolf-x/i', [(p, Path('ref') / p.rsplit('/', 1)[1]) for p in want], raise_on_missing_files=True)
import polars as pl
df = pl.read_parquet(Path('ref') / want[0].rsplit('/', 1)[1])
print(len(want), df.schema, df.head(3), df.select(pl.all().min()), sep='\n')
syms = sorted(p.rsplit('/', 1)[1].split('_')[0] for p in want)
print(syms)
