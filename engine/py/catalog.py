import re,json
from pathlib import Path
groups={
'银行':'银行','非银金融':'证券|券商|保险|非银','金融科技':'金融科技','金融地产':'金融地产','金融综合':'金融','房地产':'地产','半导体':'半导体|芯片|集成电路','消费电子':'消费电子|消电','电子':'电子','软件及信创':'软件|信创|信息安全','计算机及云服务':'计算机|云计算|大数据|算力','人工智能':'人工智能|科创AI|机器人','通信':'通信|5G|电信|物联网','互联网':'互联网','信息科技':'信息技术|信息科技|科创信息|TMT|数字经济|VR','家电':'家电|家用电器','食品饮料':'食品|饮料|酒','消费综合':'消费|国货','医药医疗':'药|医疗|疫苗|生物科技','国防与航天':'军工|国防|航天|航空|卫星|船舶','汽车':'汽车|智能车|新能源车|电动车|智能驾驶','电池储能':'电池|储能','电力设备与新能源':'电网|光伏|新能源|绿色能源','公用事业':'公用事业|电力|绿电','有色与矿业':'金属|稀土|有色|矿业|黄金股','钢铁':'钢铁','煤炭':'煤炭','油气石化':'石油|油气|石化','能源综合':'能源','化工材料':'化工|材料','机械设备':'工程机械|机械|机床|工业母机|制造|装备','农林牧渔':'农业|农牧|养殖|粮食','建筑建材':'基建|建材','交通运输':'交运|交通运输|物流','旅游':'旅游','传媒娱乐':'传媒|影视|游戏','环保低碳':'环保|低碳|碳中和','科技综合':'科技','资源综合':'大宗商品|资源','养老产业':'养老'}
def classify(code,name,kind):
 stem=name.split('ETF')[0]
 if re.search(r'港股|沪港深|沪深港|恒生|恒指|香港|银行AH|海外|全球|美股|纳指|标普500|日经',name) or '海外' in kind:return '', '跨境或混合市场'
 if kind not in ('指数型-股票',''):return '', '非股票指数分类或分类缺失'
 if '联接' in name:return '', '联接'
 for group,pattern in groups.items():
  if re.search(pattern,stem):return group,'境内行业或产业主题'
 return '', '宽基、策略、区域或未识别行业'
def build(path):
 raw=Path(path).read_text(encoding='utf-8-sig').partition('=')[2].strip().rstrip(';')
 rows=[]
 for code,_,name,kind,_ in json.loads(raw):
  if not re.fullmatch(r'(5\d{5}|15\d{4})',code) or 'ETF' not in name:continue
  group,reason=classify(code,name,kind);rows.append(dict(code=code,name=name,kind=kind,group=group,reason=reason))
 assert len({r['code'] for r in rows})==len(rows)
 return rows
