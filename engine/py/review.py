"""Run against a date-specific directory of public fund master, metadata and adjusted bars."""
from pathlib import Path
from statistics import mean, median
import json, re, math, html, sys
from catalog import build

def index_name(root,code):
    for suffix,pattern in [('.html',r'跟踪标的</th>\s*<td>(.*?)</td>'),('.home.html',r'跟踪标的[：:]?</a>(.*?)\s*[|<]')]:
        p=root/'info'/(code+suffix)
        if p.exists():
            match=re.search(pattern,p.read_text(errors='replace'),re.S)
            if match:
                name=html.unescape(re.sub('<[^>]+>','',match[1])).strip()
                if name not in ('','--','无跟踪标的'):return name
    return ''

def bars(root,c,day):
    path=root/'bars'/(c+'.json')
    if not path.exists():raise ValueError('行情请求未成功')
    d=json.loads(path.read_text()).get('data')
    if not d or d.get('code')!=c:raise ValueError('无可核对的交易代码或行情')
    out={}
    for line in d.get('klines',[]):
        day0,o,cl,h,l,v,amt=line.split(',')[:7]
        if day0>day:continue
        nums=list(map(float,(o,cl,h,l,v,amt)))
        if day0 in out or not all(map(math.isfinite,nums)):raise ValueError('重复日期或非有限行情')
        o,cl,h,l,v,amt=nums
        if min(o,cl,h,l)<=0 or min(v,amt)<0 or not(l<=min(o,cl)<=max(o,cl)<=h):raise ValueError('行情价格关系异常')
        if v>0 and amt>0:out[day0]=nums
    return out

def stats(trades):
    n=len(trades);wins=sum(x['net']>0 for x in trades)
    if not n:return {'n':0,'wins':0}
    p=wins/n;z=1.96;den=1+z*z/n
    ctr=(p+z*z/(2*n))/den;rad=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return dict(n=n,wins=wins,rate=p,lo=ctr-rad,hi=ctr+rad,avg=mean(x['net'] for x in trades),excess=mean(x['net']-x['benchmark'] for x in trades),worst=min(x['net'] for x in trades))

def price_study(aligned, dates, bench, states, current):
    # Match only information known at the signal close. Reserve independent windows
    # before inspecting the next open or exit, including windows with missing bars.
    groups = [[], [], []]
    next_signal = 0
    missing = 0
    for i, state in states:
        if state != current or i < next_signal or dates[i] < '2024-01-01' or i + 20 >= len(dates):
            continue
        next_signal = i + 20
        entry, exit_bar = aligned[i + 1], aligned[i + 20]
        if entry is None or exit_bar is None:
            missing += 1
            continue
        ratio = entry[0] / aligned[i][1]
        bucket = 0 if ratio < .995 else 2 if ratio > 1.005 else 1
        market = bench[dates[i + 20]][1] * .999 / (bench[dates[i + 1]][0] * 1.001) - 1
        groups[bucket].append(dict(net=exit_bar[1] * .999 / (entry[0] * 1.001) - 1, benchmark=market))
    return dict(buckets=[stats(group) for group in groups], missing=missing)


def analyze(row,data,dates,bench,bstate):
    aligned=[data.get(d) for d in dates];trades=[];passive=[];pending=0;locked=-1;anchor=None
    states = []
    if not data:raise ValueError('截止日无有效上市日线')
    for i in range(60,len(dates)):
        sample=aligned[i-60:i+1]
        if None in sample:continue
        close=sample[-1][1];prices=[x[1] for x in sample]
        ma20=mean(prices[-20:]);ma60=mean(prices[-60:])
        strength=close/prices[-21]-1-bstate[i][1]
        up=close>ma20>ma60
        state = (up, strength > 0, bstate[i][0])
        states.append((i, state))
        signal=up and strength>0 and bstate[i][0]
        if i==len(dates)-1:
            true_ranges = [max(cur[2]-cur[3], abs(cur[2]-prev[1]), abs(cur[3]-prev[1]))
                           for prev, cur in zip(sample[-15:-1], sample[-14:])]
            row.update(atr14=mean(true_ranges), ma_slope=ma20 / mean(prices[-25:-5]) - 1,
                       price_study=price_study(aligned, dates, bench, states, state))
            row.update(close=close,ma20=ma20,ma60=ma60,up=up,rel=strength,ret20=close/prices[-21]-1,ret60=close/prices[0]-1,turnover=mean(x[5] for x in sample[-20:]),volume=sample[-1][4]/mean(x[4] for x in sample[-21:-1]),peak=max(x[2] for x in sample[-21:-1]),floor=min(x[3] for x in sample[-21:-1]),signal=signal)
        if dates[i]<'2024-01-01' or i+20>=len(dates):continue
        if anchor is None:anchor=i
        triggered=signal and i>=locked
        if triggered:locked=i+20
        if not triggered and (i-anchor)%20:continue
        e,x=aligned[i+1],aligned[i+20]
        if e is None or x is None:
            if triggered:pending+=1
            continue
        def net(a,b):return b*.999/(a*1.001)-1
        t=dict(signal=dates[i],entry=dates[i+1],exit=dates[i+20],net=net(e[0],x[1]),benchmark=net(bench[dates[i+1]][0],bench[dates[i+20]][1]))
        if triggered:trades.append(t)
        if not (i-anchor)%20:passive.append(t)
    row.update(all=stats(trades),early=stats([t for t in trades if t['exit']<'2026']),late=stats([t for t in trades if t['signal']>='2026']),passive=stats(passive),missing_outcomes=pending,trades=trades)
    if 'close' not in row:row['error']='最近61个基准交易日缺行情或上市不足61日'

def run(root,day):
    catalog=build(root/'funds.js');bench=bars(root,'510300',day);dates=sorted(bench)
    if not dates or dates[-1]!=day:raise ValueError('基准缺指定收盘日')
    prices=[bench[d][1] for d in dates]
    bstate={i:(prices[i]>mean(prices[i-59:i+1]),prices[i]/prices[i-20]-1) for i in range(60,len(dates))}
    results=[]
    for item in catalog:
        if not item['group']:continue
        idx=index_name(root,item['code'])
        if re.search('沪港深|沪深港|港股|香港|恒生|中华交易服务|AH股|全球|中美',idx):
            item.update(group='',reason='跟踪指数含境外市场');continue
        row={**item,'index':idx}
        try:
            history=bars(root,row['code'],day)
            if history:row['last_bar']=max(history)
            analyze(row,history,dates,bench,bstate)
        except (ValueError,OSError,KeyError,IndexError,TypeError) as e:
            row['error']=str(e)
            row['source_error']=str(e) not in ('无可核对的交易代码或行情','截止日无有效上市日线')
        results.append(row)
    # Pick representatives by turnover first, without using backtest wins to pick a share class.
    eligible=[r for r in results if r.get('index') and r.get('turnover',0)>=1e7 and not r.get('error')]
    reps={}
    for r in sorted(eligible,key=lambda r:(-r['turnover'],r['code'])):reps.setdefault(r['index'],r)
    candidates=[r for r in reps.values() if r['up'] and r['rel']>0 and r['early']['n']>=6 and r['early']['avg']>0 and not r['missing_outcomes']]
    watch=[];seen=set()
    for r in sorted(candidates,key=lambda r:(-r['rel'],r['code'])):
        if r['group'] not in seen:
            watch.append(r['code']);seen.add(r['group'])
        if len(watch)==5:break
    return dict(day=day,market=dict(close=prices[-1],ma60=mean(prices[-60:]),up=bstate[len(prices)-1][0]),watch=watch,results=results,catalog=catalog)

if __name__=='__main__':
    root=Path(sys.argv[1]);d=run(root,sys.argv[2]);(root/'review.json').write_text(json.dumps(d,ensure_ascii=False,allow_nan=False));print(d['market'],d['watch'],len(d['results']))
