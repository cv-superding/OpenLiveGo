"""离线彩排：跑场景脚本，输出可断言报告。零联网、零付费、不接平台、不开浏览器。

用法：
  python scripts/rehearsal.py                 # 跑场景文件里的全部场景
  python scripts/rehearsal.py --list          # 列出场景名与说明
  python scripts/rehearsal.py happy-path      # 只跑某个内置场景
  python scripts/rehearsal.py my.json         # 跑自定义场景文件
  python scripts/rehearsal.py --report runtime/rehearsal.json   # 落盘证据

任一场景断言失败时进程退出码为 1，可直接接进 CI 或启动器自检。
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from host.rehearsal import run_scenario  # noqa: E402

DEFAULT_FILE = ROOT / 'scripts' / 'rehearsal_scenarios.json'


def load_scenarios(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    return data['scenarios'] if isinstance(data, dict) else data


async def run_all(scenarios, only=None):
    reports = []
    for scenario in scenarios:
        if only and scenario.get('name') != only:
            continue
        reports.append(await run_scenario(scenario))
    return reports


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('scenario', nargs='?', help='场景名，或自定义场景 JSON 文件路径')
    parser.add_argument('--file', default=str(DEFAULT_FILE), help='场景文件（默认内置）')
    parser.add_argument('--list', action='store_true', help='只列出场景')
    parser.add_argument('--report', help='把完整报告写到这个 JSON 文件')
    args = parser.parse_args()

    if args.scenario and Path(args.scenario).is_file():
        path, only = Path(args.scenario), None
    else:
        path, only = Path(args.file), args.scenario
    scenarios = load_scenarios(path)
    if args.list:
        for scenario in scenarios:
            print(f"{scenario.get('name'):<18} {scenario.get('description', '')}")
        return

    reports = asyncio.run(run_all(scenarios, only))
    if not reports:
        print(f'No matching scenario: {args.scenario}')
        raise SystemExit(2)
    ok = all(r['ok'] for r in reports)
    for r in reports:
        status = 'PASS' if r['ok'] else 'FAIL'
        print(f"[{status}] {r['scenario']}: injected={r['injected']} accepted={r['accepted']} "
              f"plays={len(r['plays'])} outcomes={r['outcomes']} dropped={r['dropped_full']}")
        for failure in r['failures']:
            print('    -', failure)
    print(f"\n{sum(r['ok'] for r in reports)}/{len(reports)} scenarios passed")
    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({'ok': ok, 'scenarios': reports}, ensure_ascii=False, indent=2), encoding='utf-8')
        print('Evidence:', out)
    raise SystemExit(0 if ok else 1)


if __name__ == '__main__':
    main()