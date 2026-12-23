"""任务分组：每组跑完存一份 Actions 缓存（只有本仓库的 workflow 能读，不对外提供下载）。"""
import json
from pathlib import Path

A = {'SPXW-a': 'extract.py SPXW 2016 2017 2018', 'SPXW-b': 'extract.py SPXW 2019 2020', 'SPXW-c': 'extract.py SPXW 2021 2022', 'SPXW-d': 'extract.py SPXW 2023 2024',
     'SPXW-e': 'extract.py SPXW 2025 2026', 'QQQ-a': 'extract.py QQQ 2016 2017 2018 2019 2020', 'QQQ-b': 'extract.py QQQ 2021 2022 2023', 'QQQ-c': 'extract.py QQQ 2024 2025 2026',
     'SPY-a': 'extract.py SPY 2016 2017 2018 2019', 'SPY-b': 'extract.py SPY 2020 2021 2022', 'SPY-c': 'extract.py SPY 2023 2024 2025 2026',
     'IWM': 'extract.py IWM ' + ' '.join(map(str, range(2016, 2027))), 'SMH': 'extract.py SMH ' + ' '.join(map(str, range(2016, 2027))),
     'SOXL': 'extract.py SOXL ' + ' '.join(map(str, range(2016, 2027))),
     'gSPX-a': 'gex.py SPX 2016 2017 2018 2019 2020', 'gSPX-b': 'gex.py SPX 2021 2022 2023', 'gSPX-c': 'gex.py SPX 2024 2025 2026', 'gQQQ': 'gex.py QQQ ' + ' '.join(map(str, range(2016, 2027)))}
if __name__ == '__main__':
    stage = (Path(__file__).resolve().parent / 'STAGE').read_text().split()[0]
    print('m=' + json.dumps([{'name': k, 'cmd': v} for k, v in A.items() if stage == 'extract' or stage == 'extput' and not k.startswith('SPXW') or stage == 'extgex' and k.startswith('g')]))
    print('extract=' + json.dumps(stage.startswith('ext')))
    print('bt=' + json.dumps(stage.startswith('bt')))
