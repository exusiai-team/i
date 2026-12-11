"""第 1 步：列 bucket extra/ 全部文件（走 Hub API 配额，一次请求列很多文件）→ listing.json。"""
import json
from huggingface_hub import HfApi
tree = [x for x in HfApi().list_bucket_tree('silverwolf-x/i', prefix='extra', recursive=True) if getattr(x, 'size', None) is not None]
json.dump([{'path': x.path, 'size': x.size} for x in tree], open('listing.json', 'w', encoding='utf-8'))
print(len(tree))
