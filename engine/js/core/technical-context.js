const average=values=>values.reduce((sum,x)=>sum+x,0)/values.length;
const change=(a,b)=>(a/b-1)*100;

// Input rows have been audited, sorted and cut off at the decision date.
export function technicalContext(rows) {
 if(rows.length<61) return {available:false,observations:rows.length,required:61};
 const recent=rows.slice(-61), prices=recent.map(r=>r.close), last=recent.at(-1);
 const ma20=average(prices.slice(-20)), ma60=average(prices.slice(-60));
 const prior=recent.slice(-21,-1);
 const priorHigh=prior.every(r=>Number.isFinite(r.high)) ? Math.max(...prior.map(r=>r.high)) : null;
 const priorLow=prior.every(r=>Number.isFinite(r.low)) ? Math.min(...prior.map(r=>r.low)) : null;
 const vols=prior.map(r=>r.volume_lots);
 const volumeBase=vols.every(v=>Number.isFinite(v)&&v>=0)?average(vols):null;
 return {available:true,date:last.date,close:last.close,ma20,ma60,
  trend:last.close>ma20&&ma20>ma60?'up':last.close<ma20&&ma20<ma60?'down':'mixed',
  ma20_change_5_pct:change(ma20,average(prices.slice(-25,-5))),
  momentum20_pct:change(last.close,prices.at(-21)),momentum60_pct:change(last.close,prices[0]),
  prior_high20:priorHigh,prior_low20:priorLow,
  breakout:priorHigh===null||priorLow===null?null:last.close>priorHigh?'above':last.close<priorLow?'below':'inside',
  volume_vs_prior20:volumeBase>0&&Number.isFinite(last.volume_lots)?last.volume_lots/volumeBase:null,
  from_60bar_close_high_pct:change(last.close,Math.max(...prices.slice(-60)))};
}
