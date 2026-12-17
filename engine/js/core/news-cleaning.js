import {createHash} from 'node:crypto';
import {readEvidence,saveEvidence,EVIDENCE_DIR} from './evidence-store.js';
const text=v=>String(v||'').replace(/<[^>]*>/g,' ').replace(/&nbsp;|&#160;/gi,' ').replace(/&amp;/gi,'&').replace(/\s+/g,' ').trim();
function canonical(value){const u=new URL(value);if(!['http:','https:'].includes(u.protocol)||u.username||u.password)throw new Error('URL');u.hash='';for(const k of [...u.searchParams.keys()])if(/^utm_/i.test(k)||['spm','fbclid','gclid'].includes(k.toLowerCase()))u.searchParams.delete(k);u.searchParams.sort();return u.href;}
export function cleanNews(context,{symbol,company}={}){
 const items=[],changes=[],exact=new Map(),groups=new Map();
 for(const [index,e] of (context.events||[]).entries()){
  const title=text(e.title);let url;try{url=canonical(e.url);}catch{changes.push({index,action:'quarantine',reason:'来源链接无效'});continue;}
  if(!title){changes.push({index,action:'quarantine',reason:'标题为空，不能判断内容'});continue;}
  const key=JSON.stringify([url,title,e.published_at]),existing=exact.get(key);
  if(existing){existing.source_indices.push(index);changes.push({index,action:'deduplicate',kept:existing.id,reason:'相同规范链接、标题和披露时间；原记录仍保留'});continue;}
  const id=createHash('sha256').update(key).digest('hex').slice(0,20),companyName=text(company),named=!!((companyName&&companyName!==symbol&&title.includes(companyName))||title.includes(symbol));
  const item={...e,id,title,canonical_url:url,original_title:e.title,source_indices:[index],relevance_hint:named?'company_named':'needs_body_check',verification:'unverified',business_impact:'unknown',notice:'相关性提示不是结论；须区分公司本身的经营事件、券商发表研报和仅被提及。'};
  if(title!==e.title||url!==e.url)changes.push({index,action:'normalize_copy',reason:'清理显示文字与链接跟踪参数，原文和原链接保留'});
  exact.set(key,item);items.push(item);const group=title+'|'+String(e.published_at||'').slice(0,10);if(!groups.has(group))groups.set(group,[]);groups.get(group).push(id);
 }
 const reprints=[...groups.values()].filter(ids=>ids.length>1);for(const ids of reprints)for(const item of items)if(ids.includes(item.id))item.possible_reprint_group=ids[0];
 return {symbol,company,as_of:context.as_of,items,changes,possible_reprint_groups:reprints,input_count:(context.events||[]).length,output_count:items.length,source_coverage:context.sources||[],limitations:['规则清洗不证明新闻属实；没有读原文就不把未知改成利好/利空。','同标题同日期的多来源保留为疑似转载组，未证明相互独立，也未证明就是同一事件。','名称未出现在标题不等于无关，政策和产业链信息也可能影响公司；需要正文判断。','旧消息重发、传闻、主体关系及政策状态由数据人员核查，不能仅凭标题自动删除。']};
}
export function cleanNewsEvidence({symbol,company,evidence_id},{evidenceDir=EVIDENCE_DIR}={}){
 const raw=readEvidence(evidence_id,evidenceDir);if(raw.symbol!==symbol||raw.kind!=='event_context'||!Array.isArray(raw.data?.events))throw new Error('需要本股票的事件目录证据。');
 const data=cleanNews(raw.data,{symbol,company}),id=saveEvidence({ok:raw.ok===true,symbol,kind:'news_cleaning',parent_evidence_id:evidence_id,retrieved_at:new Date().toISOString(),data},evidenceDir);
 return {ok:raw.ok===true,evidence_id:id,parent_evidence_id:evidence_id,...data};
}
