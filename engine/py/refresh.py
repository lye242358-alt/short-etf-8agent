"""Fetch one dated universe, validate inputs, and persist a reproducible sector review."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
import fcntl, json, ssl, subprocess, sys, tempfile, time, urllib.request
from review import run, bars
from catalog import build

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
    'Referer': 'https://quote.eastmoney.com/',
}


def _curl_bytes(url, timeout=10, referer=None):
    cmd = ['curl', '-4', '-fsSL', '--noproxy', '*', '--max-time', str(timeout), '-A', HEADERS['User-Agent']]
    if referer:
        cmd.extend(['-e', referer])
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode == 0 and res.stdout:
        return res.stdout
    return None


def download(url, path, timeout=10, allow_noproxy=True):
    if path.is_file() and path.stat().st_size:
        return True
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        part = Path(temp.name)
    try:
        data = _curl_bytes(url, timeout=timeout, referer=HEADERS['Referer'])
        if data:
            part.write_bytes(data)
            part.replace(path)
            return True
        if allow_noproxy:
            try:
                req = urllib.request.Request(url, headers=HEADERS)
                ctx = ssl.create_default_context()
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                    data = resp.read()
                if data:
                    part.write_bytes(data)
                    part.replace(path)
                    return True
            except Exception:
                pass
        return False
    finally:
        part.unlink(missing_ok=True)


def seed_metadata_from_sibling(root):
    """Reuse static info/*.html from latest sibling date dir to skip redundant requests."""
    candidate_parents = [root.parent]

    for parent in candidate_parents:
        if not parent.is_dir():
            continue
        siblings = sorted(
            [p for p in parent.iterdir() if p.is_dir() and p != root and len(p.name) == 10],
            key=lambda p: p.name,
            reverse=True,
        )
        for sib in siblings:
            info_dir = sib / 'info'
            if info_dir.is_dir() and any(info_dir.iterdir()):
                for html_file in info_dir.iterdir():
                    dest = root / 'info' / html_file.name
                    if not dest.exists() and html_file.is_file() and html_file.stat().st_size > 0:
                        dest.write_bytes(html_file.read_bytes())
                return


def _build_windows(day):
    """Build compact 2-year windows (<=490 trading days < 640 limit) from 2023-01-01 through `day`."""
    end_dt = date.fromisoformat(day)
    windows = []
    cur = date(2023, 1, 1)
    while cur <= end_dt:
        seg_end = min(end_dt, date(cur.year + 1, 12, 31))
        windows.append((cur.isoformat(), seg_end.isoformat()))
        cur = seg_end + timedelta(days=1)
    return windows


def fetch_tencent_qfq_as_eastmoney(code, day, path):
    """Fetch qfq daily bars via proxy.finance.qq.com (2 calls/ETF, IPv4 direct curl with retries)."""
    if path.is_file() and path.stat().st_size:
        return True
    prefix = ('sh' if code.startswith('5') else 'sz') + code
    klines = []
    seen_dates = set()
    windows = _build_windows(day)
    endpoints = [
        'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get',
        'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
    ]

    for start_d, end_d in windows:
        payload = None
        for attempt in range(3):
            base = endpoints[0] if attempt < 2 else endpoints[1]
            url = f'{base}?param={prefix},day,{start_d},{end_d},640,qfq'
            raw = _curl_bytes(url, timeout=10)
            if raw:
                try:
                    parsed = json.loads(raw.decode('utf-8', errors='replace'))
                    if isinstance(parsed, dict) and parsed.get('code') == 0:
                        payload = parsed
                        break
                except Exception:
                    pass
            time.sleep(0.25 * (attempt + 1))
        if payload is None:
            return False

        data_obj = payload.get('data')
        node = data_obj.get(prefix) if isinstance(data_obj, dict) else None
        if not isinstance(node, dict):
            continue
        rows = node.get('qfqday') or node.get('day') or []
        for r in rows:
            if not isinstance(r, list) or len(r) < 6:
                continue
            d, o, c, h, l, v = r[:6]
            if not isinstance(d, str) or d < '2023-01-01' or d > day or d in seen_dates:
                continue
            try:
                of, cf, hf, lf, vf = float(o), float(c), float(h), float(l), float(v)
            except (TypeError, ValueError):
                continue
            seen_dates.add(d)
            amt = None
            if len(r) >= 9:
                try:
                    wan = float(r[8])
                    if wan > 0:
                        amt = round(wan * 10000.0, 3)
                except (TypeError, ValueError):
                    amt = None
            if amt is None:
                amt = round(vf * 100.0 * cf, 3)
            klines.append(f'{d},{of},{cf},{hf},{lf},{vf},{amt}')

    klines.sort()
    out = {'rc': 0, 'source': 'tencent-newfqkline', 'data': {'code': code, 'klines': klines}}
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as temp:
        part = Path(temp.name)
        json.dump(out, temp, ensure_ascii=False)
    try:
        part.replace(path)
        return True
    finally:
        part.unlink(missing_ok=True)


def refresh(root, day):
    now = datetime.now(timezone(timedelta(hours=8)))
    target = date.fromisoformat(day)
    if target > now.date() or (target == now.date() and now.hour < 15):
        raise ValueError('请提供已收盘交易日')
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'refresh.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = root / 'review.json'
        if result.is_file():
            return
        for folder in ('bars', 'info'):
            (root / folder).mkdir(exist_ok=True)
        seed_metadata_from_sibling(root)
        if not download('https://fund.eastmoney.com/js/fundcode_search.js', root / 'funds.js', timeout=15):
            raise OSError('未取得基金目录')
        members = [r['code'] for r in build(root / 'funds.js') if r['group']]
        prefer_tencent = True

        def prices(code):
            bar_path = root / 'bars' / (code + '.json')
            if prefer_tencent:
                if fetch_tencent_qfq_as_eastmoney(code, day, bar_path):
                    return True
            query = urlencode(dict(
                secid=str(int(code.startswith('5'))) + '.' + code,
                fields1='f1,f2,f3,f4,f5,f6',
                fields2='f51,f52,f53,f54,f55,f56,f57',
                klt=101, fqt=1, beg='20230101', end=day.replace('-', ''),
            ))
            if download('https://push2his.eastmoney.com/api/qt/stock/kline/get?' + query, bar_path, timeout=8):
                return True
            return fetch_tencent_qfq_as_eastmoney(code, day, bar_path)

        def member(code):
            if not download('https://fundf10.eastmoney.com/jbgk_' + code + '.html', root / 'info' / (code + '.html'), timeout=8):
                download('https://fund.eastmoney.com/' + code + '.html', root / 'info' / (code + '.home.html'), timeout=8)
            return prices(code)

        benchmark_path = root / 'bars' / '510300.json'
        if benchmark_path.exists():
            try:
                ready = json.loads(benchmark_path.read_text())['data']['klines'][-1].startswith(day + ',')
            except (ValueError, KeyError, IndexError, TypeError):
                ready = False
            if not ready:
                benchmark_path.unlink()
        if not prices('510300'):
            raise OSError('未取得基准行情（腾讯与东方财富均失败）')
        if day not in bars(root, '510300', day):
            raise ValueError('基准当日收盘尚未发布或当日休市')
        with ThreadPoolExecutor(max_workers=8) as pool:
            retrieved = list(pool.map(member, members))
        data = run(root, day)
        invalid = {'行情请求未成功', '重复日期或非有限行情', '行情价格关系异常'}
        bad = [r for r in data['results'] if r.get('error') in invalid or r.get('source_error')]
        # Only re-fetch stale bars if a significant chunk missed `day` (single suspended ETF is normal)
        stale_bars = [r for r in data['results'] if r.get('last_bar') and r['last_bar'] != day]
        if len(stale_bars) > 10:
            bad.extend(stale_bars)
        for row in bad:
            (root / 'bars' / (row['code'] + '.json')).unlink(missing_ok=True)
        missing_meta = [r for r in data['results'] if not r.get('index') and r.get('close') is not None]
        for row in missing_meta:
            for suffix in ('.html', '.home.html'):
                (root / 'info' / (row['code'] + suffix)).unlink(missing_ok=True)
        data['incomplete'] = not all(retrieved) or bool(bad or missing_meta) or not any(r.get('close') for r in data['results'])
        dest = root / 'partial.json' if data['incomplete'] else result
        part = root / 'review.part'
        part.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False))
        part.replace(dest)
        if not data['incomplete']:
            (root / 'partial.json').unlink(missing_ok=True)
        if data['incomplete']:
            raise OSError('部分目录或行情未齐，已保存覆盖结果，稍后重试')


if __name__ == '__main__':
    refresh(Path(sys.argv[1]), sys.argv[2])
