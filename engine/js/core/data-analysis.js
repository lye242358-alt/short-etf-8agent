import {technicalContext} from './technical-context.js';
import {saveEvidence,readEvidence,EVIDENCE_DIR} from './evidence-store.js';
const validDate=s=>typeof s==='string'&&/^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$/.test(s)&&Number.isFinite(Date.parse(s.slice(0,10)))&&new Date(s.slice(0,10)).toISOString().slice(0,10)===s.slice(0,10)&&(!s.includes(':')||/ (?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/.test(s.replace('T',' ')));
const mean=a=>a.length?a.reduce((s,x)=>s+x,0)/a.length:null;
const pct=(a,b)=>(a/b-1)*100;
export function auditReceipt(receipt,{asOf=new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'})}={}){
 if(!validDate(asOf)||asOf.length!==10)throw new Error('截止日期须为真实的 YYYY-MM-DD。');
 const issues=[...(receipt.quality_issues||[])],changes=(receipt.quality_changes||[]).map(x=>({...x,origin:'parent_cleaning'})),rows=[],raw=receipt.data;
 const priceData=Array.isArray(raw)&&(/history|minute/.test(receipt.kind||'')||raw.some(r=>r&&Object.hasOwn(r,'close')));
 const status={source_ok:receipt.ok===true,stale:!!receipt.stale,expired:!!receipt.expired,source:receipt.source_url,kind:receipt.kind,symbol:receipt.symbol,as_of:asOf,mode:priceData?'price_rows':'structure_only'};
 if(!receipt.ok)issues.push({type:'source_failed',message:'来源未成功，不作为有效统计数据。'});
 if(receipt.stale||receipt.expired)issues.push({type:'stale',message:'资料时效不足，不能当作当前市场状态。'});
 if(priceData){
  const groups=new Map();
  raw.forEach((r,index)=>{
   const reasons=[];if(!r||!validDate(r.date))reasons.push('日期无效');else if(r.date.slice(0,10)>asOf)reasons.push('晚于分析截止日');
   if(!Number.isFinite(r?.close)||r.close<=0)reasons.push('收盘价缺失或非正有限数');
   for(const k of ['open','high','low'])if(r?.[k]!=null&&(!Number.isFinite(r[k])||r[k]<=0))reasons.push(k+' 无效');
   if(Number.isFinite(r?.high)&&Number.isFinite(r?.low)&&(r.high<r.low||r.close>r.high||r.close<r.low||Number.isFinite(r.open)&&(r.open>r.high||r.open<r.low)))reasons.push('OHLC价格关系冲突');
   for(const k of ['volume_lots','turnover_cny','turnover_rate_pct'])if(r?.[k]!=null&&(!Number.isFinite(r[k])||r[k]<0))reasons.push(k+' 为负或无效');
   if(reasons.length){changes.push({index,date:r?.date,action:'quarantine',reasons});return;}
   const key=r.date.replace('T',' ');if(!groups.has(key))groups.set(key,[]);groups.get(key).push({row:{...r,date:key},index});
  });
  for(const [date,group] of groups){
   const columns=[...new Set(group.flatMap(x=>Object.keys(x.row)))].sort(),canonical=r=>JSON.stringify(columns.map(k=>[k,r[k]??null]));
   if(new Set(group.map(x=>canonical(x.row))).size>1){changes.push({date,indices:group.map(x=>x.index),action:'quarantine',reasons:['同一时间存在冲突记录，未擅自择一']});continue;}
   rows.push(group[0].row);for(const x of group.slice(1))changes.push({index:x.index,date,action:'deduplicate',reasons:['完全相同记录去重']});
  }
  rows.sort((a,b)=>a.date.localeCompare(b.date));
  for(let i=1;i<rows.length;i++)if(Math.abs(pct(rows[i].close,rows[i-1].close))>30)issues.push({type:'price_jump',date:rows[i].date,message:'价格跳变超过30%，保留原值，须核查除权或数据异常。'});
  for(const k of ['open','high','low','volume_lots','turnover_cny','turnover_rate_pct']){const missing=rows.filter(r=>r[k]==null).length;if(missing)issues.push({type:'missing',field:k,count:missing,message:'未补零或插值；相关统计可能不可用。'});}
 }else if(raw?.periods){
  if(!Array.isArray(raw.metrics))issues.push({type:'schema',message:'缺少财务指标数组。'});
  for(const m of raw.metrics||[]){const n=raw.periods.filter(p=>m.values?.[typeof p==='string'?p:p.period]==null).length;if(n)issues.push({type:'missing',field:m.label,count:n});}
  if(new Set(raw.periods.map(p=>JSON.stringify(p))).size!==raw.periods.length)issues.push({type:'duplicate_period',message:'报告期间重复，须核对单季、累计与重述口径。'});
  issues.push({type:'point_in_time',message:'财务结构检查不等于审计；报告期不等于披露日期，未自动改写数值。'});
 }else issues.push({type:'unsupported_cleaning',message:'此类资料仅保留来源和结构说明，未自动清洗正文或报表。'});
 return {...status,input_rows:Array.isArray(raw)?raw.length:null,output_rows:priceData?rows.length:null,issues,changes,rows:priceData?rows:null,notice:'原始证据不覆盖；隔离异常不代表异常已解决，清洗不证明来源真实。'};
}
export function marketStatistics(rows,{window=20,horizon=5,tolerance=2}={}){
 if(!Number.isInteger(window)||window<5||window>252||!Number.isInteger(horizon)||horizon<1||horizon>60||!Number.isFinite(tolerance)||tolerance<=0||tolerance>10)throw new Error('window 5–252、horizon 1–60、tolerance (0,10]。');
 if(rows.some(r=>r.date.length!==10))throw new Error('当前统计与相似样本工具仅支持日线；分钟资料可审计，日内分析需另行核对。');
 if(rows.length<window+1)throw new Error('有效日线不足以计算指定窗口。');
 const last=rows.at(-1),sample=rows.slice(-window-1),returns=sample.slice(1).map((r,i)=>r.close/sample[i].close-1),avg=mean(returns),std=Math.sqrt(returns.reduce((s,x)=>s+(x-avg)**2,0)/(returns.length-1));
 let peak=sample[0].close,drawdown=0;for(const r of sample){peak=Math.max(peak,r.close);drawdown=Math.max(drawdown,(1-r.close/peak)*100);}
 const amounts=rows.slice(-window).map(r=>r.turnover_cny),volumes=rows.slice(-window).map(r=>r.volume_lots);
 const usable=a=>a.every(x=>Number.isFinite(x)&&x>=0),averageVolume=usable(volumes)?mean(volumes):null;
 const stats={technical_context:technicalContext(rows),from:sample[0].date,to:last.date,observations:window,price_change_pct:pct(last.close,sample[0].close),annualized_volatility_pct:std*Math.sqrt(252)*100,max_close_drawdown_pct:drawdown,average_turnover_cny:usable(amounts)?mean(amounts):null,last_volume_to_window_average:averageVolume>0?last.volume_lots/averageVolume:null,ma20:rows.length>=20?mean(rows.slice(-20).map(r=>r.close)):null,ma60:rows.length>=60?mean(rows.slice(-60).map(r=>r.close)):null};
 // Selection uses trailing prices only. Outcome windows end before the current comparison window.
 const current5=pct(last.close,rows.at(-6).close),matches=[];
 for(let i=5;i+horizon<rows.length-window;i++)if(Math.abs(pct(rows[i].close,rows[i-5].close)-current5)<=tolerance){
  if(matches.length&&i-matches.at(-1).index<=horizon)continue;
  const outcome=rows.slice(i+1,i+horizon+1);matches.push({index:i,date:rows[i].date,past_5_return_pct:pct(rows[i].close,rows[i-5].close),outcome_end:outcome.at(-1).date,forward_return_pct:pct(outcome.at(-1).close,rows[i].close),worst_close_change_pct:Math.min(...outcome.map(r=>pct(r.close,rows[i].close)))});
 }
 return {statistics:stats,similar_samples:{definition:`仅按过去5日价格变化，与当前相差不超过${tolerance}个百分点；结果窗口${horizon}条日线观测，不重叠且早于当前统计窗口。`,count:matches.length,mean_forward_return_pct:mean(matches.map(m=>m.forward_return_pct)),mean_worst_close_change_pct:mean(matches.map(m=>m.worst_close_change_pct)),matches},limitations:['不复权价格变化不等于含分红收益，除权可能造成伪模式。','相似条件只是探索性筛选，不是预测或回测；不能以这些样本估算未来上涨概率。','只比较单股历史，缺市场与行业基准时不能认定超额表现或因果。','异常隔离可能改变样本，须同时阅读质量日志。','尚未用交易所日历核对缺失交易日；观测数不一定等于连续交易日，年化使用252日假设。']};
}
