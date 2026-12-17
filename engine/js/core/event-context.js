import {queryResearch} from '../market-service.mjs';
import {saveEvidence,EVIDENCE_DIR} from './evidence-store.js';
const day=()=>new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'});
export function eventDate(v){const s=String(v||'');return /^\d{4}-\d{2}-\d{2}(?:[ T].*)?$/.test(s)&&Number.isFinite(Date.parse(s.slice(0,10)))&&new Date(s.slice(0,10)).toISOString().slice(0,10)===s.slice(0,10)?s.slice(0,10):null;}
export function timingRequested(question,daily=false){return daily||/买|卖|介入|择时|入场|时机|机会|推荐|复盘|预测|行情|股价|新闻|政策|涨跌|趋势/.test(question||'');}
export function buildEventContext(receipts,{symbol,as_of=day(),lookback_days=90}={}){
 if(!/^(00|30|60|68)\d{4}$/.test(symbol||'')||eventDate(as_of)!==as_of||as_of>day())throw new Error('证券代码或资料截止日期无效。');
 if(!Number.isInteger(lookback_days)||lookback_days<1||lookback_days>3650)throw new Error('事件回看范围须为1–3650天。');
 const from=new Date(Date.parse(as_of+'T00:00:00Z')-(lookback_days-1)*86400000).toISOString().slice(0,10);
 const events=[],sources=[],seen=new Set();
 for(const receipt of receipts){
  const valid=receipt.ok===true&&receipt.symbol===symbol&&['news','announcements'].includes(receipt.kind)&&Array.isArray(receipt.data);
  const coverage={kind:receipt.kind,ok:valid,stale:!!(receipt.stale||receipt.expired),retrieved_at:receipt.retrieved_at||null,evidence_id:receipt.evidence_id||null,input_count:valid?receipt.data.length:0,in_window:0,excluded_date:0,duplicates:0};
  if(!valid){coverage.error='来源失败、身份/类型不匹配或格式异常';sources.push(coverage);continue;}
  for(const row of receipt.data){
   const date=eventDate(row.published_at);if(!date||date<from||date>as_of){coverage.excluded_date++;continue;}
   let url;try{url=new URL(row.url);if(!['https:','http:'].includes(url.protocol)||url.username||url.password)continue;}catch{continue;}
   const key=url.href;if(seen.has(key)){coverage.duplicates++;continue;}seen.add(key);coverage.in_window++;
   events.push({title:String(row.title||'').slice(0,500),published_at:String(row.published_at),url:key,publisher:row.publisher||receipt.source||'',kind:receipt.kind,evidence_id:receipt.evidence_id,verification:'listing_only',stale:coverage.stale});
  }sources.push(coverage);
 }
 events.sort((a,b)=>b.published_at.localeCompare(a.published_at));
 return {as_of,from,lookback_days,sources,events,policy_coverage:'未接独立政策全文库；行业员须检索相关国家/地区主管部门原文，核实发布、生效、执行范围和状态。',limitations:['当前接口只返回有限的近期新闻/公告目录，不能据此声称已覆盖整个回看期间或没有其他事件。','标题和链接是待核线索，未自动读取原文、判定公司相关性或政策利好。','按披露日期筛选至截止日收盘后；同日盘前/盘后须另查准确时间，不能据此模拟盘中决策。','现在取得的历史记录不是当时保存的信息快照；没有历史版本不能声称完成无未来信息泄漏的回测。','同URL去重不等于跨媒体同源去重，股价相关性不等于因果。']};
}
export async function collectEventContext(input,{query=queryResearch,evidenceDir=EVIDENCE_DIR}={}){
 buildEventContext([],input); // Validate before making network requests.
 const results=await Promise.allSettled(['announcements','news'].map(kind=>query(kind,input.symbol,false)));
 const receipts=results.map((r,i)=>{const raw=r.status==='fulfilled'?r.value:{ok:false,symbol:input.symbol,kind:['announcements','news'][i],error:'查询失败'};return {...raw,evidence_id:saveEvidence(raw,evidenceDir)};});
 const data=buildEventContext(receipts,input),ok=data.sources.some(s=>s.ok),at=new Date().toISOString();
 const evidence_id=saveEvidence({ok,symbol:input.symbol,kind:'event_context',retrieved_at:at,data},evidenceDir);
 return {ok,evidence_id,...data};
}
